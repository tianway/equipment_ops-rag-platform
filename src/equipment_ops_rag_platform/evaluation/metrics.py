from collections import defaultdict
from collections.abc import Iterable, Sequence
from enum import StrEnum

from pydantic import BaseModel, Field

from equipment_ops_rag_platform.evaluation.dataset import EvaluationBucket


class LeakageBand(StrEnum):
    high = "high"
    medium = "medium"
    low = "low"


class RetrievalEvaluationResult(BaseModel):
    case_id: str
    bucket: EvaluationBucket
    retrieved_unit_ids: tuple[str, ...]
    gold_unit_ids: tuple[str, ...] = ()
    bm25_gold_rank: int | None = None
    out_of_scope_candidate_count: int = Field(default=0, ge=0)
    unexpected_retrieval_count: int = Field(default=0, ge=0)


class GenerationEvaluationResult(BaseModel):
    case_id: str
    bucket: EvaluationBucket
    faithful: bool | None = None
    correct: bool | None = None
    refused: bool = False


class DomainEvaluationResult(BaseModel):
    case_id: str
    bucket: EvaluationBucket
    fault_code_correct: bool | None = None
    citation_page_correct: bool | None = None
    coreference_rewrite_correct: bool | None = None
    topic_shift_preserved: bool | None = None
    out_of_scope_citation_count: int = Field(default=0, ge=0)


class EvaluationMetricSet(BaseModel):
    case_count: int = 0
    retrieval_recall: float | None = None
    gold_hit_rate: float | None = None
    mean_reciprocal_rank: float | None = None
    faithfulness_rate: float | None = None
    correctness_rate: float | None = None
    refusal_rate: float | None = None
    fault_code_accuracy: float | None = None
    citation_page_accuracy: float | None = None
    coreference_rewrite_accuracy: float | None = None
    topic_shift_preservation_accuracy: float | None = None
    out_of_scope_candidate_count: int = 0
    out_of_scope_citation_count: int = 0
    unexpected_retrieval_count: int = 0

    @property
    def scope_isolation_passed(self) -> bool:
        return not (
            self.out_of_scope_candidate_count
            or self.out_of_scope_citation_count
            or self.unexpected_retrieval_count
        )


class EvaluationMetricsReport(BaseModel):
    overall: EvaluationMetricSet
    by_bucket: dict[EvaluationBucket, EvaluationMetricSet] = Field(default_factory=dict)
    by_leakage: dict[LeakageBand, EvaluationMetricSet] = Field(default_factory=dict)


def build_metrics_report(
    *,
    retrieval_results: Sequence[RetrievalEvaluationResult] = (),
    generation_results: Sequence[GenerationEvaluationResult] = (),
    domain_results: Sequence[DomainEvaluationResult] = (),
) -> EvaluationMetricsReport:
    return EvaluationMetricsReport(
        overall=_compute_metric_set(retrieval_results, generation_results, domain_results),
        by_bucket=_group_by_bucket(retrieval_results, generation_results, domain_results),
        by_leakage=_group_by_leakage(retrieval_results),
    )


def leakage_band_for_bm25_rank(rank: int | None) -> LeakageBand:
    if rank is None or rank > 10:
        return LeakageBand.low
    if rank <= 3:
        return LeakageBand.high
    return LeakageBand.medium


def _group_by_bucket(
    retrieval_results: Sequence[RetrievalEvaluationResult],
    generation_results: Sequence[GenerationEvaluationResult],
    domain_results: Sequence[DomainEvaluationResult],
) -> dict[EvaluationBucket, EvaluationMetricSet]:
    buckets = {
        *(result.bucket for result in retrieval_results),
        *(result.bucket for result in generation_results),
        *(result.bucket for result in domain_results),
    }
    return {
        bucket: _compute_metric_set(
            [result for result in retrieval_results if result.bucket is bucket],
            [result for result in generation_results if result.bucket is bucket],
            [result for result in domain_results if result.bucket is bucket],
        )
        for bucket in buckets
    }


