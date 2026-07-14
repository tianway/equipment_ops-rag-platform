from collections.abc import Mapping
from time import perf_counter
from typing import Protocol

from equipment_ops_rag_platform.ingestion.queue import IngestionParsedDocument


class DocumentParser(Protocol):
    async def parse(self, payload: Mapping[str, object]) -> IngestionParsedDocument:
        """Parse one ingestion payload."""


class ShadowIngestionDocumentParser:
    def __init__(self, *, primary: DocumentParser, candidate: DocumentParser) -> None:
        self._primary = primary
        self._candidate = candidate

    async def parse(self, payload: Mapping[str, object]) -> IngestionParsedDocument:
        primary_started = perf_counter()
        primary = await self._primary.parse(payload)
        primary_duration_ms = _milliseconds_since(primary_started)
        candidate_started = perf_counter()
        try:
            candidate = await self._candidate.parse(payload)
        except Exception as exc:
            shadow = {
                "status": "failed",
                "error_code": _safe_error_code(exc),
                "primary_duration_ms": primary_duration_ms,
                "candidate_duration_ms": _milliseconds_since(candidate_started),
                "primary": _summary(primary),
            }
        else:
            document = candidate.normalized_document
            shadow = {
                "status": "succeeded",
                "primary_duration_ms": primary_duration_ms,
                "candidate_duration_ms": _milliseconds_since(candidate_started),
                "block_count": len(document.blocks) if document is not None else 0,
                "table_count": len(candidate.tables),
                "parse_issue_count": len(document.parse_issues) if document is not None else 0,
                "visual_page_count": len(candidate.visual_pages),
                "primary": _summary(primary),
                "candidate": _summary(candidate),
                "reconciliation": {
                    "source_page_delta": len(_source_pages(candidate))
                    - len(_source_pages(primary)),
                    "table_count_delta": len(candidate.tables) - len(primary.tables),
                    "cache_status": _safe_diagnostic(candidate, "parse_cache"),
                    "resource_metrics": _resource_metrics(candidate),
                },
            }
        return primary.model_copy(
            update={"diagnostics": {**primary.diagnostics, "shadow_mineru": shadow}}
        )


def _safe_error_code(exc: Exception) -> str:
    code = getattr(exc, "code", None)
    return code if isinstance(code, str) and code else "shadow_parse_failed"


def _milliseconds_since(started: float) -> float:
    return round((perf_counter() - started) * 1000, 3)


def _summary(parsed: IngestionParsedDocument) -> dict[str, object]:
    document = parsed.normalized_document
    return {
        "source_pages": sorted(_source_pages(parsed)),
        "table_count": len(parsed.tables),
        "block_count": len(document.blocks) if document is not None else 0,
        "parse_issue_count": len(document.parse_issues) if document is not None else 0,
        "cache_status": _safe_diagnostic(parsed, "parse_cache"),
    }


def _source_pages(parsed: IngestionParsedDocument) -> set[int]:
    pages = {
        page
        for table in parsed.tables
        for page in table.page_numbers
    }
    document = parsed.normalized_document
    if document is not None:
        pages.update(block.page_number for block in document.blocks)
    return pages


def _safe_diagnostic(parsed: IngestionParsedDocument, key: str) -> str:
    value = parsed.diagnostics.get(key)
    return value if isinstance(value, str) and value else "not_reported"


def _resource_metrics(parsed: IngestionParsedDocument) -> dict[str, float] | str:
    value = parsed.diagnostics.get("resources")
    if not isinstance(value, Mapping):
        return "not_reported"
    allowed = {"peak_memory_mb", "cpu_seconds", "gpu_peak_memory_mb"}
    metrics = {
        str(key): float(metric)
        for key, metric in value.items()
        if key in allowed and isinstance(metric, int | float) and not isinstance(metric, bool)
    }
    return metrics or "not_reported"
