import hashlib
import logging
import time
from collections.abc import Mapping, Sequence
from typing import Annotated, Protocol

from arq.connections import RedisSettings, create_pool
from arq.jobs import DeserializationError, Job, JobResult, JobStatus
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
from equipment_ops_rag_platform.domain.ingestion_jobs import (
    IngestionJobRecord,
    IngestionJobStage,
    IngestionJobStatus,
)
from equipment_ops_rag_platform.faq import FAQSourceInvalidator
from equipment_ops_rag_platform.ingestion.blob_store import DocumentBlobStore
from equipment_ops_rag_platform.ingestion.chunking import (
    build_prose_sections_from_blocks,
    chunk_prose_sections,
)
from equipment_ops_rag_platform.ingestion.diffing import DiffAction, UnitDiffPlan, diff_units
from equipment_ops_rag_platform.ingestion.lifecycle import (
    ManualVersionLifecycle,
    UnitLineageEvent,
)
from equipment_ops_rag_platform.ingestion.normalization import NormalizedDocument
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
from equipment_ops_rag_platform.ingestion.quality import (
    evaluate_document_quality,
    require_publishable_quality,
)
from equipment_ops_rag_platform.ingestion.tables import (
    FaultCodeRecord,
    ParameterRecord,
    ParsedTable,
    TableType,
    classify_table,
    expand_fault_code_table,
    expand_parameter_table,
    is_suspected_fault_code_table,
    merge_adjacent_table_fragments,
)
from equipment_ops_rag_platform.ingestion.vision_repair import MinerUVisionRepairer
from equipment_ops_rag_platform.model_serving import create_embedder, create_vision_parser
from equipment_ops_rag_platform.model_serving.ports import Embedder, VisionParser
from equipment_ops_rag_platform.model_serving.types import ParsedVisualPage
from equipment_ops_rag_platform.observability.metrics import (
    increment_ingestion_queue_depth,
    record_ingestion_duration,
    record_ingestion_quality,
    record_ingestion_stage,
)
from equipment_ops_rag_platform.observability.tracing import (
    IngestionTrace,
    create_langfuse_trace_recorder,
)
from equipment_ops_rag_platform.storage.milvus import MilvusManualUnitStore
from equipment_ops_rag_platform.storage.postgres import (
    PostgresFAQSourceInvalidator,
    PostgresIngestionJobStageWriter,
    PostgresManualVersionLifecycle,
)


class EnqueuedIngestionJob(BaseModel):
    job_id: str
    status: IngestionJobStatus
    filename: str
    content_hash: str
    tenant_id: str
    manual_id: str
    manual_version_id: str
    document_id: str
    idempotent: bool = False
    compatibility_mode: bool = False


class IngestionJobState(BaseModel):
    job_id: str
    status: IngestionJobStatus


class IngestionTaskQueue(Protocol):
    async def enqueue_document(
        self,
        *,
        tenant_id: str,
        filename: str,
        storage_key: str,
        content_hash: str,
        content_size: int,
        manual_id: str,
        manual_version_id: str,
        document_id: str,
        job_id: str,
        declaration_mode: str,
        idempotent: bool = False,
        compatibility_mode: bool = False,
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
        storage_key: str,
        content_hash: str,
        content_size: int,
        manual_id: str,
        manual_version_id: str,
        document_id: str,
        job_id: str,
        declaration_mode: str,
        idempotent: bool = False,
        compatibility_mode: bool = False,
    ) -> EnqueuedIngestionJob:
        payload = {
            "tenant_id": tenant_id,
            "filename": filename,
            "storage_key": storage_key,
            "content_hash": content_hash,
            "content_size": content_size,
            "manual_id": manual_id,
            "manual_version_id": manual_version_id,
            "document_id": document_id,
            "ingestion_job_id": job_id,
            "declaration_mode": declaration_mode,
            "idempotent": idempotent,
            "compatibility_mode": compatibility_mode,
        }
        redis = await create_pool(_redis_settings(self._settings))
        try:
            await redis.enqueue_job(
                "ingest_document",
                payload,
                _job_id=job_id,
                _queue_name=self._settings.ingestion_queue_name,
            )
            increment_ingestion_queue_depth(1)
        finally:
            await redis.close()
        return EnqueuedIngestionJob(
            job_id=job_id,
            status=IngestionJobStatus.queued,
            filename=filename,
            content_hash=content_hash,
            tenant_id=tenant_id,
            manual_id=manual_id,
            manual_version_id=manual_version_id,
            document_id=document_id,
            idempotent=idempotent,
            compatibility_mode=compatibility_mode,
        )

    async def get_job_status(self, job_id: str, *, tenant_id: str) -> IngestionJobState:
        redis = await create_pool(_redis_settings(self._settings))
        try:
            job = Job(job_id, redis, _queue_name=self._settings.ingestion_queue_name)
            status = await job.status()
            success: bool | None = None
            if status is JobStatus.complete:
                try:
                    info: JobResult | None = await job.result_info()
                except DeserializationError:
                    logging.getLogger(__name__).warning(
                        "Unable to deserialize result for completed ingestion job %s",
                        job_id,
                    )
                    success = False
                else:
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
        return await pipeline.run(_hydrate_document_payload(ctx, payload))
    finally:
        increment_ingestion_queue_depth(-1)


