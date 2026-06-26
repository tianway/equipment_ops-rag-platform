from fastapi import APIRouter, Response

from equipment_ops_rag_platform.observability.metrics import metrics_registry

router = APIRouter(tags=["metrics"])


@router.get("/metrics")
async def metrics() -> Response:
    return Response(
        content=metrics_registry.render_prometheus(),
        media_type="text/plain; version=0.0.4",
    )
