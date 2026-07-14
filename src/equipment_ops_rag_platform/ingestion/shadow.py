from collections.abc import Mapping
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
        primary = await self._primary.parse(payload)
        try:
            candidate = await self._candidate.parse(payload)
        except Exception as exc:
            shadow = {
                "status": "failed",
                "error_code": _safe_error_code(exc),
            }
        else:
            document = candidate.normalized_document
            shadow = {
                "status": "succeeded",
                "block_count": len(document.blocks) if document is not None else 0,
                "table_count": len(candidate.tables),
                "parse_issue_count": len(document.parse_issues) if document is not None else 0,
                "visual_page_count": len(candidate.visual_pages),
            }
        return primary.model_copy(update={"diagnostics": {"shadow_mineru": shadow}})


def _safe_error_code(exc: Exception) -> str:
    code = getattr(exc, "code", None)
    return code if isinstance(code, str) and code else "shadow_parse_failed"
