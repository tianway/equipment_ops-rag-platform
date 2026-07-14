from equipment_ops_rag_platform.answering import (
    EvidenceReviewStatus,
    classify_evidence_review,
)
from equipment_ops_rag_platform.domain import ManualRetrievalScope

MANUAL_ID = "00000000-0000-0000-0000-000000000101"
CURRENT_VERSION = "00000000-0000-0000-0000-000000000201"
OLD_VERSION = "00000000-0000-0000-0000-000000000202"


def test_evidence_review_distinguishes_current_historical_missing_and_mismatch() -> None:
    current = _scope(CURRENT_VERSION)
    old = _scope(OLD_VERSION)

    assert _review(current, current, True, True) is EvidenceReviewStatus.current_valid
    assert _review(old, current, True, True) is EvidenceReviewStatus.historical_pending
    assert _review(current, current, False, False) is EvidenceReviewStatus.entity_missing
    assert _review(current, current, True, False) is EvidenceReviewStatus.scope_mismatch


def _review(
    requested: ManualRetrievalScope,
    current: ManualRetrievalScope | None,
    found: bool,
    matches: bool,
) -> EvidenceReviewStatus:
    return classify_evidence_review(
        requested_scope=requested,
        current_scope=current,
        unit_found=found,
        identity_matches=matches,
        unit_pk="unit-pk",
    ).status


def _scope(version_id: str) -> ManualRetrievalScope:
    return ManualRetrievalScope(
        tenant_id="tenant-1",
        manual_id=MANUAL_ID,
        manual_version_id=version_id,
    )
