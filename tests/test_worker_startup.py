import pytest

from equipment_ops_rag_platform import worker
from equipment_ops_rag_platform.core.config import Settings


@pytest.mark.anyio
async def test_worker_startup_validates_v2_collection_before_accepting_jobs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    class FakeStore:
        def __init__(self, **kwargs: object) -> None:
            self.kwargs = kwargs

        def ensure_collection(self) -> None:
            events.append("milvus-validated")

    async def fake_create_pool(dsn: str) -> object:
        events.append("postgres-connected")
        return object()

    async def fake_check_migration(pool: object) -> None:
        del pool

    class FakeMinerUClient:
        def __init__(self, **kwargs: object) -> None:
            pass

        def health(self) -> object:
            events.append("mineru-validated")
            return object()

        def close(self) -> None:
            pass

    monkeypatch.setattr(
        worker, "get_settings", lambda: Settings(ingestion_parser_backend="mineru")
    )
    monkeypatch.setattr(worker, "MilvusManualUnitStore", FakeStore)
    monkeypatch.setattr(worker, "create_postgres_pool", fake_create_pool)
    monkeypatch.setattr(worker, "_check_postgres_migration", fake_check_migration)
    monkeypatch.setattr(worker, "HttpMinerUClient", FakeMinerUClient)
    context: dict[str, object] = {}

    await worker.startup(context)

    assert events == ["milvus-validated", "postgres-connected", "mineru-validated"]
    assert isinstance(context["manual_unit_store"], FakeStore)


@pytest.mark.anyio
async def test_worker_startup_fails_before_postgres_when_v2_schema_is_incompatible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    postgres_called = False

    class IncompatibleStore:
        def __init__(self, **_: object) -> None:
            pass

        def ensure_collection(self) -> None:
            raise RuntimeError("incompatible V2 schema")

    async def fake_create_pool(dsn: str) -> object:
        nonlocal postgres_called
        postgres_called = True
        return object()

    async def fake_check_migration(pool: object) -> None:
        del pool

    monkeypatch.setattr(
        worker, "get_settings", lambda: Settings(ingestion_parser_backend="mineru")
    )
    monkeypatch.setattr(worker, "MilvusManualUnitStore", IncompatibleStore)
    monkeypatch.setattr(worker, "create_postgres_pool", fake_create_pool)
    monkeypatch.setattr(worker, "_check_postgres_migration", fake_check_migration)
    monkeypatch.setattr(worker, "HttpMinerUClient", object)

    with pytest.raises(RuntimeError, match="incompatible"):
        await worker.startup({})

    assert postgres_called is False


@pytest.mark.anyio
async def test_worker_startup_fails_when_mineru_version_is_incompatible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeStore:
        def __init__(self, **kwargs: object) -> None:
            pass

        def ensure_collection(self) -> None:
            pass

    class FakePool:
        async def close(self) -> None:
            pass

    class IncompatibleMinerUClient:
        def __init__(self, **kwargs: object) -> None:
            pass

        def health(self) -> object:
            raise RuntimeError("version mismatch")

        def close(self) -> None:
            pass

    async def fake_create_pool(dsn: str) -> object:
        return FakePool()

    async def fake_check_migration(pool: object) -> None:
        del pool

    monkeypatch.setattr(
        worker, "get_settings", lambda: Settings(ingestion_parser_backend="mineru")
    )
    monkeypatch.setattr(worker, "MilvusManualUnitStore", FakeStore)
    monkeypatch.setattr(worker, "create_postgres_pool", fake_create_pool)
    monkeypatch.setattr(worker, "_check_postgres_migration", fake_check_migration)
    monkeypatch.setattr(worker, "HttpMinerUClient", IncompatibleMinerUClient)

    with pytest.raises(RuntimeError, match="version mismatch"):
        await worker.startup({})
