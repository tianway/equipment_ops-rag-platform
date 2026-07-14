from uuid import UUID

import pytest
from pydantic import ValidationError

from equipment_ops_rag_platform.domain import (
    ManualRetrievalScope,
    ManualUploadDeclaration,
    ManualVersionStatus,
    TenantId,
)

MANUAL_ID = "00000000-0000-0000-0000-000000000001"
VERSION_ID = "00000000-0000-0000-0000-000000000002"


def test_tenant_id_is_normalized_at_the_boundary() -> None:
    assert str(TenantId("  tenant-1  ")) == "tenant-1"


@pytest.mark.parametrize("tenant_id", ["", "   ", "tenant\nother"])
def test_tenant_id_rejects_empty_or_control_characters(tenant_id: str) -> None:
    with pytest.raises(ValidationError):
        TenantId(tenant_id)


def test_new_manual_declaration_requires_key_and_forbids_manual_id() -> None:
    declaration = ManualUploadDeclaration(mode="new", manual_key="pump-a")

    assert declaration.manual_key == "pump-a"
    with pytest.raises(ValidationError, match="require manual_key"):
        ManualUploadDeclaration(mode="new")
    with pytest.raises(ValidationError, match="must not include manual_id"):
        ManualUploadDeclaration(mode="new", manual_key="pump-a", manual_id=MANUAL_ID)


def test_revision_declaration_requires_manual_id_and_forbids_key() -> None:
    declaration = ManualUploadDeclaration(mode="revision", manual_id=MANUAL_ID)

    assert declaration.manual_id is not None
    assert declaration.manual_id.root == UUID(MANUAL_ID)
    with pytest.raises(ValidationError, match="require manual_id"):
        ManualUploadDeclaration(mode="revision")
    with pytest.raises(ValidationError, match="must not include manual_key"):
        ManualUploadDeclaration(mode="revision", manual_id=MANUAL_ID, manual_key="pump-a")


def test_retrieval_scope_requires_complete_canonical_identity() -> None:
    scope = ManualRetrievalScope(
        tenant_id=" tenant-1 ",
        manual_id=MANUAL_ID,
        manual_version_id=VERSION_ID,
    )

    assert str(scope.tenant_id) == "tenant-1"
    assert str(scope.manual_id) == MANUAL_ID
    assert str(scope.manual_version_id) == VERSION_ID
    with pytest.raises(ValidationError):
        ManualRetrievalScope(tenant_id="tenant-1", manual_id=MANUAL_ID)


def test_manual_version_status_transitions_fail_closed() -> None:
    assert ManualVersionStatus.staging.can_transition_to(ManualVersionStatus.indexed)
    assert ManualVersionStatus.indexed.can_transition_to(ManualVersionStatus.current)
    assert not ManualVersionStatus.current.can_transition_to(ManualVersionStatus.failed)
    assert not ManualVersionStatus.failed.can_transition_to(ManualVersionStatus.staging)
