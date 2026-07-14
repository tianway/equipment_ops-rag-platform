import json
from pathlib import Path

ARTIFACT = (
    Path(__file__).parent
    / "fixtures"
    / "parse_quality"
    / "mineru_3_4_4_real_ab_artifact.json"
)


def test_reviewed_real_mineru_artifact_keeps_zero_tolerance_gate() -> None:
    artifact = json.loads(ARTIFACT.read_text(encoding="utf-8"))
    candidate = artifact["report"]["candidate"]
    runtime = artifact["runtime"]

    assert artifact["real_run"] is True
    assert artifact["gate_passed"] is True
    assert artifact["gate_error"] is None
    assert candidate["sample_count"] == 47
    assert candidate["page_disposition_coverage"] == 1.0
    assert candidate["source_page_accuracy"] == 1.0
    assert candidate["text_anchor_coverage"] == 1.0
    assert candidate["expected_block_type_coverage"] == 1.0
    assert candidate["invalid_fault_rows_indexed"] == 0
    assert candidate["fault_field_precision"] >= 0.98
    assert candidate["fault_field_recall"] >= 0.95
    assert candidate["cross_page_errors"] == 0
    assert candidate["valid_generic_tables_dropped"] == 0
    assert runtime["mineru_version"] == "3.4.4"
    assert runtime["protocol_version"] == 2
    assert runtime["qwen_vl_calls"] == 0
    assert runtime["resource_budget_passed"] is True
    assert len(artifact["candidate_page_signatures"]) == 47
