import pytest

from equipment_ops_rag_platform.ingestion.normalization import MinerUContentListAdapter
from equipment_ops_rag_platform.ingestion.quality import (
    IngestionQualityError,
    evaluate_document_quality,
    require_publishable_quality,
)


def test_quality_gate_accepts_complete_pages_without_issues() -> None:
    document = _adapter().normalize(
        (
            {"type": "text", "text": "第一页", "bbox": [1, 2, 3, 4], "page_idx": 0},
            {"type": "text", "text": "第二页", "bbox": [1, 2, 3, 4], "page_idx": 1},
        ),
        total_pages=2,
    )

    result = evaluate_document_quality(document, parse_issues=[])

    assert result.publishable is True
    assert result.degraded is False
    assert result.accepted_block_count == 2


def test_quality_gate_fails_closed_for_unresolved_critical_table() -> None:
    document = _adapter().normalize(
        (
            {
                "type": "table",
                "table_body": "",
                "bbox": [1, 2, 3, 4],
                "page_idx": 0,
            },
        ),
        total_pages=1,
    )
    issues = [{"code": issue.code} for issue in document.parse_issues]

    result = evaluate_document_quality(document, parse_issues=issues)

    assert result.publishable is False
    assert result.error_code == "critical_table_unresolved"
    with pytest.raises(IngestionQualityError, match="critical_table_unresolved"):
        require_publishable_quality(result)


def test_quality_gate_rejects_unclassified_page_but_allows_blank_page() -> None:
    document = _adapter().normalize(
        ({"type": "mystery", "bbox": [1, 2, 3, 4], "page_idx": 0},),
        total_pages=2,
    )

    result = evaluate_document_quality(
        document,
        parse_issues=[{"code": "unknown_block_type"}],
    )

    assert result.publishable is False
    assert result.error_code == "page_coverage_incomplete"
    assert [page.disposition for page in result.pages] == ["isolated", "blank"]


def test_quality_gate_allows_bounded_prose_degradation_when_page_is_covered() -> None:
    document = _adapter().normalize(
        (
            {"type": "text", "text": "可接受正文", "bbox": [1, 2, 3, 4], "page_idx": 0},
            {"type": "text", "text": "\ufffd" * 20, "bbox": [5, 6, 7, 8], "page_idx": 0},
        ),
        total_pages=1,
    )

    result = evaluate_document_quality(
        document,
        parse_issues=[{"code": "garbage_text"}],
    )

    assert result.publishable is True
    assert result.degraded is True
    assert result.accepted_block_count == 1
    assert result.isolated_block_count == 1


def test_quality_gate_uses_final_table_state_after_failed_visual_repair() -> None:
    document = _adapter().normalize(
        (
            {"type": "text", "text": "可接受正文", "bbox": [1, 2, 3, 4], "page_idx": 0},
            {
                "type": "table",
                "table_body": "<table><tr><td>F52</td><td>重新上电</td></tr></table>",
                "bbox": [5, 6, 7, 8],
                "page_idx": 0,
            },
        ),
        total_pages=1,
    )

    result = evaluate_document_quality(
        document,
        parse_issues=[
            {"code": "visual_repair_invalid", "retriable": False},
            {"code": "table_header_conflict", "retriable": False},
        ],
    )

    assert result.publishable is True
    assert result.degraded is True


def _adapter() -> MinerUContentListAdapter:
    return MinerUContentListAdapter(
        parser_version="3.4.4",
        config_fingerprint="config-v1",
    )