class IngestionSourceError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _hydrate_document_payload(
    ctx: Mapping[str, object],
    payload: Mapping[str, object],
) -> Mapping[str, object]:
    if "content" in payload or "storage_key" not in payload:
        return payload
    blob_store = ctx.get("document_blob_store")
    if blob_store is None:
        raise IngestionSourceError("document_blob_store_unavailable")
    storage_key = _required_str(payload, "storage_key")
    expected_hash = _required_str(payload, "content_hash")
    if not _document_blob_store(blob_store).exists(storage_key):
        raise IngestionSourceError("document_blob_missing")

    digest = hashlib.sha256()
    parts: list[bytes] = []
    try:
        with _document_blob_store(blob_store).open(storage_key) as source:
            while chunk := source.read(1024 * 1024):
                digest.update(chunk)
                parts.append(chunk)
    except FileNotFoundError as exc:
        raise IngestionSourceError("document_blob_missing") from exc
    if digest.hexdigest() != expected_hash:
        raise IngestionSourceError("document_blob_hash_mismatch")
    content = b"".join(parts)
    expected_size = payload.get("content_size")
    if isinstance(expected_size, int) and len(content) != expected_size:
        raise IngestionSourceError("document_blob_size_mismatch")
    return {**payload, "content": content}


def _document_blob_store(value: object) -> DocumentBlobStore:
    return value  # type: ignore[return-value]


class IngestionParsedDocument(BaseModel):
    text: str = ""
    tables: tuple[ParsedTable, ...] = ()
    page_signals: PageStructureSignals = Field(default_factory=PageStructureSignals)
    product_quality: ParseProductQuality = Field(default_factory=ParseProductQuality)
    visual_pages: tuple[ParsedVisualPage, ...] = ()
    normalized_document: NormalizedDocument | None = None
    diagnostics: dict[str, object] = Field(default_factory=dict)


class IngestionDocumentParser(Protocol):
    async def parse(self, payload: Mapping[str, object]) -> IngestionParsedDocument:
        """Parse a queued payload into text, tables, and routing signals."""


class UnitHistoryProvider(Protocol):
    def previous_units(self, *, tenant_id: str, manual_id: str) -> tuple[RetrievalUnit, ...]:
        """Return current-version units for idempotent diffing."""

    def previous_vectors(
        self,
        *,
        tenant_id: str,
        unit_pks: tuple[str, ...],
    ) -> dict[str, tuple[float, ...]]:
        """Return dense vectors keyed by previous physical unit identity."""


class IngestionJobProgress(Protocol):
    async def get(self, *, tenant_id: str, job_id: str) -> IngestionJobRecord | None:
        """Return the durable checkpoint used to resume or short-circuit a retry."""

    async def transition(
        self,
        *,
        tenant_id: str,
        job_id: str,
        target_stage: IngestionJobStage,
        error_code: str | None = None,
        result: dict[str, object] | None = None,
    ) -> IngestionJobRecord:
        """Persist one idempotent ingestion stage boundary."""


class IngestionTraceRecorder(Protocol):
    def record_ingestion_trace(self, trace: IngestionTrace) -> None:
        """Record bounded ingestion decisions without document content."""


