import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, Request

from equipment_ops_rag_platform.api.faq import router as faq_router
from equipment_ops_rag_platform.api.health import router as health_router
from equipment_ops_rag_platform.api.ingestion import router as ingestion_router
from equipment_ops_rag_platform.api.metrics import router as metrics_router
from equipment_ops_rag_platform.api.query import router as query_router
from equipment_ops_rag_platform.core.config import get_settings
from equipment_ops_rag_platform.core.logging import configure_logging
from equipment_ops_rag_platform.observability.metrics import metrics_registry
from equipment_ops_rag_platform.storage.postgres import create_postgres_pool


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    pool = await create_postgres_pool(settings.postgres_dsn)
    app.state.postgres_pool = pool
    try:
        yield
    finally:
        if pool is not None:
            await pool.close()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title="Equipment Ops RAG Platform",
        version="0.1.0",
        lifespan=_lifespan,
    )
    _install_metrics_middleware(app)
    app.include_router(health_router, prefix="/health")
    app.include_router(faq_router)
    app.include_router(ingestion_router)
    app.include_router(query_router)
    app.include_router(metrics_router)
    return app


def _install_metrics_middleware(app: FastAPI) -> None:
    @app.middleware("http")
    async def record_http_metrics(request: Request, call_next):
        started_at = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            return response
        finally:
            elapsed_seconds = time.perf_counter() - started_at
            labels = {
                "method": request.method,
                "path": request.url.path,
                "status": str(status_code),
            }
            metrics_registry.increment("equipment_ops_http_requests_total", labels=labels)
            metrics_registry.increment(
                "equipment_ops_http_request_duration_seconds_count",
                labels=labels,
            )
            metrics_registry.increment(
                "equipment_ops_http_request_duration_seconds_sum",
                amount=elapsed_seconds,
                labels=labels,
            )
            if status_code >= 500:
                metrics_registry.increment("equipment_ops_http_errors_total", labels=labels)


app = create_app()


def run() -> None:
    settings = get_settings()
    uvicorn.run(
        "equipment_ops_rag_platform.main:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=settings.environment == "local",
    )
