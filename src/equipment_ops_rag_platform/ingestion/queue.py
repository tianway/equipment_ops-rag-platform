import logging
from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Annotated, Protocol
from uuid import uuid4

from arq.connections import RedisSettings, create_pool
from arq.jobs import Job, JobResult, JobStatus
from fastapi import Depends
from pydantic import BaseModel, Field

from equipment_ops_rag_platform.core.config import ModelProvider, Settings, get_settings
from equipment_ops_rag_platform.domain import (
    FaultCodeFields,
    ParameterFields,
    RetrievalUnit,
    SourceMetadata,
    UnitType,
    VersionTriple,
)
from equipment_ops_rag_platform.faq import FAQSourceInvalidator
from equipment_ops_rag_platform.ingestion.chunking import chunk_prose_section
from equipment_ops_rag_platform.ingestion.diffing import DiffAction, UnitDiffPlan, diff_units
from equipment_ops_rag_platform.ingestion.parse_cache import (
    CachedVisionParser,
    FileSystemParseCache,
    ParseCacheBackend,
    ParseCacheKey,
)
from equipment_ops_rag_platform.ingestion.parsing import (
    PageStructureSignals,
    ParseProductQuality,
    ParseRouteDecision,
    ParseRouter,
)
from equipment_ops_rag_platform.ingestion.tables import (
    FaultCodeRecord,
    ParsedTable,
    TableType,
    classify_table,
    expand_fault_code_table,
    merge_continued_tables,
)
from equipment_ops_rag_platform.model_serving import create_embedder, create_vision_parser
from equipment_ops_rag_platform.model_serving.ports import Embedder, VisionParser
from equipment_ops_rag_platform.model_serving.types import ParsedVisualPage
from equipment_ops_rag_platform.observability.metrics import increment_ingestion_queue_depth
from equipment_ops_rag_platform.storage.milvus import MilvusManualUnitStore
from equipment_ops_rag_platform.storage.postgres import PostgresFAQSourceInvalidator