def _group_by_leakage(
    retrieval_results: Sequence[RetrievalEvaluationResult],
) -> dict[LeakageBand, EvaluationMetricSet]:
    grouped: dict[LeakageBand, list[RetrievalEvaluationResult]] = defaultdict(list)
    for result in retrieval_results:
        grouped[leakage_band_for_bm25_rank(result.bm25_gold_rank)].append(result)
    return {
        band: _compute_metric_set(results, (), ())
        for band, results in grouped.items()
    }


def _compute_metric_set(
    retrieval_results: Sequence[RetrievalEvaluationResult],
    generation_results: Sequence[GenerationEvaluationResult],
    domain_results: Sequence[DomainEvaluationResult],
) -> EvaluationMetricSet:
    return EvaluationMetricSet(
        case_count=_case_count(retrieval_results, generation_results, domain_results),
        retrieval_recall=_retrieval_recall(retrieval_results),
        gold_hit_rate=_gold_hit_rate(retrieval_results),
        mean_reciprocal_rank=_mean_reciprocal_rank(retrieval_results),
        faithfulness_rate=_boolean_rate(result.faithful for result in generation_results),
        correctness_rate=_boolean_rate(result.correct for result in generation_results),
        refusal_rate=_boolean_rate(result.refused for result in generation_results),
        fault_code_accuracy=_boolean_rate(result.fault_code_correct for result in domain_results),
        citation_page_accuracy=_boolean_rate(
            result.citation_page_correct for result in domain_results
        ),
        coreference_rewrite_accuracy=_boolean_rate(
            result.coreference_rewrite_correct for result in domain_results
        ),
        topic_shift_preservation_accuracy=_boolean_rate(
            result.topic_shift_preserved for result in domain_results
        ),
        out_of_scope_candidate_count=sum(
            result.out_of_scope_candidate_count for result in retrieval_results
        ),
        out_of_scope_citation_count=sum(
            result.out_of_scope_citation_count for result in domain_results
        ),
        unexpected_retrieval_count=sum(
            result.unexpected_retrieval_count for result in retrieval_results
        ),
    )


def assert_scope_isolation(metrics: EvaluationMetricSet) -> None:
    if not metrics.scope_isolation_passed:
        raise AssertionError(
            "scope isolation failed: "
            f"candidates={metrics.out_of_scope_candidate_count}, "
            f"citations={metrics.out_of_scope_citation_count}, "
            f"unexpected_retrieval={metrics.unexpected_retrieval_count}"
        )


def _case_count(*result_groups: Sequence[BaseModel]) -> int:
    case_ids = {
        str(result.case_id)
        for result_group in result_groups
        for result in result_group
    }
    return len(case_ids)


def _retrieval_recall(results: Sequence[RetrievalEvaluationResult]) -> float | None:
    answerable_results = [result for result in results if result.gold_unit_ids]
    if not answerable_results:
        return None
    per_case_recall = [
        len(set(result.retrieved_unit_ids) & set(result.gold_unit_ids))
        / len(set(result.gold_unit_ids))
        for result in answerable_results
    ]
    return sum(per_case_recall) / len(per_case_recall)


def _gold_hit_rate(results: Sequence[RetrievalEvaluationResult]) -> float | None:
    answerable_results = [result for result in results if result.gold_unit_ids]
    if not answerable_results:
        return None
    hits = sum(_first_gold_rank(result) is not None for result in answerable_results)
    return hits / len(answerable_results)


def _mean_reciprocal_rank(results: Sequence[RetrievalEvaluationResult]) -> float | None:
    reciprocal_ranks = [
        1.0 / rank
        for result in results
        if result.gold_unit_ids
        for rank in [_first_gold_rank(result)]
        if rank is not None
    ]
    if not reciprocal_ranks:
        return None
    return sum(reciprocal_ranks) / len(reciprocal_ranks)


def _first_gold_rank(result: RetrievalEvaluationResult) -> int | None:
    gold_ids = set(result.gold_unit_ids)
    for index, unit_id in enumerate(result.retrieved_unit_ids, start=1):
        if unit_id in gold_ids:
            return index
    return None


def _boolean_rate(values: Iterable[bool | None]) -> float | None:
    concrete_values = [value for value in values if value is not None]
    if not concrete_values:
        return None
    return sum(1 for value in concrete_values if value) / len(concrete_values)
