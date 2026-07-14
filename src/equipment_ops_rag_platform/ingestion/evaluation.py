from collections.abc import Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field

from equipment_ops_rag_platform.ingestion.quality_dataset import ParseQualityAnnotation


class ParsedPageEvaluation(BaseModel):
    model_config = ConfigDict(frozen=True)

    sample_id: str
    parser_name: str
    page_disposition_matched: bool
    source_page_matched: bool
    required_bbox_present: bool
    text_anchors_matched: bool = True
    expected_block_types_matched: bool = True
    fault_true_positive_fields: int = Field(default=0, ge=0)
    fault_false_positive_fields: int = Field(default=0, ge=0)
    fault_false_negative_fields: int = Field(default=0, ge=0)
    invalid_fault_rows_indexed: int = Field(default=0, ge=0)
    cross_page_errors: int = Field(default=0, ge=0)
    valid_generic_tables_expected: int = Field(default=0, ge=0)
    valid_generic_tables_indexed: int = Field(default=0, ge=0)
    duration_seconds: float = Field(default=0.0, ge=0)
    peak_memory_mb: float = Field(default=0.0, ge=0)
    qwen_vl_calls: int = Field(default=0, ge=0)
    cache_hit: bool = False


class ParseEvaluationSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    parser_name: str
    sample_count: int
    page_disposition_coverage: float
    source_page_accuracy: float
    text_anchor_coverage: float
    expected_block_type_coverage: float
    fault_field_precision: float
    fault_field_recall: float
    invalid_fault_rows_indexed: int
    cross_page_errors: int
    valid_generic_tables_dropped: int
    total_duration_seconds: float
    peak_memory_mb: float
    qwen_vl_calls: int
    cache_hits: int


class ParseABReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    baseline: ParseEvaluationSummary
    candidate: ParseEvaluationSummary
    sample_ids: tuple[str, ...]


class ParseQualityGateError(RuntimeError):
    pass


def build_parse_ab_report(
    annotations: Sequence[ParseQualityAnnotation],
    *,
    baseline_results: Mapping[str, ParsedPageEvaluation],
    candidate_results: Mapping[str, ParsedPageEvaluation],
) -> ParseABReport:
    sample_ids = tuple(annotation.sample_id for annotation in annotations)
    expected = set(sample_ids)
    if set(baseline_results) != expected or set(candidate_results) != expected:
        raise ValueError("A/B parsers must evaluate the same annotated samples")
    return ParseABReport(
        baseline=_summarize(tuple(baseline_results[sample_id] for sample_id in sample_ids)),
        candidate=_summarize(tuple(candidate_results[sample_id] for sample_id in sample_ids)),
        sample_ids=sample_ids,
    )


def assert_candidate_parse_quality(report: ParseABReport) -> None:
    candidate = report.candidate
    failures: list[str] = []
    if candidate.page_disposition_coverage < 1.0:
        failures.append("page disposition coverage must be 100%")
    if candidate.source_page_accuracy < 1.0:
        failures.append("source page accuracy must be 100%")
    if candidate.text_anchor_coverage < 1.0:
        failures.append("required text anchor coverage must be 100%")
    if candidate.expected_block_type_coverage < 1.0:
        failures.append("expected block type coverage must be 100%")
    if candidate.invalid_fault_rows_indexed:
        failures.append("invalid fault rows indexed must be zero")
    if candidate.fault_field_precision < 0.98:
        failures.append("fault field precision must be at least 98%")
    if candidate.fault_field_recall < 0.95:
        failures.append("fault field recall must be at least 95%")
    if candidate.cross_page_errors:
        failures.append("cross-page errors must be zero")
    if candidate.valid_generic_tables_dropped:
        failures.append("valid generic tables dropped must be zero")
    if failures:
        raise ParseQualityGateError("; ".join(failures))


def _summarize(results: tuple[ParsedPageEvaluation, ...]) -> ParseEvaluationSummary:
    if not results:
        raise ValueError("parse evaluation requires at least one sample")
    true_positive = sum(result.fault_true_positive_fields for result in results)
    false_positive = sum(result.fault_false_positive_fields for result in results)
    false_negative = sum(result.fault_false_negative_fields for result in results)
    precision_denominator = true_positive + false_positive
    recall_denominator = true_positive + false_negative
    return ParseEvaluationSummary(
        parser_name=results[0].parser_name,
        sample_count=len(results),
        page_disposition_coverage=(
            sum(result.page_disposition_matched for result in results) / len(results)
        ),
        source_page_accuracy=(
            sum(
                result.source_page_matched and result.required_bbox_present
                for result in results
            )
            / len(results)
        ),
        text_anchor_coverage=(
            sum(result.text_anchors_matched for result in results) / len(results)
        ),
        expected_block_type_coverage=(
            sum(result.expected_block_types_matched for result in results) / len(results)
        ),
        fault_field_precision=(
            true_positive / precision_denominator if precision_denominator else 1.0
        ),
        fault_field_recall=(
            true_positive / recall_denominator if recall_denominator else 1.0
        ),
        invalid_fault_rows_indexed=sum(
            result.invalid_fault_rows_indexed for result in results
        ),
        cross_page_errors=sum(result.cross_page_errors for result in results),
        valid_generic_tables_dropped=sum(
            max(
                0,
                result.valid_generic_tables_expected - result.valid_generic_tables_indexed,
            )
            for result in results
        ),
        total_duration_seconds=sum(result.duration_seconds for result in results),
        peak_memory_mb=max(result.peak_memory_mb for result in results),
        qwen_vl_calls=sum(result.qwen_vl_calls for result in results),
        cache_hits=sum(result.cache_hit for result in results),
    )
