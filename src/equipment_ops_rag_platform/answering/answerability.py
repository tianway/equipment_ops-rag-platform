from collections.abc import Sequence
from enum import StrEnum

from pydantic import BaseModel

from equipment_ops_rag_platform.retrieval import ExpandedContextHit

REFUSAL_MESSAGE = "手册中未找到相关内容"


class AnswerabilityStatus(StrEnum):
    answerable = "answerable"
    refused = "refused"


class AnswerabilityReason(StrEnum):
    sufficient_recall = "sufficient_recall"
    empty_recall = "empty_recall"
    below_relevance_threshold = "below_relevance_threshold"
    reranker_version_mismatch = "reranker_version_mismatch"


class AnswerabilityDecision(BaseModel):
    status: AnswerabilityStatus
    reason: AnswerabilityReason
    best_score: float | None = None
    refusal_message: str | None = None

    @property
    def answerable(self) -> bool:
        return self.status is AnswerabilityStatus.answerable


class RecallThresholdGate:
    def __init__(
        self,
        *,
        min_relevance_score: float = 0.35,
        threshold_reranker_model_id: str | None = None,
        refusal_message: str = REFUSAL_MESSAGE,
    ) -> None:
        self._min_relevance_score = min_relevance_score
        self._threshold_reranker_model_id = threshold_reranker_model_id
        self._refusal_message = refusal_message

    @property
    def min_relevance_score(self) -> float:
        return self._min_relevance_score

    @property
    def threshold_reranker_model_id(self) -> str | None:
        return self._threshold_reranker_model_id

    def evaluate(
        self,
        contexts: Sequence[ExpandedContextHit],
        *,
        active_reranker_model_id: str | None = None,
    ) -> AnswerabilityDecision:
        if (
            self._threshold_reranker_model_id is not None
            and active_reranker_model_id != self._threshold_reranker_model_id
        ):
            return AnswerabilityDecision(
                status=AnswerabilityStatus.refused,
                reason=AnswerabilityReason.reranker_version_mismatch,
                refusal_message=self._refusal_message,
            )
        if not contexts:
            return AnswerabilityDecision(
                status=AnswerabilityStatus.refused,
                reason=AnswerabilityReason.empty_recall,
                refusal_message=self._refusal_message,
            )

        best_score = max(context.score for context in contexts)
        if best_score < self._min_relevance_score:
            return AnswerabilityDecision(
                status=AnswerabilityStatus.refused,
                reason=AnswerabilityReason.below_relevance_threshold,
                best_score=best_score,
                refusal_message=self._refusal_message,
            )

        return AnswerabilityDecision(
            status=AnswerabilityStatus.answerable,
            reason=AnswerabilityReason.sufficient_recall,
            best_score=best_score,
        )
