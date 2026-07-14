from collections.abc import Mapping, Sequence

from pydantic import BaseModel, ConfigDict

from equipment_ops_rag_platform.ingestion.normalization import (
    NormalizedBlockType,
    NormalizedDocument,
    PageDisposition,
    ParseQualityStatus,
)


class PageQualityResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    page_number: int
    disposition: PageDisposition
    reason_code: str | None = None


class DocumentQualityResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    publishable: bool
    degraded: bool = False
    error_code: str | None = None
    pages: tuple[PageQualityResult, ...] = ()
    accepted_block_count: int = 0
    isolated_block_count: int = 0


class IngestionQualityError(RuntimeError):
    def __init__(self, code: str, *, result: dict[str, object] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.result = result or {}


CRITICAL_TABLE_ISSUES = frozenset(
    {
        "empty_table_body",
        "invalid_table_html",
        "table_has_no_headers",
        "table_has_no_body_rows",
        "table_column_count_conflict",
        "table_section_conflict",
        "table_header_conflict",
        "table_pages_not_adjacent",
        "suspected_fault_table_without_valid_rows",
        "invalid_code",
        "missing_content",
        "visual_repair_invalid",
        "visual_repair_limit_exceeded",
        "vision_unavailable",
    }
)


def evaluate_document_quality(
    document: NormalizedDocument | None,
    *,
    parse_issues: Sequence[Mapping[str, object]],
) -> DocumentQualityResult:
    if document is None:
        return DocumentQualityResult(publishable=True)

    pages = tuple(
        PageQualityResult(
            page_number=page.page_number,
            disposition=page.disposition,
            reason_code=page.reason_code,
        )
        for page in document.pages
    )
    accepted = tuple(
        block
        for block in document.blocks
        if block.quality_status is ParseQualityStatus.accepted
        and block.block_type
        in {NormalizedBlockType.prose, NormalizedBlockType.title, NormalizedBlockType.table}
    )
    isolated_count = sum(
        block.quality_status is not ParseQualityStatus.accepted for block in document.blocks
    )
    source_invalid = any(block.bbox is None or not block.block_id for block in accepted)
    critical_issue = next(
        (
            str(issue.get("code"))
            for issue in parse_issues
            if issue.get("code") in CRITICAL_TABLE_ISSUES
            and issue.get("retriable") is not False
        ),
        None,
    )
    if source_invalid:
        return _result(
            pages,
            accepted=len(accepted),
            isolated=isolated_count,
            error_code="source_metadata_incomplete",
        )
    if critical_issue is not None:
        return _result(
            pages,
            accepted=len(accepted),
            isolated=isolated_count,
            error_code="critical_table_unresolved",
        )
    if any(
        page.disposition in {PageDisposition.isolated, PageDisposition.failed}
        for page in pages
    ):
        return _result(
            pages,
            accepted=len(accepted),
            isolated=isolated_count,
            error_code="page_coverage_incomplete",
        )
    if not accepted:
        return _result(
            pages,
            accepted=0,
            isolated=isolated_count,
            error_code="document_has_no_indexable_content",
        )
    degraded = bool(parse_issues or isolated_count)
    return DocumentQualityResult(
        publishable=True,
        degraded=degraded,
        pages=pages,
        accepted_block_count=len(accepted),
        isolated_block_count=isolated_count,
    )


def require_publishable_quality(result: DocumentQualityResult) -> None:
    if not result.publishable:
        raise IngestionQualityError(
            result.error_code or "ingestion_quality_failed",
            result={"quality": result.model_dump(mode="json")},
        )


def _result(
    pages: tuple[PageQualityResult, ...],
    *,
    accepted: int,
    isolated: int,
    error_code: str,
) -> DocumentQualityResult:
    return DocumentQualityResult(
        publishable=False,
        error_code=error_code,
        pages=pages,
        accepted_block_count=accepted,
        isolated_block_count=isolated,
    )
