import hashlib
import hmac
import json
from base64 import urlsafe_b64encode
from hashlib import sha256

from fastapi.testclient import TestClient

from equipment_ops_rag_platform.core.config import Settings, get_settings
from equipment_ops_rag_platform.ingestion import (
    EnqueuedIngestionJob,
    IngestionJobState,
    IngestionJobStatus,
    get_ingestion_task_queue,
)
from equipment_ops_rag_platform.main import create_app


class FakeIngestionQueue:
    def __init__(self) -> None:
        self.enqueued: list[dict[str, object]] = []
        self.status_queries: list[dict[str, str]] = []

    async def enqueue_document(
        self,
        *,
        tenant_id: str,
        filename: str,
        content: bytes,
        content_hash: str,
        content_size: int,
    ) -> EnqueuedIngestionJob:
        self.enqueued.append(
            {
                "tenant_id": tenant_id,
                "filename": filename,
                "content": content,
                "content_hash": content_hash,
                "content_size": content_size,
            }
        )
        return EnqueuedIngestionJob(
            job_id="job-1",
            status=IngestionJobStatus.queued,
            filename=filename,
            content_hash=content_hash,
        )

    async def get_job_status(self, job_id: str, *, tenant_id: str) -> IngestionJobState:
        self.status_queries.append({"job_id": job_id, "tenant_id": tenant_id})
        return IngestionJobState(job_id=job_id, status=IngestionJobStatus.queued)


def test_submit_ingestion_job_returns_accepted_status() -> None:
    app = _test_app()
    queue = FakeIngestionQueue()
    app.dependency_overrides[get_ingestion_task_queue] = lambda: queue
    client = TestClient(app)

    response = client.post(
        "/ingestion/jobs",
        headers=_auth_headers(),
        files={"file": ("manual.pdf", b"pdf-bytes", "application/pdf")},
    )

    assert response.status_code == 202
    assert response.json() == {
        "job_id": "job-1",
        "status": "queued",
        "filename": "manual.pdf",
        "content_hash": hashlib.sha256(b"pdf-bytes").hexdigest(),
    }
    assert queue.enqueued[0]["tenant_id"] == "tenant-1"
    assert queue.enqueued[0]["content"] == b"pdf-bytes"
    assert queue.enqueued[0]["content_size"] == len(b"pdf-bytes")


def test_submit_ingestion_job_uses_authenticated_tenant_not_form_tenant() -> None:
    app = _test_app()
    queue = FakeIngestionQueue()
    app.dependency_overrides[get_ingestion_task_queue] = lambda: queue
    client = TestClient(app)

    response = client.post(
        "/ingestion/jobs",
        headers=_auth_headers(tenant_id="tenant-1"),
        data={"tenant_id": "tenant-2"},
        files={"file": ("manual.pdf", b"pdf-bytes", "application/pdf")},
    )

    assert response.status_code == 202
    assert queue.enqueued[0]["tenant_id"] == "tenant-1"


def test_submit_ingestion_job_rejects_empty_file() -> None:
    app = _test_app()
    app.dependency_overrides[get_ingestion_task_queue] = lambda: FakeIngestionQueue()
    client = TestClient(app)

    response = client.post(
        "/ingestion/jobs",
        headers=_auth_headers(),
        files={"file": ("manual.pdf", b"", "application/pdf")},
    )

    assert response.status_code == 400


def test_submit_ingestion_job_rejects_missing_token() -> None:
    app = _test_app()
    app.dependency_overrides[get_ingestion_task_queue] = lambda: FakeIngestionQueue()
    client = TestClient(app)

    response = client.post(
        "/ingestion/jobs",
        files={"file": ("manual.pdf", b"pdf-bytes", "application/pdf")},
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_get_ingestion_job_status() -> None:
    app = _test_app()
    queue = FakeIngestionQueue()
    app.dependency_overrides[get_ingestion_task_queue] = lambda: queue
    client = TestClient(app)

    response = client.get("/ingestion/jobs/job-1", headers=_auth_headers(tenant_id="tenant-1"))

    assert response.status_code == 200
    assert response.json() == {"job_id": "job-1", "status": "queued"}
    assert queue.status_queries == [{"job_id": "job-1", "tenant_id": "tenant-1"}]


def _auth_headers(*, tenant_id: str = "tenant-1") -> dict[str, str]:
    return {"Authorization": f"Bearer {_jwt({'sub': 'user-1', 'tenant_id': tenant_id})}"}


def _test_app():
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        auth_jwt_secret="dev-only-change-me"
    )
    return app


def _jwt(payload: dict[str, object], secret: str = "dev-only-change-me") -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    header_segment = _b64_json(header)
    payload_segment = _b64_json(payload)
    signed_payload = f"{header_segment}.{payload_segment}".encode("ascii")
    signature = hmac.new(secret.encode("utf-8"), signed_payload, sha256).digest()
    return f"{header_segment}.{payload_segment}.{_b64(signature)}"


def _b64_json(payload: dict[str, object]) -> str:
    return _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))


def _b64(payload: bytes) -> str:
    return urlsafe_b64encode(payload).decode("ascii").rstrip("=")
