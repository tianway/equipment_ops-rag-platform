from datetime import UTC, datetime
from uuid import UUID

import pytest

from equipment_ops_rag_platform.domain import (
    ManualId,
    ManualUploadDeclaration,
    ManualVersionStatus,
)
from equipment_ops_rag_platform.storage.postgres import (
    ManualNotFoundError,
    ManualVersionTransitionError,
    PostgresManualRepository,
)

MANUAL_ID = UUID("00000000-0000-0000-0000-000000000001")
VERSION_ID = UUID("00000000-0000-0000-0000-000000000002")
DOCUMENT_ID = UUID("00000000-0000-0000-0000-000000000003")
JOB_ID = UUID("00000000-0000-0000-0000-000000000004")
NOW = datetime(2026, 7, 13, tzinfo=UTC)
CONTENT_HASH = "a" * 64


class FakeConnection:
    def __init__(self, *, rows: list[object | None] | None = None) -> None:
        self.rows = list(rows or [])
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    async def fetchrow(self, query: str, *args: object) -> object | None:
        self.calls.append((query, args))
        return self.rows.pop(0) if self.rows else None

    async def fetch(self, query: str, *args: object) -> list[object]:
        self.calls.append((query, args))
        row = self.rows.pop(0) if self.rows else []
        assert isinstance(row, list)
        return row


@pytest.mark.anyio
async def test_register_new_manual_is_tenant_scoped_and_returns_authoritative_ids() -> None:
    connection = FakeConnection(rows=[_registration_row()])
    repository = PostgresManualRepository(connection)  # type: ignore[arg-type]

    registration = await repository.register_upload(
        tenant_id=" tenant-1 ",
        declaration=ManualUploadDeclaration(mode="new", manual_key="pump-a"),
        content_hash=CONTENT_HASH,
        content_size=123,
        storage_key="documents/blob.pdf",
        source_filename="pump.pdf",
        actor_id="user-1",
        document_id=DOCUMENT_ID,
    )

    assert str(registration.tenant_id) == "tenant-1"
    assert str(registration.manual_id) == str(MANUAL_ID)
    assert str(registration.manual_version_id) == str(VERSION_ID)
    assert registration.ingestion_job_id == JOB_ID
    query, args = connection.calls[0]
    assert "INSERT INTO manuals" in query
    assert "INSERT INTO manual_versions" in query
    assert "INSERT INTO documents" in query
    assert "INSERT INTO ingestion_jobs" in query
    assert args[0] == "tenant-1"
    assert args[4] == DOCUMENT_ID


@pytest.mark.anyio
async def test_register_revision_returns_existing_version_idempotently() -> None:
    connection = FakeConnection(rows=[_registration_row(idempotent=True)])
    repository = PostgresManualRepository(connection)  # type: ignore[arg-type]

    registration = await repository.register_upload(
        tenant_id="tenant-1",
        declaration=ManualUploadDeclaration(mode="revision", manual_id=MANUAL_ID),
        content_hash=CONTENT_HASH,
        content_size=123,
        storage_key="documents/blob.pdf",
        source_filename="pump-v2.pdf",
        actor_id="user-1",
        document_id=UUID("00000000-0000-0000-0000-000000000099"),
    )

    assert registration.idempotent is True
    assert registration.document_id == DOCUMENT_ID
    query, args = connection.calls[0]
    assert "WHERE tenant_id = $1 AND id = $2" in query
    assert args[:3] == ("tenant-1", str(MANUAL_ID), CONTENT_HASH)


@pytest.mark.anyio
async def test_revision_of_unknown_or_cross_tenant_manual_is_not_found() -> None:
    repository = PostgresManualRepository(FakeConnection(rows=[None]))  # type: ignore[arg-type]

    with pytest.raises(ManualNotFoundError, match="not found"):
        await repository.register_upload(
            tenant_id="tenant-1",
            declaration=ManualUploadDeclaration(mode="revision", manual_id=MANUAL_ID),
            content_hash=CONTENT_HASH,
            content_size=123,
            storage_key="documents/blob.pdf",
            source_filename="pump-v2.pdf",
            actor_id="user-1",
        )


