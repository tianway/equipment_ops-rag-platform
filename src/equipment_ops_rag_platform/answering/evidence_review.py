from enum import StrEnum
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from equipment_ops_rag_platform.domain import ManualRetrievalScope


class EvidenceReviewStatus(StrEnum):
    current_valid = "current_valid"
    historical_pending = "historical_pending"
    entity_missing = "entity_missing"
    scope_mismatch = "scope_mismatch"


class EvidenceReviewResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    scope: ManualRetrievalScope
    unit_pk: str
    status: EvidenceReviewStatus


class EvidenceReviewRepository(Protocol):
    async def record(self, result: EvidenceReviewResult) -> None:
        """Persist one evidence review outcome."""


def classify_evidence_review(
    *,
    requested_scope: ManualRetrievalScope,
    current_scope: ManualRetrievalScope | None,
    unit_found: bool,
    identity_matches: bool,
    unit_pk: str,
) -> EvidenceReviewResult:
    if current_scope is None or current_scope != requested_scope:
        status = EvidenceReviewStatus.historical_pending
    elif not unit_found:
        status = EvidenceReviewStatus.entity_missing
    elif not identity_matches:
        status = EvidenceReviewStatus.scope_mismatch
    else:
        status = EvidenceReviewStatus.current_valid
    return EvidenceReviewResult(scope=requested_scope, unit_pk=unit_pk, status=status)