class IngestionJobStatus(StrEnum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    not_found = "not_found"


class EnqueuedIngestionJob(BaseModel):
    job_id: str
    status: IngestionJobStatus
    filename: str
    content_hash: str


class IngestionJobState(BaseModel):
    job_id: str
    status: IngestionJobStatus


class IngestionTaskQueue(Protocol):
    async def enqueue_document(
        self,
        *,
        tenant_id: str,
        filename: str,
        content: bytes,
        content_hash: str,
        content_size: int,
    ) -> EnqueuedIngestionJob:
        """Queue a document ingestion job and return its public identifier."""

    async def get_job_status(self, job_id: str, *, tenant_id: str) -> IngestionJobState:
        """Return the current ingestion job status."""


class ArqIngestionTaskQueue:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def enqueue_document(
        self,
        *,
        tenant_id: str,
        filename: str,
        content: bytes,
        content_hash: str,
        content_size: int,
    ) -> EnqueuedIngestionJob:
        job_id = str(uuid4())
        payload = {
            "tenant_id": tenant_id,
            "filename": filename,
            "content": content,
            "content_hash": content_hash,
            "content_size": content_size,
        }
        redis = await create_pool(_redis_settings(self._settings))
        try:
            await redis.enqueue_job("ingest_document", payload, _job_id=job_id)
            increment_ingestion_queue_depth(1)
        finally:
            await redis.close()
        return EnqueuedIngestionJob(
            job_id=job_id,
            status=IngestionJobStatus.queued,
            filename=filename,
            content_hash=content_hash,
        )

    async def get_job_status(self, job_id: str, *, tenant_id: str) -> IngestionJobState:
        redis = await create_pool(_redis_settings(self._settings))
        try:
            job = Job(job_id, redis)
            status = await job.status()
            success: bool | None = None
            if status is JobStatus.complete:
                info: JobResult | None = await job.result_info()
                success = info.success if info is not None else None
        finally:
            await redis.close()
        return IngestionJobState(
            job_id=job_id,
            status=_map_arq_status(status, success=success),
        )


def get_ingestion_task_queue(
    settings: Annotated[Settings, Depends(get_settings)],
) -> IngestionTaskQueue:
    return ArqIngestionTaskQueue(settings)


async def ingest_document(
    ctx: Mapping[str, object],
    payload: Mapping[str, object],
) -> dict[str, object]:
    pipeline = _pipeline_from_context(ctx)
    try:
        return await pipeline.run(payload)
    finally:
        increment_ingestion_queue_depth(-1)


class IngestionParsedDocument(BaseModel):
    text: str = ""
    tables: tuple[ParsedTable, ...] = ()
    page_signals: PageStructureSignals = Field(default_factory=PageStructureSignals)
    product_quality: ParseProductQuality = Field(default_factory=ParseProductQuality)
    visual_pages: tuple[ParsedVisualPage, ...] = ()


class IngestionDocumentParser(Protocol):
    async def parse(self, payload: Mapping[str, object]) -> IngestionParsedDocument:
        """Parse a queued payload into text, tables, and routing signals."""


class UnitHistoryProvider(Protocol):
    def previous_units(self, *, tenant_id: str, manual_id: str) -> tuple[RetrievalUnit, ...]:
        """Return current-version units for idempotent diffing."""


class MilvusCurrentUnitHistoryProvider:
    def __init__(self, store: MilvusManualUnitStore) -> None:
        self._store = store

    def previous_units(self, *, tenant_id: str, manual_id: str) -> tuple[RetrievalUnit, ...]:
        return self._store.list_current_units(tenant_id=tenant_id, manual_id=manual_id)


class IngestionPipeline:
    def __init__(
        self,
        *,
        parser: IngestionDocumentParser,
        parse_router: ParseRouter,
        parse_cache: ParseCacheBackend,
        embedder: Embedder,
        store: MilvusManualUnitStore,
        history_provider: UnitHistoryProvider | None = None,
        faq_invalidator: FAQSourceInvalidator | None = None,
        parser_version: str = "bootstrap-v1",
    ) -> None:
        self._parser = parser
        self._parse_router = parse_router
        self._parse_cache = parse_cache
        self._embedder = embedder
        self._store = store
        self._history_provider = history_provider
        self._faq_invalidator = faq_invalidator
        self._parser_version = parser_version

    async def run(self, payload: Mapping[str, object]) -> dict[str, object]:
        tenant_id = _required_str(payload, "tenant_id")
        filename = _required_str(payload, "filename")
        content_hash = _required_str(payload, "content_hash")
        manual_id = str(payload.get("manual_id") or _manual_id_from_filename(filename))
        document_id = str(payload.get("document_id") or content_hash)
        manual_version = str(payload.get("manual_version") or content_hash[:12])

        parsed = await self._parser.parse(payload)
        before_decision = self._parse_router.route_before_parse(parsed.page_signals)
        after_decision = self._parse_router.route_after_parse(parsed.product_quality)
        self._cache_visual_pages(
            parsed.visual_pages,
            content_hash=content_hash,
            model_version=str(payload.get("vision_model_id") or "unconfigured"),
        )

        versions = VersionTriple(
            source_manual_version=manual_version,
            parser_version=self._parser_version,
            embedding_model_id=_embedding_model_id(self._embedder),
        )
        current_units = _build_retrieval_units(
            tenant_id=tenant_id,
            manual_id=manual_id,
            document_id=document_id,
            filename=filename,
            parsed=parsed,
            versions=versions,
        )
        previous_units = (
            self._history_provider.previous_units(tenant_id=tenant_id, manual_id=manual_id)
            if self._history_provider is not None
            else ()
        )
        diff_plan = diff_units(
            previous_units=previous_units,
            current_units=current_units,
            current_embedding_model_id=versions.embedding_model_id,
        )
        invalidated_faqs = await self._invalidate_stale_faqs(
            tenant_id=tenant_id,
            manual_version=manual_version,
            previous_units=previous_units,
            diff_plan=diff_plan,
        )
        units_to_embed = tuple(item.unit for item in (*diff_plan.add, *diff_plan.reembed))
        vectors = await self._embed_units(units_to_embed)
        upserted = self._store.upsert_units(units_to_embed, vectors)

        return {
            "status": "succeeded",
            "tenant_id": tenant_id,
            "filename": filename,
            "content_hash": content_hash,
            "manual_id": manual_id,
            "document_id": document_id,
            "parse": _parse_result(before_decision, after_decision),
            "diff": _diff_counts(diff_plan),
            "faqs": {"review_required": invalidated_faqs},
            "units": {
                "total": len(current_units),
                "embedded": len(units_to_embed),
                "upserted": upserted,
            },
        }

    async def _invalidate_stale_faqs(
        self,
        *,
        tenant_id: str,
        manual_version: str,
        previous_units: tuple[RetrievalUnit, ...],
        diff_plan: UnitDiffPlan,
    ) -> int:
        superseded_ids = [
            item.previous_unit_id or item.unit.unit_id for item in diff_plan.supersede
        ]
        if any(unit.versions.source_manual_version != manual_version for unit in previous_units):
            superseded_ids.extend(unit.unit_id for unit in previous_units)
        source_unit_ids = tuple(dict.fromkeys(superseded_ids))
        if not source_unit_ids:
            return 0
        if self._faq_invalidator is None:
            raise RuntimeError("FAQ source invalidator is required before replacing manual units")
        return await self._faq_invalidator.mark_review_required(
            tenant_id=tenant_id,
            source_unit_ids=source_unit_ids,
            actor_id="ingestion-worker",
        )

    def _cache_visual_pages(
        self,
        pages: Sequence[ParsedVisualPage],
        *,
        content_hash: str,
        model_version: str,
    ) -> None:
        for page in pages:
            key = ParseCacheKey(
                input_fingerprint=f"document:{content_hash}:page:{page.page_number}",
                parser_version=self._parser_version,
                model_version=model_version,
            )
            self._parse_cache.put_visual_page(key, page)

    async def _embed_units(
        self,
        units: Sequence[RetrievalUnit],
    ) -> list[list[float]]:
        if not units:
            return []
        batch = await self._embedder.embed_texts([unit.text for unit in units])
        if len(batch.vectors) != len(units):
            raise ValueError("embedder returned a different number of vectors than units")
        return batch.vectors


def _redis_settings(settings: Settings) -> RedisSettings:
    return RedisSettings(host=settings.redis_host, port=settings.redis_port)


def _map_arq_status(
    status: JobStatus,
    *,
    success: bool | None = None,
) -> IngestionJobStatus:
    if status is JobStatus.queued:
        return IngestionJobStatus.queued
    if status is JobStatus.in_progress:
        return IngestionJobStatus.running
    if status is JobStatus.complete:
        # arq 的 complete 同时覆盖正常返回与抛异常，只有 success=False 才能判定真失败。
        return IngestionJobStatus.failed if success is False else IngestionJobStatus.succeeded
    if status is JobStatus.not_found:
        return IngestionJobStatus.not_found
    return IngestionJobStatus.failed


def _pipeline_from_context(ctx: Mapping[str, object]) -> IngestionPipeline:
    pipeline = ctx.get("ingestion_pipeline")
    if isinstance(pipeline, IngestionPipeline):
        return pipeline

    settings = ctx.get("settings")
    if not isinstance(settings, Settings):
        settings = get_settings()
    parse_cache = _parse_cache_from_context(ctx, settings)
    store = MilvusManualUnitStore(uri=settings.milvus_uri)
    vision_parser = _optional_vision_parser(settings, ctx, parse_cache=parse_cache)
    parse_router = ParseRouter(vision_available=vision_parser is not None)
    faq_invalidator = (
        PostgresFAQSourceInvalidator(ctx.get("postgres_pool")) if "postgres_pool" in ctx else None
    )

    from equipment_ops_rag_platform.ingestion.pdf_parsing import PdfDocumentParser

    return IngestionPipeline(
        parser=PdfDocumentParser(
            vision_parser=vision_parser,
            parse_router=parse_router,
        ),
        parse_router=parse_router,
        parse_cache=parse_cache,
        embedder=create_embedder(settings),
        store=store,
        history_provider=MilvusCurrentUnitHistoryProvider(store),
        faq_invalidator=faq_invalidator,
        parser_version="pdf-layered-v1",
    )


def _vision_available(settings: Settings, ctx: Mapping[str, object]) -> bool:
    if isinstance(ctx.get("vision_parser"), VisionParser):
        return True
    return settings.vision_provider is not ModelProvider.disabled and bool(settings.bailian_api_key)


def _optional_vision_parser(
    settings: Settings,
    ctx: Mapping[str, object],
    *,
    parse_cache: ParseCacheBackend,
) -> VisionParser | None:
    vision_parser = ctx.get("vision_parser")
    if isinstance(vision_parser, VisionParser):
        return CachedVisionParser(
            vision_parser,
            parse_cache,
            parser_version="pdf-layered-v1",
            model_version=settings.vision_model_id,
        )
    if not _vision_available(settings, ctx):
        return None
    return CachedVisionParser(
        create_vision_parser(settings),
        parse_cache,
        parser_version="pdf-layered-v1",
        model_version=settings.vision_model_id,
    )


def _parse_cache_from_context(
    ctx: Mapping[str, object],
    settings: Settings,
) -> ParseCacheBackend:
    parse_cache = ctx.get("parse_cache")
    if hasattr(parse_cache, "get_visual_page") and hasattr(parse_cache, "put_visual_page"):
        return parse_cache  # type: ignore[return-value]
    return FileSystemParseCache(settings.parse_cache_dir)


def _build_retrieval_units(
    *,
    tenant_id: str,
    manual_id: str,
    document_id: str,
    filename: str,
    parsed: IngestionParsedDocument,
    versions: VersionTriple,
) -> tuple[RetrievalUnit, ...]:
    units: list[RetrievalUnit] = []
    if parsed.text.strip():
        source = SourceMetadata(
            document_id=document_id,
            source_filename=filename,
            page_numbers=(1,),
        )
        section = chunk_prose_section(
            tenant_id=tenant_id,
            manual_id=manual_id,
            section_id=f"{manual_id}:section:root",
            text=parsed.text,
            source=source,
            versions=versions,
        )
        units.extend((section.parent, *section.children))

    for table in _merge_table_fragments(parsed.tables):
        table_type = classify_table(table)
        if table_type is TableType.fault_code:
            try:
                expansion = expand_fault_code_table(table)
            except ValueError:
                # 被判为故障码表但缺规范 code 列（常见于 VLM 噪声表），跳过该表、不阻断整篇入库
                logging.getLogger(__name__).warning(
                    "跳过无法展开的故障码表 table_id=%s", table.table_id
                )
                continue
            units.extend(
                _fault_record_unit(
                    record,
                    tenant_id=tenant_id,
                    manual_id=manual_id,
                    document_id=document_id,
                    filename=filename,
                    versions=versions,
                )
                for record in expansion.records
            )
            continue
        if table_type is TableType.parameter:
            units.append(
                _parameter_table_unit(
                    table,
                    tenant_id=tenant_id,
                    manual_id=manual_id,
                    document_id=document_id,
                    filename=filename,
                    versions=versions,
                )
            )
    return tuple(units)


def _merge_table_fragments(tables: tuple[ParsedTable, ...]) -> tuple[ParsedTable, ...]:
    grouped: dict[str, list[ParsedTable]] = {}
    for table in tables:
        grouped.setdefault(table.table_id, []).append(table)
    return tuple(merge_continued_tables(tuple(items)) for items in grouped.values())


def _fault_record_unit(
    record: FaultCodeRecord,
    *,
    tenant_id: str,
    manual_id: str,
    document_id: str,
    filename: str,
    versions: VersionTriple,
) -> RetrievalUnit:
    source = SourceMetadata(
        document_id=document_id,
        source_filename=filename,
        page_numbers=record.page_numbers,
        table_id=record.source_table_id,
        row_id=str(record.source_row_index),
    )
    fields = FaultCodeFields(
        code=record.code.upper().replace("_", "-"),
        symptom=record.symptom,
        cause=record.cause,
        resolution=record.resolution,
    )
    return RetrievalUnit(
        unit_id=f"{manual_id}:fault:{fields.code}",
        tenant_id=tenant_id,
        manual_id=manual_id,
        unit_type=UnitType.fault_code,
        text=_fault_record_text(fields),
        source=source,
        versions=versions,
        parent_unit_id=record.source_table_id,
        fault_code=fields,
    )


def _parameter_table_unit(
    table: ParsedTable,
    *,
    tenant_id: str,
    manual_id: str,
    document_id: str,
    filename: str,
    versions: VersionTriple,
) -> RetrievalUnit:
    source = SourceMetadata(
        document_id=document_id,
        source_filename=filename,
        page_numbers=table.page_numbers,
        table_id=table.table_id,
    )
    first_row = table.rows[0] if table.rows else ()
    return RetrievalUnit(
        unit_id=f"{manual_id}:parameter:{table.table_id}",
        tenant_id=tenant_id,
        manual_id=manual_id,
        unit_type=UnitType.parameter,
        text=_table_text(table),
        source=source,
        versions=versions,
        parameter=ParameterFields(
            name=first_row[0] if first_row else table.table_id,
            value=first_row[1] if len(first_row) > 1 else None,
            unit=first_row[2] if len(first_row) > 2 else None,
        ),
    )


def _fault_record_text(fields: FaultCodeFields) -> str:
    return "；".join(
        part
        for part in (
            fields.code,
            fields.symptom,
            fields.cause,
            fields.resolution,
        )
        if part
    )


def _table_text(table: ParsedTable) -> str:
    rows = [" | ".join(table.headers)]
    rows.extend(" | ".join(row) for row in table.rows)
    return "\n".join(rows)


def _parse_result(
    before_decision: ParseRouteDecision,
    after_decision: ParseRouteDecision,
) -> dict[str, object]:
    return {
        "before_tier": before_decision.tier,
        "before_reasons": [reason.value for reason in before_decision.reasons],
        "after_tier": after_decision.tier,
        "after_reasons": [reason.value for reason in after_decision.reasons],
        "degraded": before_decision.degraded or after_decision.degraded,
    }


def _diff_counts(plan: UnitDiffPlan) -> dict[str, int]:
    return {
        DiffAction.add.value: len(plan.add),
        DiffAction.reuse.value: len(plan.reuse),
        DiffAction.reembed.value: len(plan.reembed),
        DiffAction.supersede.value: len(plan.supersede),
    }


def _embedding_model_id(embedder: Embedder) -> str:
    return str(getattr(embedder, "model_id", "bge-m3-onnx-int8"))


def _required_str(payload: Mapping[str, object], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"payload.{key} is required")
    return value


def _manual_id_from_filename(filename: str) -> str:
    return filename.rsplit(".", 1)[0].replace(" ", "-").lower()
