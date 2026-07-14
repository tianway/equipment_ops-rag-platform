from pathlib import Path

import pytest

from equipment_ops_rag_platform.ingestion.evaluation import (
    ParsedPageEvaluation,
    ParseQualityGateError,
    assert_candidate_parse_quality,
    build_parse_ab_report,
)
from equipment_ops_rag_platform.ingestion.quality_dataset import (
    load_parse_quality_annotations,
)

DATASET = Path(__file__).parent / "fixtures" / "parse_quality" / "manual_page_annotations.json"


def test_ab_runner_compares_all_47_pages_with_same_protocol() -> None:
    annotations = load_parse_quality_annotations(DATASET)
    baseline = {
        item.sample_id: _result(item.sample_id, parser="legacy") for item in annotations
    }
    candidate = {
        item.sample_id: _result(item.sample_id, parser="mineru") for item in annotations
    }

    report = build_parse_ab_report(
        annotations,
        baseline_results=baseline,
        candidate_results=candidate,
    )

    assert report.sample_ids == tuple(item.sample_id for item in annotations)
    assert report.candidate.sample_count == 47
    assert report.candidate.page_disposition_coverage == 1.0
    assert report.candidate.source_page_accuracy == 1.0
    assert_candidate_parse_quality(report)


def test_parse_quality_gate_is_zero_tolerance_for_source_and_invalid_rows() -> None:
    annotations = load_parse_quality_annotations(DATASET)
    baseline = {
        item.sample_id: _result(item.sample_id, parser="legacy") for item in annotations
    }
    candidate = {
        item.sample_id: _result(item.sample_id, parser="mineru") for item in annotations
    }
    first = annotations[0].sample_id
    candidate[first] = candidate[first].model_copy(
        update={"source_page_matched": False, "invalid_fault_rows_indexed": 1}
    )
    report = build_parse_ab_report(
        annotations,
        baseline_results=baseline,
        candidate_results=candidate,
    )

    with pytest.raises(ParseQualityGateError, match="source page accuracy"):
        assert_candidate_parse_quality(report)


def test_ab_runner_rejects_different_sample_sets() -> None:
    annotations = load_parse_quality_annotations(DATASET)
    results = {item.sample_id: _result(item.sample_id, parser="legacy") for item in annotations}

    with pytest.raises(ValueError, match="same annotated samples"):
        build_parse_ab_report(
            annotations,
            baseline_results=results,
            candidate_results=dict(list(results.items())[1:]),
        )


def _result(sample_id: str, *, parser: str) -> ParsedPageEvaluation:
    return ParsedPageEvaluation(
        sample_id=sample_id,
        parser_name=parser,
        page_disposition_matched=True,
        source_page_matched=True,
        required_bbox_present=True,
        fault_true_positive_fields=10,
        valid_generic_tables_expected=1,
        valid_generic_tables_indexed=1,
        duration_seconds=0.1,
        peak_memory_mb=100,
        cache_hit=parser == "mineru",
    )
