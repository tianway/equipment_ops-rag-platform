from arq.connections import RedisSettings

from equipment_ops_rag_platform.core.config import get_settings
from equipment_ops_rag_platform.ingestion import ingest_document


async def startup(ctx: dict) -> None:
    ctx["settings"] = get_settings()


class WorkerSettings:
    settings = get_settings()
    redis_settings = RedisSettings(host=settings.redis_host, port=settings.redis_port)
    functions = [ingest_document]
    on_startup = startup
