import json

import pytest

from equipment_ops_rag_platform.ingestion import UnitLineageEvent
from equipment_ops_rag_platform.storage.postgres import (
    ManualVersionLifecycleError,
    PostgresManualVersionLifecycle,
)


class FakeConnection:
    def __init__(self, *, rows: list[object | None] | None = None) -> None:
        self.rows = list(rows or [])
        self.calls: list[tuple[str, str, tuple[object, ...]]] = []

    async def fetchrow(self, query: str, *args: object) -> object | None:
        self.calls.append(("fetchrow", query, args))
        return self.rows.pop(0) if self.rows else None

    async def execute(self, query: str, *args: object) -> object:
        self.calls.append(("execute", query, args))
        return "UPDATE 1"


class AcquireContext:
    def __init__(self, connection: FakeConnection) -> None:
        self.connection = connection

    async def __aenter__(self) -> FakeConnection:
        return self.connection

    async def __aexit__(self, *args: object) -> None:
        return None


class FakePool:
    def __init__(self, connection: FakeConnection) -> None:
        self.connection = connection

    def acquire(self) -> AcquireContext:
        return AcquireContext(self.connection)


@pytest.mark.anyio
async def test_lifecycle_verifies_full_queued_staging_identity() -> None:
    connection = FakeConnection(rows=[{"id": "version-1"}])
    lifecycle = PostgresManualVersionLifecycle(FakePool(connection))  # type: ignore[arg-type]

    await lifecycle.ensure_staging(
        tenant_id="tenant-1",
        manual_id="00000000-0000-0000-0000-000000000001",
        manual_version_id="00000000-0000-0000-0000-000000000002",
        document_id="00000000-0000-0000-0000-000000000003",
        ingestion_job_id="00000000-0000-0000-0000-000000000004",
        content_hash="a" * 64,
    )

    _, query, args = connection.calls[0]
    assert "status IN ('staging', 'indexed', 'current')" in query
    assert "ingestion_job_id = $5" in query
    assert args[0] == "tenant-1"
    assert args[-1] == "a" * 64


@pytest.mark.anyio
async def test_lifecycle_rejects_missing_or_mismatched_staging_version() -> None:
    lifecycle = PostgresManualVersionLifecycle(FakePool(FakeConnection(rows=[None])))  # type: ignore[arg-type]

    with pytest.raises(ManualVersionLifecycleError, match="no longer matches"):
        await lifecycle.ensure_staging(
            tenant_id="tenant-1",
            manual_id="manual-1",
            manual_version_id="version-1",
            document_id="document-1",
            ingestion_job_id="job-1",
            content_hash="a" * 64,
        )


@pytest.mark.anyio
async def test_lifecycle_persists_all_lineage_identity_fields() -> None:
    connection = FakeConnection()
    lifecycle = PostgresManualVersionLifecycle(FakePool(connection))  # type: ignore[arg-type]
    event = UnitLineageEvent(
        action="reuse_vector",
        logical_unit_id="fault:E05",
        previous_version_id="00000000-0000-0000-0000-000000000001",
        previous_unit_pk="a" * 64,
        new_unit_pk="b" * 64,
        content_fingerprint="c" * 64,
    )

    await lifecycle.record_lineage(
        tenant_id="tenant-1",
        manual_id="00000000-0000-0000-0000-000000000010",
        manual_version_id="00000000-0000-0000-0000-000000000011",
        events=(event,),
    )

    _, query, args = connection.calls[0]
    assert "INSERT INTO manual_unit_lineage" in query
    payload = json.loads(args[3])
    assert payload[0]["action"] == "reuse_vector"
    assert payload[0]["previous_unit_pk"] == "a" * 64
    assert payload[0]["new_unit_pk"] == "b" * 64


@pytest.mark.anyio
async def test_publish_switches_current_pointer_in_one_statement() -> None:
    connection = FakeConnection(rows=[{"current_version_id": "version-2"}])
    lifecycle = PostgresManualVersionLifecycle(FakePool(connection))  # type: ignore[arg-type]

    await lifecycle.publish(
        tenant_id="tenant-1",
        manual_id="manual-1",
        manual_version_id="version-2",
    )

    _, query, _ = connection.calls[0]
    assert "WITH target AS" in query
    assert "status = 'archived'" in query
    assert "status = 'current'" in query
    assert "SET current_version_id = $3" in query
    assert "SELECT id FROM target WHERE status = 'current'" in query


@pytest.mark.anyio
async def test_mark_indexed_accepts_an_already_indexed_or_current_retry() -> None:
    connection = FakeConnection(rows=[{"id": "version-2"}])
    lifecycle = PostgresManualVersionLifecycle(FakePool(connection))  # type: ignore[arg-type]

    await lifecycle.mark_indexed(
        tenant_id="tenant-1",
        manual_id="manual-1",
        manual_version_id="version-2",
    )

    _, query, _ = connection.calls[0]
    assert "WITH advanced AS" in query
    assert "status IN ('indexed', 'current')" in query


@pytest.mark.anyio
async def test_mark_failed_never_updates_current_version() -> None:
    connection = FakeConnection()
    lifecycle = PostgresManualVersionLifecycle(FakePool(connection))  # type: ignore[arg-type]

    await lifecycle.mark_failed(
        tenant_id="tenant-1",
        manual_id="manual-1",
        manual_version_id="version-2",
        reason="injected failure",
    )

    _, query, args = connection.calls[0]
    assert "status IN ('staging', 'indexed')" in query
    assert "current_version_id" not in query
    assert args[-1] == "injected failure"


@pytest.mark.anyio
async def test_rollback_restores_archived_pointer_without_touching_units() -> None:
    connection = FakeConnection(rows=[{"current_version_id": "version-1"}])
    lifecycle = PostgresManualVersionLifecycle(FakePool(connection))  # type: ignore[arg-type]

    await lifecycle.rollback(
        tenant_id="tenant-1",
        manual_id="manual-1",
        manual_version_id="version-1",
    )

    _, query, _ = connection.calls[0]
    assert "status = 'archived'" in query
    assert "status = 'current'" in query
    assert "SET current_version_id = $3" in query
    assert "manual_units" not in query