@pytest.mark.anyio
async def test_get_manual_never_drops_tenant_condition() -> None:
    connection = FakeConnection(rows=[None])
    repository = PostgresManualRepository(connection)  # type: ignore[arg-type]

    assert await repository.get_manual(tenant_id="tenant-1", manual_id=MANUAL_ID) is None

    query, args = connection.calls[0]
    assert "tenant_id = $1 AND id = $2" in query
    assert args == ("tenant-1", str(MANUAL_ID))


@pytest.mark.anyio
async def test_get_manual_accepts_already_validated_manual_id() -> None:
    connection = FakeConnection(rows=[None])
    repository = PostgresManualRepository(connection)  # type: ignore[arg-type]

    await repository.get_manual(
        tenant_id="tenant-1",
        manual_id=ManualId(MANUAL_ID),
    )

    assert connection.calls[0][1] == ("tenant-1", str(MANUAL_ID))


@pytest.mark.anyio
async def test_resolve_current_scope_requires_active_manual_and_current_version() -> None:
    connection = FakeConnection(rows=[{"manual_id": MANUAL_ID, "manual_version_id": VERSION_ID}])
    repository = PostgresManualRepository(connection)  # type: ignore[arg-type]

    scope = await repository.resolve_current_scope(tenant_id="tenant-1", manual_id=MANUAL_ID)

    assert scope is not None
    assert str(scope.manual_version_id) == str(VERSION_ID)
    query, _ = connection.calls[0]
    assert "manual.tenant_id = $1" in query
    assert "version.status = 'current'" in query


@pytest.mark.anyio
async def test_version_transition_rejects_illegal_edge_before_query() -> None:
    connection = FakeConnection()
    repository = PostgresManualRepository(connection)  # type: ignore[arg-type]

    with pytest.raises(ManualVersionTransitionError, match="cannot transition"):
        await repository.transition_version(
            tenant_id="tenant-1",
            manual_id=MANUAL_ID,
            manual_version_id=VERSION_ID,
            current_status=ManualVersionStatus.current,
            target_status=ManualVersionStatus.failed,
            actor_id="user-1",
        )

    assert connection.calls == []


@pytest.mark.anyio
async def test_version_transition_updates_only_expected_tenant_and_status() -> None:
    row = {
        "tenant_id": "tenant-1",
        "id": VERSION_ID,
        "manual_id": MANUAL_ID,
        "document_id": DOCUMENT_ID,
        "version_label": "v1",
        "content_hash": CONTENT_HASH,
        "status": ManualVersionStatus.indexed,
        "source_filename": "pump.pdf",
        "failure_reason": None,
        "created_at": NOW,
        "updated_at": NOW,
    }
    connection = FakeConnection(rows=[row])
    repository = PostgresManualRepository(connection)  # type: ignore[arg-type]

    version = await repository.transition_version(
        tenant_id="tenant-1",
        manual_id=MANUAL_ID,
        manual_version_id=VERSION_ID,
        current_status=ManualVersionStatus.staging,
        target_status=ManualVersionStatus.indexed,
        actor_id="user-1",
    )

    assert version.status is ManualVersionStatus.indexed
    query, args = connection.calls[0]
    assert "tenant_id = $1 AND manual_id = $2 AND id = $3 AND status = $4" in query
    assert args[:4] == (
        "tenant-1",
        str(MANUAL_ID),
        str(VERSION_ID),
        ManualVersionStatus.staging,
    )


def _registration_row(*, idempotent: bool = False) -> dict[str, object]:
    return {
        "manual_id": MANUAL_ID,
        "manual_version_id": VERSION_ID,
        "document_id": DOCUMENT_ID,
        "ingestion_job_id": JOB_ID,
        "status": ManualVersionStatus.staging,
        "storage_key": "documents/blob.pdf",
        "content_size": 123,
        "job_status": "queued",
        "idempotent": idempotent,
        "created_at": NOW,
        "updated_at": NOW,
    }
