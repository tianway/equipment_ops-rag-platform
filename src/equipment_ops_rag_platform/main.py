import uvicorn
from fastapi import FastAPI

from equipment_ops_rag_platform.api.health import router as health_router
from equipment_ops_rag_platform.api.ingestion import router as ingestion_router
from equipment_ops_rag_platform.core.config import get_settings
from equipment_ops_rag_platform.core.logging import configure_logging


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title="Equipment Ops RAG Platform",
        version="0.1.0",
    )
    app.include_router(health_router, prefix="/health")
    app.include_router(ingestion_router)
    return app


app = create_app()


def run() -> None:
    settings = get_settings()
    uvicorn.run(
        "equipment_ops_rag_platform.main:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=settings.environment == "local",
    )
