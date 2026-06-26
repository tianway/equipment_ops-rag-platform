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
        refusal_message: str = REFUSAL_MESSAGE,
    ) -> None:
        self._min_relevance_score = min_relevance_score
        self._refusal_message = refusal_message

    def evaluate(self, contexts: Sequence[ExpandedContextHit]) -> AnswerabilityDecision:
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
