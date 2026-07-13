from arq.connections import RedisSettings

from equipment_ops_rag_platform.core.config import get_settings
from equipment_ops_rag_platform.ingestion import ingest_document
from equipment_ops_rag_platform.storage.postgres import create_postgres_pool


async def startup(ctx: dict) -> None:
    settings = get_settings()
    ctx["settings"] = settings
    ctx["postgres_pool"] = await create_postgres_pool(settings.postgres_dsn)


async def shutdown(ctx: dict) -> None:
    pool = ctx.get("postgres_pool")
    if pool is not None:
        await pool.close()


class WorkerSettings:
    settings = get_settings()
    redis_settings = RedisSettings(host=settings.redis_host, port=settings.redis_port)
    functions = [ingest_document]
    on_startup = startup
    on_shutdown = shutdown