class MilvusCurrentUnitHistoryProvider:
    def __init__(self, store: MilvusManualUnitStore) -> None:
        self._store = store

    def previous_units(self, *, tenant_id: str, manual_id: str) -> tuple[RetrievalUnit, ...]:
        return self._store.list_current_units(tenant_id=tenant_id, manual_id=manual_id)

    def previous_vectors(
        self,
        *,
        tenant_id: str,
        unit_pks: tuple[str, ...],
    ) -> dict[str, tuple[float, ...]]:
        return self._store.get_unit_vectors(tenant_id=tenant_id, unit_pks=unit_pks)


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
        version_lifecycle: ManualVersionLifecycle | None = None,
        job_progress: IngestionJobProgress | None = None,
        trace_recorder: IngestionTraceRecorder | None = None,
        parser_version: str = "bootstrap-v1",
    ) -> None:
        self._parser = parser
        self._parse_router = parse_router
        self._parse_cache = parse_cache
        self._embedder = embedder
        self._store = store
        self._history_provider = history_provider
        self._faq_invalidator = faq_invalidator
        self._version_lifecycle = version_lifecycle
        self._job_progress = job_progress
        self._trace_recorder = trace_recorder
        self._parser_version = parser_version

    async def run(self, payload: Mapping[str, object]) -> dict[str, object]:
        started_at = time.perf_counter()
        tenant_id = _required_str(payload, "tenant_id")
        filename = _required_str(payload, "filename")
        content_hash = _required_str(payload, "content_hash")
        manual_id = _required_str(payload, "manual_id")
        manual_version_id = _required_str(payload, "manual_version_id")
        document_id = _required_str(payload, "document_id")
        ingestion_job_id = _required_str(payload, "ingestion_job_id")

        current_job = await self._current_job(
            tenant_id=tenant_id,
            job_id=ingestion_job_id,
        )
        if current_job is not None and current_job.stage is IngestionJobStage.completed:
            return current_job.result

        if self._version_lifecycle is not None:
            await self._version_lifecycle.ensure_staging(
                tenant_id=tenant_id,
                manual_id=manual_id,
                manual_version_id=manual_version_id,
                document_id=document_id,
                ingestion_job_id=ingestion_job_id,
                content_hash=content_hash,
            )
        await self._transition_job(
            tenant_id=tenant_id,
            job_id=ingestion_job_id,
            target_stage=IngestionJobStage.parsing,
        )
        try:
            result = await self._run_version(
                payload=payload,
                tenant_id=tenant_id,
                filename=filename,
                content_hash=content_hash,
                manual_id=manual_id,
                manual_version_id=manual_version_id,
                document_id=document_id,
                ingestion_job_id=ingestion_job_id,
            )
            await self._transition_job(
                tenant_id=tenant_id,
                job_id=ingestion_job_id,
                target_stage=IngestionJobStage.completed,
                result=result,
            )
            record_ingestion_duration(
                outcome="succeeded", seconds=time.perf_counter() - started_at
            )
            self._record_ingestion_trace(
                tenant_id=tenant_id,
                job_id=ingestion_job_id,
                manual_id=manual_id,
                manual_version_id=manual_version_id,
                outcome="succeeded",
                result=result,
            )
            return result
        except Exception as exc:
            lifecycle_error: Exception | None = None
            if self._version_lifecycle is not None:
                try:
                    await self._version_lifecycle.mark_failed(
                        tenant_id=tenant_id,
                        manual_id=manual_id,
                        manual_version_id=manual_version_id,
                        reason=f"{type(exc).__name__}: {exc}",
                    )
                except Exception as mark_failed_error:
                    lifecycle_error = mark_failed_error
            await self._transition_job(
                tenant_id=tenant_id,
                job_id=ingestion_job_id,
                target_stage=IngestionJobStage.failed,
                error_code=_safe_error_code(exc),
                result=_safe_error_result(exc),
            )
            record_ingestion_duration(
                outcome="failed", seconds=time.perf_counter() - started_at
            )
            self._record_ingestion_trace(
                tenant_id=tenant_id,
                job_id=ingestion_job_id,
                manual_id=manual_id,
                manual_version_id=manual_version_id,
                outcome="failed",
                error_code=_safe_error_code(exc),
                result=_safe_error_result(exc),
            )
            if lifecycle_error is not None:
                raise RuntimeError(
                    "ingestion failed and the manual version could not be marked failed"
                ) from lifecycle_error
            raise

    async def _current_job(
        self,
        *,
        tenant_id: str,
        job_id: str,
    ) -> IngestionJobRecord | None:
        if self._job_progress is None:
            return None
        get_job = getattr(self._job_progress, "get", None)
        if get_job is None:
            return None
        return await get_job(tenant_id=tenant_id, job_id=job_id)

    async def _run_version(
        self,
        *,
        payload: Mapping[str, object],
        tenant_id: str,
        filename: str,
        content_hash: str,
        manual_id: str,
        manual_version_id: str,
        document_id: str,
        ingestion_job_id: str,
    ) -> dict[str, object]:

        parsed = await self._parser.parse(payload)
        await self._transition_job(
            tenant_id=tenant_id,
            job_id=ingestion_job_id,
            target_stage=IngestionJobStage.normalizing,
        )
        before_decision = self._parse_router.route_before_parse(parsed.page_signals)
        after_decision = self._parse_router.route_after_parse(parsed.product_quality)
        self._cache_visual_pages(
            parsed.visual_pages,
            content_hash=content_hash,
            model_version=str(payload.get("vision_model_id") or "unconfigured"),
        )

        versions = VersionTriple(
            source_manual_version=manual_version_id,
            parser_version=self._parser_version,
            embedding_model_id=_embedding_model_id(self._embedder),
        )
        await self._transition_job(
            tenant_id=tenant_id,
            job_id=ingestion_job_id,
            target_stage=IngestionJobStage.validating,
        )
        parse_issues = _collect_parse_issues(parsed)
        quality = evaluate_document_quality(
            parsed.normalized_document,
            parse_issues=parse_issues,
        )
        if not quality.publishable:
            from equipment_ops_rag_platform.ingestion.quality import IngestionQualityError

            raise IngestionQualityError(
                quality.error_code or "ingestion_quality_failed",
                result={
                    "parse_issues": parse_issues,
                    "quality": quality.model_dump(mode="json"),
                },
            )
        require_publishable_quality(quality)
        record_ingestion_quality(
            isolated_blocks=quality.isolated_block_count,
            parse_issues=len(parse_issues),
            visual_calls=len(parsed.visual_pages),
            degraded=quality.degraded,
        )
        await self._transition_job(
            tenant_id=tenant_id,
            job_id=ingestion_job_id,
            target_stage=IngestionJobStage.embedding,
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
        units_to_embed = tuple(item.unit for item in (*diff_plan.add, *diff_plan.reembed))
        embedded_vectors = await self._embed_units(units_to_embed)
        await self._transition_job(
            tenant_id=tenant_id,
            job_id=ingestion_job_id,
            target_stage=IngestionJobStage.indexing,
        )
        snapshot_vectors = self._snapshot_vectors(
            tenant_id=tenant_id,
            current_units=current_units,
            units_to_embed=units_to_embed,
            embedded_vectors=embedded_vectors,
            diff_plan=diff_plan,
        )
        upserted = self._store.upsert_units(current_units, snapshot_vectors)
        reconciliation = self._store.validate_version_snapshot(current_units)
        if not reconciliation.valid:
            raise RuntimeError(
                f"manual version snapshot reconciliation failed: {reconciliation.errors}"
            )
        await self._transition_job(
            tenant_id=tenant_id,
            job_id=ingestion_job_id,
            target_stage=IngestionJobStage.publishing,
        )
        if self._version_lifecycle is not None:
            await self._version_lifecycle.record_lineage(
                tenant_id=tenant_id,
                manual_id=manual_id,
                manual_version_id=manual_version_id,
                events=_lineage_events(diff_plan),
            )
            await self._version_lifecycle.mark_indexed(
                tenant_id=tenant_id,
                manual_id=manual_id,
                manual_version_id=manual_version_id,
            )
        invalidated_faqs = await self._invalidate_stale_faqs(
            tenant_id=tenant_id,
            diff_plan=diff_plan,
        )
        if self._version_lifecycle is not None:
            await self._version_lifecycle.publish(
                tenant_id=tenant_id,
                manual_id=manual_id,
                manual_version_id=manual_version_id,
            )

        return {
            "status": "succeeded",
            "tenant_id": tenant_id,
            "filename": filename,
            "content_hash": content_hash,
            "manual_id": manual_id,
            "manual_version_id": manual_version_id,
            "document_id": document_id,
            "parse": _parse_result(before_decision, after_decision),
            "diff": _diff_counts(diff_plan),
            "faqs": {"review_required": invalidated_faqs},
            "parse_issues": parse_issues,
            "quality": quality.model_dump(mode="json"),
            "diagnostics": parsed.diagnostics,
            "units": {
                "total": len(current_units),
                "embedded": len(units_to_embed),
                "reused_vectors": len(diff_plan.reuse_vector),
                "upserted": upserted,
                "reconciled": reconciliation.valid,
            },
        }

    async def _transition_job(
        self,
        *,
        tenant_id: str,
        job_id: str,
        target_stage: IngestionJobStage,
        error_code: str | None = None,
        result: dict[str, object] | None = None,
    ) -> None:
        if self._job_progress is None:
            record_ingestion_stage(target_stage.value)
            return
        record_ingestion_stage(target_stage.value)
        await self._job_progress.transition(
            tenant_id=tenant_id,
            job_id=job_id,
            target_stage=target_stage,
            error_code=error_code,
            result=result,
        )

    def _record_ingestion_trace(
        self,
        *,
        tenant_id: str,
        job_id: str,
        manual_id: str,
        manual_version_id: str,
        outcome: str,
        error_code: str | None = None,
        result: dict[str, object],
    ) -> None:
        if self._trace_recorder is None:
            return
        parse_issues = result.get("parse_issues")
        units = result.get("units")
        quality = result.get("quality")
        self._trace_recorder.record_ingestion_trace(
            IngestionTrace(
                trace_id=job_id,
                tenant_id=tenant_id,
                ingestion_job_id=job_id,
                manual_id=manual_id,
                manual_version_id=manual_version_id,
                parser_version=self._parser_version,
                outcome=outcome,
                error_code=error_code,
                metadata={
                    "parse_issue_count": (
                        len(parse_issues) if isinstance(parse_issues, list) else 0
                    ),
                    "unit_count": (
                        int(units.get("total", 0)) if isinstance(units, dict) else 0
                    ),
                    "degraded": (
                        bool(quality.get("degraded", False))
                        if isinstance(quality, dict)
                        else False
                    ),
                },
            )
        )

    def _snapshot_vectors(
        self,
        *,
        tenant_id: str,
        current_units: tuple[RetrievalUnit, ...],
        units_to_embed: tuple[RetrievalUnit, ...],
        embedded_vectors: list[list[float]],
        diff_plan: UnitDiffPlan,
    ) -> list[Sequence[float]]:
        vectors_by_unit_pk = {
            _required_unit_pk(unit): vector
            for unit, vector in zip(units_to_embed, embedded_vectors, strict=True)
        }
        reused_items = diff_plan.reuse_vector
        if reused_items:
            if self._history_provider is None:
                raise RuntimeError("unit history provider is required to reuse vectors")
            previous_unit_pks = tuple(
                item.previous_unit_pk for item in reused_items if item.previous_unit_pk is not None
            )
            previous_vectors = self._history_provider.previous_vectors(
                tenant_id=tenant_id,
                unit_pks=previous_unit_pks,
            )
            for item in reused_items:
                previous_unit_pk = item.previous_unit_pk
                if previous_unit_pk is None or previous_unit_pk not in previous_vectors:
                    raise RuntimeError("reusable unit vector is missing from the current version")
                vectors_by_unit_pk[_required_unit_pk(item.unit)] = previous_vectors[
                    previous_unit_pk
                ]
        missing = [
            _required_unit_pk(unit)
            for unit in current_units
            if _required_unit_pk(unit) not in vectors_by_unit_pk
        ]
        if missing:
            raise RuntimeError(f"version snapshot is missing vectors: {missing}")
        return [vectors_by_unit_pk[_required_unit_pk(unit)] for unit in current_units]

    async def _invalidate_stale_faqs(
        self,
        *,
        tenant_id: str,
        diff_plan: UnitDiffPlan,
    ) -> int:
        superseded_ids = [
            item.previous_unit_pk or item.unit.unit_pk or item.unit.unit_id
            for item in (*diff_plan.reuse_vector, *diff_plan.reembed, *diff_plan.remove)
        ]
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
    configured_store = ctx.get("manual_unit_store")
    store = (
        configured_store
        if isinstance(configured_store, MilvusManualUnitStore)
        else MilvusManualUnitStore(
            uri=settings.milvus_uri,
            read_collection_name=settings.milvus_read_collection,
            write_collection_name=settings.milvus_write_collection,
            allow_legacy_writes=settings.milvus_allow_legacy_writes,
        )
    )
    vision_parser = _optional_vision_parser(settings, ctx, parse_cache=parse_cache)
    parse_router = ParseRouter(vision_available=vision_parser is not None)
    postgres_pool = ctx.get("postgres_pool")
    faq_invalidator = (
        PostgresFAQSourceInvalidator(postgres_pool) if postgres_pool is not None else None
    )
    version_lifecycle = (
        PostgresManualVersionLifecycle(postgres_pool) if postgres_pool is not None else None
    )
    job_progress = (
        PostgresIngestionJobStageWriter(postgres_pool) if postgres_pool is not None else None
    )
    trace_recorder = create_langfuse_trace_recorder(settings)

    if settings.ingestion_parser_backend == "mineru":
        parser = _create_mineru_document_parser(settings, parse_cache, vision_parser)
        parser_version = f"mineru-{settings.mineru_version}"
    elif settings.ingestion_parser_backend == "legacy":
        parser = _create_legacy_document_parser(vision_parser, parse_router)
        parser_version = "pdf-layered-v1"
    elif settings.ingestion_parser_backend == "shadow":
        from equipment_ops_rag_platform.ingestion.shadow import (
            ShadowIngestionDocumentParser,
        )

        parser = ShadowIngestionDocumentParser(
            primary=_create_legacy_document_parser(vision_parser, parse_router),
            candidate=_create_mineru_document_parser(settings, parse_cache, vision_parser),
        )
        parser_version = "pdf-layered-v1+mineru-shadow"
    else:
        raise ValueError("unsupported ingestion_parser_backend")

    return IngestionPipeline(
        parser=parser,
        parse_router=parse_router,
        parse_cache=parse_cache,
        embedder=create_embedder(settings),
        store=store,
        history_provider=MilvusCurrentUnitHistoryProvider(store),
        faq_invalidator=faq_invalidator,
        version_lifecycle=version_lifecycle,
        job_progress=job_progress,
        trace_recorder=trace_recorder,
        parser_version=parser_version,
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
            parser_version=(
                f"{settings.vision_prompt_version}:"
                f"{settings.vision_schema_version}:dpi-{settings.vision_render_dpi}"
            ),
            model_version=settings.vision_model_id,
        )
    if not _vision_available(settings, ctx):
        return None
    return CachedVisionParser(
        create_vision_parser(settings),
        parse_cache,
        parser_version=(
            f"{settings.vision_prompt_version}:"
            f"{settings.vision_schema_version}:dpi-{settings.vision_render_dpi}"
        ),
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
    if parsed.normalized_document is not None:
        sections = build_prose_sections_from_blocks(
            tenant_id=tenant_id,
            manual_id=manual_id,
            document_id=document_id,
            source_filename=filename,
            blocks=parsed.normalized_document.blocks,
            versions=versions,
        )
        for section in sections:
            units.extend((section.parent, *section.children))
    elif parsed.text.strip():
        source = SourceMetadata(
            document_id=document_id,
            source_filename=filename,
            page_numbers=(1,),
        )
        sections = chunk_prose_sections(
            tenant_id=tenant_id,
            manual_id=manual_id,
            section_id=f"{manual_id}:section:root",
            text=parsed.text,
            source=source,
            versions=versions,
        )
        for section in sections:
            units.extend((section.parent, *section.children))

    for table in _merge_table_fragments(parsed.tables):
        table_type = classify_table(table)
        if table_type is TableType.fault_code:
            try:
                expansion = expand_fault_code_table(table)
            except ValueError:
                logging.getLogger(__name__).warning(
                    "隔离无法展开的故障码表行 table_id=%s", table.table_id
                )
                continue
            if not expansion.records:
                continue
            accepted_table = table.model_copy(
                update={
                    "rows": tuple(
                        table.rows[record.source_row_index] for record in expansion.records
                    )
                }
            )
            table_parent = _table_parent_unit(
                accepted_table,
                table_type=table_type,
                tenant_id=tenant_id,
                manual_id=manual_id,
                document_id=document_id,
                filename=filename,
                versions=versions,
            )
            units.append(table_parent)
            units.extend(
                _fault_record_unit(
                    record,
                    tenant_id=tenant_id,
                    manual_id=manual_id,
                    document_id=document_id,
                    filename=filename,
                    versions=versions,
                    parent_unit_id=table_parent.unit_id,
                )
                for record in expansion.records
            )
            continue
        if table_type is TableType.parameter:
            expansion = expand_parameter_table(table)
            if not expansion.records:
                continue
            accepted_table = table.model_copy(
                update={
                    "rows": tuple(
                        table.rows[record.source_row_index] for record in expansion.records
                    )
                }
            )
            table_parent = _table_parent_unit(
                accepted_table,
                table_type=table_type,
                tenant_id=tenant_id,
                manual_id=manual_id,
                document_id=document_id,
                filename=filename,
                versions=versions,
            )
            units.append(table_parent)
            units.extend(
                _parameter_record_unit(
                    record,
                    tenant_id=tenant_id,
                    manual_id=manual_id,
                    document_id=document_id,
                    filename=filename,
                    versions=versions,
                    parent_unit_id=table_parent.unit_id,
                )
                for record in expansion.records
            )
            continue
        if is_suspected_fault_code_table(table):
            logging.getLogger(__name__).warning(
                "隔离无合法 code 行的疑似故障码表 table_id=%s", table.table_id
            )
            continue
        units.append(
            _table_parent_unit(
                table,
                table_type=table_type,
                tenant_id=tenant_id,
                manual_id=manual_id,
                document_id=document_id,
                filename=filename,
                versions=versions,
            )
        )
    return tuple(units)


def _collect_parse_issues(parsed: IngestionParsedDocument) -> list[dict[str, object]]:
    issues: list[dict[str, object]] = []
    if parsed.normalized_document is not None:
        issues.extend(
            {
                "code": issue.code,
                "page_numbers": [issue.page_number],
                "block_id": issue.block_id,
                "retriable": issue.retriable,
            }
            for issue in parsed.normalized_document.parse_issues
        )

    merge_result = merge_adjacent_table_fragments(parsed.tables)
    issues.extend(
        {
            "code": issue.code,
            "page_numbers": list(issue.page_numbers),
            "table_id": issue.table_id,
            "block_ids": list(issue.source_block_ids),
            "retriable": issue.retriable,
        }
        for issue in merge_result.parse_issues
    )
    for table in merge_result.tables:
        table_type = classify_table(table)
        if table_type is TableType.fault_code:
            expansion = expand_fault_code_table(table)
            issues.extend(
                _isolated_row_issue(table, row.reason, row.source_row_index, retriable=True)
                for row in expansion.isolated_rows
            )
        elif table_type is TableType.parameter:
            expansion = expand_parameter_table(table)
            issues.extend(
                _isolated_row_issue(table, row.reason, row.source_row_index)
                for row in expansion.isolated_rows
            )
        elif is_suspected_fault_code_table(table):
            issues.append(
                {
                    "code": "suspected_fault_table_without_valid_rows",
                    "page_numbers": list(table.page_numbers),
                    "table_id": table.table_id,
                    "block_ids": list(table.source_block_ids),
                    "retriable": True,
                }
            )
    return issues


def _create_legacy_document_parser(
    vision_parser: VisionParser | None,
    parse_router: ParseRouter,
) -> IngestionDocumentParser:
    from equipment_ops_rag_platform.ingestion.pdf_parsing import PdfDocumentParser

    return PdfDocumentParser(vision_parser=vision_parser, parse_router=parse_router)


def _create_mineru_document_parser(
    settings: Settings,
    parse_cache: ParseCacheBackend,
    vision_parser: VisionParser | None,
) -> IngestionDocumentParser:
    from equipment_ops_rag_platform.ingestion.mineru import HttpMinerUClient
    from equipment_ops_rag_platform.ingestion.mineru_parser import MinerUDocumentParser

    return MinerUDocumentParser(
        client=HttpMinerUClient(
            base_url=settings.mineru_base_url,
            expected_version=settings.mineru_version,
            expected_protocol_version=settings.mineru_protocol_version,
            connect_timeout_seconds=settings.mineru_connect_timeout_seconds,
            read_timeout_seconds=settings.mineru_read_timeout_seconds,
            request_timeout_seconds=settings.mineru_request_timeout_seconds,
        ),
        parser_version=settings.mineru_version,
        config_fingerprint=settings.mineru_config_fingerprint,
        parse_cache=parse_cache,
        vision_repairer=MinerUVisionRepairer(
            vision_parser,
            enabled=settings.vision_fallback_enabled,
            max_pages=settings.vision_max_pages_per_job,
            max_calls=settings.vision_max_calls_per_job,
            render_dpi=settings.vision_render_dpi,
        ),
    )


def _isolated_row_issue(
    table: ParsedTable,
    code: str,
    row_index: int,
    *,
    retriable: bool = False,
) -> dict[str, object]:
    return {
        "code": code,
        "page_numbers": list(table.page_numbers),
        "table_id": table.table_id,
        "row_index": row_index,
        "block_ids": list(table.source_block_ids),
        "retriable": retriable,
    }


def _merge_table_fragments(tables: tuple[ParsedTable, ...]) -> tuple[ParsedTable, ...]:
    return merge_adjacent_table_fragments(tables).tables


def _fault_record_unit(
    record: FaultCodeRecord,
    *,
    tenant_id: str,
    manual_id: str,
    document_id: str,
    filename: str,
    versions: VersionTriple,
    parent_unit_id: str,
) -> RetrievalUnit:
    source = SourceMetadata(
        document_id=document_id,
        source_filename=filename,
        page_numbers=record.page_numbers,
        bounding_boxes=record.bounding_boxes,
        block_ids=record.source_block_ids,
        section_path=record.section_path,
        table_id=record.source_table_id,
        row_id=str(record.source_row_index),
        parser_backend=record.parser_backend,
        parser_version=record.parser_version or versions.parser_version,
        config_fingerprint=record.config_fingerprint,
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
        parent_unit_id=parent_unit_id,
        fault_code=fields,
    )


def _parameter_record_unit(
    record: ParameterRecord,
    *,
    tenant_id: str,
    manual_id: str,
    document_id: str,
    filename: str,
    versions: VersionTriple,
    parent_unit_id: str,
) -> RetrievalUnit:
    source = SourceMetadata(
        document_id=document_id,
        source_filename=filename,
        page_numbers=record.page_numbers,
        bounding_boxes=record.bounding_boxes,
        block_ids=record.source_block_ids,
        section_path=record.section_path,
        table_id=record.source_table_id,
        row_id=str(record.source_row_index),
        parser_backend=record.parser_backend,
        parser_version=record.parser_version or versions.parser_version,
        config_fingerprint=record.config_fingerprint,
    )
    fields = ParameterFields(
        name=record.name,
        value=record.value,
        unit=record.unit,
        description=record.description,
    )
    return RetrievalUnit(
        unit_id=f"{manual_id}:parameter:{record.source_table_id}:{record.source_row_index}",
        tenant_id=tenant_id,
        manual_id=manual_id,
        unit_type=UnitType.parameter,
        text=_parameter_record_text(fields),
        source=source,
        versions=versions,
        parent_unit_id=parent_unit_id,
        parameter=fields,
    )


def _table_parent_unit(
    table: ParsedTable,
    *,
    table_type: TableType,
    tenant_id: str,
    manual_id: str,
    document_id: str,
    filename: str,
    versions: VersionTriple,
) -> RetrievalUnit:
    return RetrievalUnit(
        unit_id=f"{manual_id}:table:{table.table_id}",
        tenant_id=tenant_id,
        manual_id=manual_id,
        unit_type=UnitType.table,
        text=_table_parent_text(table, table_type),
        source=SourceMetadata(
            document_id=document_id,
            source_filename=filename,
            page_numbers=table.page_numbers,
            bounding_boxes=table.bounding_boxes,
            block_ids=table.source_block_ids,
            section_path=table.section_path,
            table_id=table.table_id,
            parser_backend=table.parser_backend,
            parser_version=table.parser_version or versions.parser_version,
            config_fingerprint=table.config_fingerprint,
            quality_status="accepted",
        ),
        versions=versions,
        metadata={
            "table_type": table_type.value,
            "caption": list(table.caption),
            "row_count": len(table.rows),
        },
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


def _parameter_record_text(fields: ParameterFields) -> str:
    return "；".join(
        part
        for part in (fields.name, fields.value, fields.unit, fields.description)
        if part
    )


def _table_text(table: ParsedTable) -> str:
    rows = [" | ".join(table.headers)]
    rows.extend(" | ".join(row) for row in table.rows)
    return "\n".join(rows)


def _table_parent_text(table: ParsedTable, table_type: TableType) -> str:
    if table_type is TableType.unknown:
        return _table_text(table)
    context = [
        " / ".join(table.section_path),
        "；".join(table.caption),
        " | ".join(table.headers),
        f"共 {len(table.rows)} 行；完整内容见行级检索单元。",
    ]
    return "\n".join(part for part in context if part)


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


def _safe_error_code(exc: Exception) -> str:
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code and len(code) <= 100:
        return code
    return "ingestion_failed"


def _safe_error_result(exc: Exception) -> dict[str, object]:
    result = getattr(exc, "result", None)
    return result if isinstance(result, dict) else {}


def _diff_counts(plan: UnitDiffPlan) -> dict[str, int]:
    return {
        DiffAction.add.value: len(plan.add),
        DiffAction.reuse_vector.value: len(plan.reuse_vector),
        DiffAction.reembed.value: len(plan.reembed),
        DiffAction.remove.value: len(plan.remove),
    }


def _lineage_events(plan: UnitDiffPlan) -> tuple[UnitLineageEvent, ...]:
    events: list[UnitLineageEvent] = []
    for item in (*plan.add, *plan.reuse_vector, *plan.reembed, *plan.remove):
        unit = item.unit
        logical_unit_id = unit.logical_unit_id or unit.unit_id
        content_fingerprint = unit.content_fingerprint
        if content_fingerprint is None:
            raise ValueError("retrieval unit is missing content_fingerprint")
        events.append(
            UnitLineageEvent(
                action=item.action,
                logical_unit_id=logical_unit_id,
                previous_version_id=item.previous_manual_version_id,
                previous_unit_pk=item.previous_unit_pk,
                new_unit_pk=None if item.action is DiffAction.remove else _required_unit_pk(unit),
                content_fingerprint=content_fingerprint,
            )
        )
    return tuple(events)


def _embedding_model_id(embedder: Embedder) -> str:
    return str(getattr(embedder, "model_id", "bge-m3-onnx-int8"))


def _required_str(payload: Mapping[str, object], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"payload.{key} is required")
    return value


def _required_unit_pk(unit: RetrievalUnit) -> str:
    if unit.unit_pk is None:
        raise ValueError("retrieval unit is missing unit_pk")
    return unit.unit_pk
