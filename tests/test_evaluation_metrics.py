import pytest

from equipment_ops_rag_platform.evaluation import (
    DomainEvaluationResult,
    EvaluationBucket,
    GenerationEvaluationResult,
    LeakageBand,
    RetrievalEvaluationResult,
    assert_scope_isolation,
    build_metrics_report,
    leakage_band_for_bm25_rank,
)


def test_build_metrics_report_computes_retrieval_generation_and_domain_metrics() -> None:
    report = build_metrics_report(
        retrieval_results=(
            RetrievalEvaluationResult(
                case_id="case-1",
                bucket=EvaluationBucket.code_key_auto,
                retrieved_unit_ids=("gold-1", "other"),
                gold_unit_ids=("gold-1",),
                bm25_gold_rank=1,
            ),
            RetrievalEvaluationResult(
                case_id="case-2",
                bucket=EvaluationBucket.code_key_auto,
                retrieved_unit_ids=("other", "gold-2"),
                gold_unit_ids=("gold-2",),
                bm25_gold_rank=12,
            ),
            RetrievalEvaluationResult(
                case_id="case-3",
                bucket=EvaluationBucket.manual_gold,
                retrieved_unit_ids=("other",),
                gold_unit_ids=("gold-3",),
                bm25_gold_rank=None,
            ),
        ),
        generation_results=(
            GenerationEvaluationResult(
                case_id="case-1",
                bucket=EvaluationBucket.code_key_auto,
                faithful=True,
                correct=True,
            ),
            GenerationEvaluationResult(
                case_id="case-2",
                bucket=EvaluationBucket.code_key_auto,
                faithful=False,
                correct=True,
            ),
            GenerationEvaluationResult(
                case_id="case-4",
                bucket=EvaluationBucket.negative,
                refused=True,
            ),
        ),
        domain_results=(
            DomainEvaluationResult(
                case_id="case-1",
                bucket=EvaluationBucket.code_key_auto,
                fault_code_correct=True,
                citation_page_correct=True,
            ),
            DomainEvaluationResult(
                case_id="case-2",
                bucket=EvaluationBucket.code_key_auto,
                fault_code_correct=False,
                citation_page_correct=True,
            ),
        ),
    )

    assert report.overall.case_count == 4
    assert report.overall.retrieval_recall == 2 / 3
    assert report.overall.gold_hit_rate == 2 / 3
    assert report.overall.mean_reciprocal_rank == 0.75
    assert report.overall.faithfulness_rate == 0.5
    assert report.overall.correctness_rate == 1.0
    assert report.overall.refusal_rate == 1 / 3
    assert report.overall.fault_code_accuracy == 0.5
    assert report.overall.citation_page_accuracy == 1.0


def test_build_metrics_report_groups_by_bucket() -> None:
    report = build_metrics_report(
        retrieval_results=(
            RetrievalEvaluationResult(
                case_id="code-case",
                bucket=EvaluationBucket.code_key_auto,
                retrieved_unit_ids=("gold",),
                gold_unit_ids=("gold",),
            ),
            RetrievalEvaluationResult(
                case_id="manual-case",
                bucket=EvaluationBucket.manual_gold,
                retrieved_unit_ids=("other",),
                gold_unit_ids=("gold",),
            ),
        )
    )
    assert report.by_bucket[EvaluationBucket.code_key_auto].retrieval_recall == 1.0
    assert report.by_bucket[EvaluationBucket.manual_gold].retrieval_recall == 0.0


def test_retrieval_recall_and_gold_hit_rate_are_distinct_for_multi_gold_cases() -> None:
    report = build_metrics_report(
        retrieval_results=(
            RetrievalEvaluationResult(
                case_id="multi-gold",
                bucket=EvaluationBucket.manual_gold,
                retrieved_unit_ids=("gold-1",),
                gold_unit_ids=("gold-1", "gold-2"),
            ),
        )
    )

    assert report.overall.retrieval_recall == 0.5
    assert report.overall.gold_hit_rate == 1.0


def test_build_metrics_report_groups_by_bm25_leakage_band() -> None:
    report = build_metrics_report(
        retrieval_results=(
            RetrievalEvaluationResult(
                case_id="high",
                bucket=EvaluationBucket.code_key_auto,
                retrieved_unit_ids=("gold",),
                gold_unit_ids=("gold",),
                bm25_gold_rank=2,
            ),
            RetrievalEvaluationResult(
                case_id="low",
                bucket=EvaluationBucket.code_key_auto,
                retrieved_unit_ids=("other",),
                gold_unit_ids=("gold",),
                bm25_gold_rank=None,
            ),
        )
    )

    assert report.by_leakage[LeakageBand.high].retrieval_recall == 1.0
    assert report.by_leakage[LeakageBand.low].retrieval_recall == 0.0


def test_leakage_band_for_bm25_rank() -> None:
    assert leakage_band_for_bm25_rank(1) is LeakageBand.high
    assert leakage_band_for_bm25_rank(5) is LeakageBand.medium
    assert leakage_band_for_bm25_rank(11) is LeakageBand.low
    assert leakage_band_for_bm25_rank(None) is LeakageBand.low


def test_build_metrics_report_computes_multi_turn_metrics() -> None:
    report = build_metrics_report(
        domain_results=(
            DomainEvaluationResult(
                case_id="coref-1",
                bucket=EvaluationBucket.multi_turn_coreference,
                coreference_rewrite_correct=True,
            ),
            DomainEvaluationResult(
                case_id="topic-shift-1",
                bucket=EvaluationBucket.multi_turn_topic_shift_negative,
                topic_shift_preserved=False,
            ),
        )
    )
    assert report.overall.coreference_rewrite_accuracy == 1.0
    assert report.overall.topic_shift_preservation_accuracy == 0.0
    assert (
        report.by_bucket[EvaluationBucket.multi_turn_coreference].coreference_rewrite_accuracy
        == 1.0
    )


def test_scope_isolation_metrics_fail_on_any_leakage() -> None:
    report = build_metrics_report(
        retrieval_results=(
            RetrievalEvaluationResult(
                case_id="scope-1",
                bucket=EvaluationBucket.scope_isolation,
                retrieved_unit_ids=(),
                out_of_scope_candidate_count=1,
                unexpected_retrieval_count=1,
            ),
        ),
        domain_results=(
            DomainEvaluationResult(
                case_id="scope-1",
                bucket=EvaluationBucket.scope_isolation,
                out_of_scope_citation_count=1,
            ),
        ),
    )

    assert report.overall.scope_isolation_passed is False
    with pytest.raises(AssertionError, match="scope isolation failed"):
        assert_scope_isolation(report.overall)
