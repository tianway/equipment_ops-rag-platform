from datetime import UTC, datetime, timedelta
from uuid import uuid4

from arq import cron
from arq.connections import RedisSettings

from equipment_ops_rag_platform.core.config import get_settings
from equipment_ops_rag_platform.ingestion import (
    ArqIngestionTaskQueue,
    FileSystemDocumentBlobStore,
    ingest_document,
)
from equipment_ops_rag_platform.ingestion.mineru import HttpMinerUClient
from equipment_ops_rag_platform.ingestion.reconciliation import IngestionJobReconciler
from equipment_ops_rag_platform.storage.milvus import MilvusManualUnitStore
from equipment_ops_rag_platform.storage.postgres import (
    PostgresIngestionJobRepository,
    create_postgres_pool,
)


async def startup(ctx: dict) -> None:
    settings = get_settings()
    ctx["settings"] = settings
    blob_store = FileSystemDocumentBlobStore(settings.document_blob_dir)
    _check_document_volume(settings.document_blob_dir)
    ctx["document_blob_store"] = blob_store
    store = MilvusManualUnitStore(
        uri=settings.milvus_uri,
        read_collection_name=settings.milvus_read_collection,
        write_collection_name=settings.milvus_write_collection,
        allow_legacy_writes=settings.milvus_allow_legacy_writes,
    )
    store.ensure_collection()
    ctx["manual_unit_store"] = store
    pool = await create_postgres_pool(settings.postgres_dsn)
    if pool is None:
        raise RuntimeError("PostgreSQL is unavailable for ingestion worker")
    ctx["postgres_pool"] = pool
    try:
        await _check_postgres_migration(pool)
    except Exception:
        await pool.close()
        ctx.pop("postgres_pool", None)
        raise
    if settings.ingestion_parser_backend == "legacy":
        ctx["mineru_health"] = {"status": "skipped_for_legacy_rollback"}
        return
    mineru_client = HttpMinerUClient(
        base_url=settings.mineru_base_url,
        expected_version=settings.mineru_version,
        expected_protocol_version=settings.mineru_protocol_version,
        connect_timeout_seconds=settings.mineru_connect_timeout_seconds,
        read_timeout_seconds=settings.mineru_read_timeout_seconds,
        request_timeout_seconds=settings.mineru_request_timeout_seconds,
    )
    try:
        ctx["mineru_health"] = mineru_client.health()
    except Exception:
        await pool.close()
        ctx.pop("postgres_pool", None)
        raise
    finally:
        mineru_client.close()


async def shutdown(ctx: dict) -> None:
    pool = ctx.get("postgres_pool")
    if pool is not None:
        await pool.close()


async def reconcile_stale_ingestion_jobs(ctx: dict) -> dict[str, int]:
    settings = ctx["settings"]
    pool = ctx.get("postgres_pool")
    if pool is None:
        raise RuntimeError("PostgreSQL is unavailable for ingestion reconciliation")
    stale_before = datetime.now(UTC) - timedelta(seconds=settings.ingestion_stale_after_seconds)
    async with pool.acquire() as connection:
        report = await IngestionJobReconciler(
            repository=PostgresIngestionJobRepository(connection),
            queue=ArqIngestionTaskQueue(settings),
        ).run(stale_before=stale_before)
    return report.model_dump()


def _check_document_volume(root) -> None:
    readiness_dir = root / ".readiness"
    readiness_dir.mkdir(parents=True, exist_ok=True)
    probe = readiness_dir / f"{uuid4().hex}.tmp"
    try:
        probe.write_bytes(b"ready")
        if probe.read_bytes() != b"ready":
            raise RuntimeError("document volume readiness probe mismatch")
    finally:
        probe.unlink(missing_ok=True)


async def _check_postgres_migration(pool: object) -> None:
    async with pool.acquire() as connection:  # type: ignore[attr-defined]
        ready = await connection.fetchval(
            """
            SELECT to_regclass('public.ingestion_jobs') IS NOT NULL
               AND to_regclass('public.documents') IS NOT NULL
               AND NOT EXISTS (
                   SELECT required.column_name
                   FROM unnest(ARRAY[
                       'documents.storage_key',
                       'documents.manual_version_id',
                       'ingestion_jobs.manual_version_id',
                       'ingestion_jobs.error_code'
                   ]) AS required(column_name)
                   WHERE NOT EXISTS (
                       SELECT 1
                       FROM information_schema.columns AS column_info
                       WHERE column_info.table_schema = 'public'
                         AND column_info.table_name = split_part(required.column_name, '.', 1)
                         AND column_info.column_name = split_part(required.column_name, '.', 2)
                   )
               )
            """
        )
    if ready is not True:
        raise RuntimeError("PostgreSQL ingestion_jobs migration is unavailable")


class WorkerSettings:
    settings = get_settings()
    redis_settings = RedisSettings(host=settings.redis_host, port=settings.redis_port)
    queue_name = settings.ingestion_queue_name
    max_jobs = settings.ingestion_worker_max_jobs
    job_timeout = settings.ingestion_job_timeout_seconds
    functions = [ingest_document]
    on_startup = startup
    on_shutdown = shutdown
    cron_jobs = [
        cron(
            reconcile_stale_ingestion_jobs,
            minute={0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50, 55},
            second=0,
            run_at_startup=True,
            timeout=60,
        )
    ]
