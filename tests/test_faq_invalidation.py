import pytest

from equipment_ops_rag_platform.faq import FAQInvalidationError
from equipment_ops_rag_platform.storage.postgres.faq_invalidation import (
    PostgresFAQSourceInvalidator,
)


class FakeConnection:
    def __init__(self, *, error: bool = False) -> None:
        self.error = error
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    async def fetch(self, query: str, *args: object) -> list[object]:
        self.calls.append((query, args))
        if self.error:
            raise RuntimeError("database failed")
        return [{"id": "faq-1"}, {"id": "faq-2"}]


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

    async def close(self) -> None:
        return None


@pytest.mark.anyio
async def test_postgres_faq_invalidator_marks_matching_sources_for_review() -> None:
    connection = FakeConnection()
    invalidator = PostgresFAQSourceInvalidator(FakePool(connection))  # type: ignore[arg-type]

    count = await invalidator.mark_review_required(
        tenant_id="tenant-1",
        source_unit_ids=("unit-1", "unit-1", "unit-2"),
        actor_id="ingestion-worker",
    )

    assert count == 2
    query, args = connection.calls[0]
    assert "status = 'review_required'" in query
    assert "jsonb_array_elements(faq.sources)" in query
    assert args == ("tenant-1", ["unit-1", "unit-2"], "ingestion-worker")


@pytest.mark.anyio
async def test_postgres_faq_invalidator_fails_when_pool_is_unavailable() -> None:
    invalidator = PostgresFAQSourceInvalidator(None)

    with pytest.raises(FAQInvalidationError, match="unavailable"):
        await invalidator.mark_review_required(
            tenant_id="tenant-1",
            source_unit_ids=("unit-1",),
            actor_id="ingestion-worker",
        )


@pytest.mark.anyio
async def test_postgres_faq_invalidator_wraps_query_failures() -> None:
    invalidator = PostgresFAQSourceInvalidator(  # type: ignore[arg-type]
        FakePool(FakeConnection(error=True))
    )

    with pytest.raises(FAQInvalidationError, match="query failed"):
        await invalidator.mark_review_required(
            tenant_id="tenant-1",
            source_unit_ids=("unit-1",),
            actor_id="ingestion-worker",
        )
