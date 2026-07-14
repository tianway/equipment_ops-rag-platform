import hashlib
import hmac
import json
from base64 import urlsafe_b64encode
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID

from fastapi.testclient import TestClient

from equipment_ops_rag_platform.api.ingestion import (
    get_document_blob_store,
    get_ingestion_job_repository,
    get_manual_upload_registry,
)
from equipment_ops_rag_platform.core.config import Settings, get_settings
from equipment_ops_rag_platform.domain import ManualUploadRegistration
from equipment_ops_rag_platform.ingestion import (
    EnqueuedIngestionJob,
    IngestionJobRecord,
    IngestionJobStage,
    IngestionJobState,
    IngestionJobStatus,
    get_ingestion_task_queue,
)
from equipment_ops_rag_platform.ingestion.blob_store import EmptyDocumentError, StoredDocumentBlob
from equipment_ops_rag_platform.main import create_app
from equipment_ops_rag_platform.storage.postgres import ManualNotFoundError, ManualRepositoryError

MANUAL_ID = "00000000-0000-0000-0000-000000000001"
VERSION_ID = "00000000-0000-0000-0000-000000000002"
DOCUMENT_ID = "00000000-0000-0000-0000-000000000003"
JOB_ID = "00000000-0000-0000-0000-000000000004"


class FakeIngestionQueue:
    def __init__(self) -> None:
        self.enqueued: list[dict[str, object]] = []
        self.status_queries: list[dict[str, str]] = []

    async def enqueue_document(
        self,
        *,
        tenant_id: str,
        filename: str,
        storage_key: str,
        content_hash: str,
        content_size: int,
        manual_id: str,
        manual_version_id: str,
        document_id: str,
        job_id: str,
        declaration_mode: str,
        idempotent: bool = False,
        compatibility_mode: bool = False,
    ) -> EnqueuedIngestionJob:
        self.enqueued.append(
            {
                "tenant_id": tenant_id,
                "filename": filename,
                "storage_key": storage_key,
                "content_hash": content_hash,
                "content_size": content_size,
                "manual_id": manual_id,
                "manual_version_id": manual_version_id,
                "document_id": document_id,
                "job_id": job_id,
                "declaration_mode": declaration_mode,
                "idempotent": idempotent,
                "compatibility_mode": compatibility_mode,
            }
        )
        return EnqueuedIngestionJob(
            job_id=job_id,
            status=IngestionJobStatus.queued,
            filename=filename,
            content_hash=content_hash,
            tenant_id=tenant_id,
            manual_id=manual_id,
            manual_version_id=manual_version_id,
            document_id=document_id,
            idempotent=idempotent,
            compatibility_mode=compatibility_mode,
        )

    async def get_job_status(self, job_id: str, *, tenant_id: str) -> IngestionJobState:
        self.status_queries.append({"job_id": job_id, "tenant_id": tenant_id})
        return IngestionJobState(job_id=job_id, status=IngestionJobStatus.queued)


class FakeBlobStore:
    def __init__(self) -> None:
        self.deleted: list[str] = []

    async def put(self, chunks, *, max_bytes: int) -> StoredDocumentBlob:
        content = b"".join([chunk async for chunk in chunks])
        if not content:
            raise EmptyDocumentError("empty")
        return StoredDocumentBlob(
            storage_key="documents/upload.pdf",
            content_hash=hashlib.sha256(content).hexdigest(),
            content_size=len(content),
        )

    def delete(self, storage_key: str) -> None:
        self.deleted.append(storage_key)

    def exists(self, storage_key: str) -> bool:
        return True

    def open(self, storage_key: str):
        raise NotImplementedError


class FakeJobRepository:
    def __init__(self, *, visible: bool = True) -> None:
        self.visible = visible
        self.queries: list[dict[str, str]] = []
        self.transitions: list[dict[str, object]] = []

    async def get(self, *, tenant_id: str, job_id: str) -> IngestionJobRecord | None:
        self.queries.append({"job_id": job_id, "tenant_id": tenant_id})
        if not self.visible:
            return None
        now = datetime(2026, 7, 13, tzinfo=UTC)
        return IngestionJobRecord(
            tenant_id=tenant_id,
            job_id=job_id,
            document_id=DOCUMENT_ID,
            manual_id=MANUAL_ID,
            manual_version_id=VERSION_ID,
            status="queued",
            stage="queued",
            source_filename="manual.pdf",
            content_hash="a" * 64,
            storage_key="documents/upload.pdf",
            queued_at=now,
            updated_at=now,
        )

    async def transition(self, **kwargs: object) -> IngestionJobRecord:
        self.transitions.append(kwargs)
        job = await self.get(
            tenant_id=str(kwargs["tenant_id"]),
            job_id=str(kwargs["job_id"]),
        )
        assert job is not None
        return job.model_copy(
            update={
                "status": IngestionJobStatus.failed,
                "stage": IngestionJobStage.failed,
                "error_code": kwargs.get("error_code"),
            }
        )


class FailingIngestionQueue:
    async def enqueue_document(self, **kwargs: object) -> EnqueuedIngestionJob:
        raise ConnectionError("redis unavailable")


def test_submit_ingestion_job_returns_accepted_status() -> None:
    app = _test_app()
    queue = FakeIngestionQueue()
    app.dependency_overrides[get_ingestion_task_queue] = lambda: queue
    client = TestClient(app)

    response = client.post(
        "/ingestion/jobs",
        headers=_auth_headers(),
        data={"mode": "new", "manual_key": "manual-a"},
        files={"file": ("manual.pdf", b"pdf-bytes", "application/pdf")},
    )

    assert response.status_code == 202
    assert response.json() == {
        "job_id": JOB_ID,
        "status": "queued",
        "filename": "manual.pdf",
        "content_hash": hashlib.sha256(b"pdf-bytes").hexdigest(),
        "tenant_id": "tenant-1",
        "manual_id": MANUAL_ID,
        "manual_version_id": VERSION_ID,
        "document_id": DOCUMENT_ID,
        "idempotent": False,
        "compatibility_mode": False,
    }
    assert queue.enqueued[0]["tenant_id"] == "tenant-1"
    assert queue.enqueued[0]["storage_key"] == "documents/upload.pdf"
    assert queue.enqueued[0]["content_size"] == len(b"pdf-bytes")


def test_submit_ingestion_job_uses_authenticated_tenant_not_form_tenant() -> None:
    app = _test_app()
    queue = FakeIngestionQueue()
    app.dependency_overrides[get_ingestion_task_queue] = lambda: queue
    client = TestClient(app)

    response = client.post(
        "/ingestion/jobs",
        headers=_auth_headers(tenant_id="tenant-1"),
        data={"tenant_id": "tenant-2", "mode": "new", "manual_key": "manual-a"},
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
        data={"mode": "new", "manual_key": "manual-a"},
        files={"file": ("manual.pdf", b"", "application/pdf")},
    )

    assert response.status_code == 400


def test_submit_ingestion_job_rejects_non_pdf_media_type() -> None:
    client = TestClient(_test_app())

    response = client.post(
        "/ingestion/jobs",
        headers=_auth_headers(),
        data={"mode": "new", "manual_key": "manual-a"},
        files={"file": ("manual.txt", b"%PDF-1.7", "text/plain")},
    )

    assert response.status_code == 415


def test_submit_ingestion_job_rejects_missing_token() -> None:
    app = _test_app()
    app.dependency_overrides[get_ingestion_task_queue] = lambda: FakeIngestionQueue()
    client = TestClient(app)

    response = client.post(
        "/ingestion/jobs",
        data={"mode": "new", "manual_key": "manual-a"},
        files={"file": ("manual.pdf", b"pdf-bytes", "application/pdf")},
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_get_ingestion_job_status() -> None:
    app = _test_app()
    repository = FakeJobRepository()
    app.dependency_overrides[get_ingestion_job_repository] = lambda: repository
    client = TestClient(app)

    response = client.get("/ingestion/jobs/job-1", headers=_auth_headers(tenant_id="tenant-1"))

    assert response.status_code == 200
    assert response.json() == {
        "job_id": "job-1",
        "status": "queued",
        "stage": "queued",
        "error_code": None,
        "result": {},
    }
    assert repository.queries == [{"job_id": "job-1", "tenant_id": "tenant-1"}]


def test_get_ingestion_job_status_hides_unknown_or_cross_tenant_job() -> None:
    app = _test_app(job_repository=FakeJobRepository(visible=False))
    client = TestClient(app)

    response = client.get("/ingestion/jobs/job-1", headers=_auth_headers())

    assert response.status_code == 404
    assert response.json()["detail"] == "Ingestion job not found"


def _auth_headers(*, tenant_id: str = "tenant-1") -> dict[str, str]:
    return {"Authorization": f"Bearer {_jwt({'sub': 'user-1', 'tenant_id': tenant_id})}"}


class FakeManualRegistry:
    def __init__(self, *, error: Exception | None = None, idempotent: bool = False) -> None:
        self.error = error
        self.idempotent = idempotent
        self.calls: list[dict[str, object]] = []

    async def register_upload(self, **kwargs: object) -> ManualUploadRegistration:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return ManualUploadRegistration(
            tenant_id=kwargs["tenant_id"],
            manual_id=MANUAL_ID,
            manual_version_id=VERSION_ID,
            document_id=UUID(DOCUMENT_ID),
            ingestion_job_id=UUID(JOB_ID),
            content_hash=kwargs["content_hash"],
            content_size=kwargs["content_size"],
            storage_key=kwargs["storage_key"],
            idempotent=self.idempotent,
        )


def test_submit_ingestion_job_requires_explicit_declaration_by_default() -> None:
    client = TestClient(_test_app())

    response = client.post(
        "/ingestion/jobs",
        headers=_auth_headers(),
        files={"file": ("manual.pdf", b"pdf-bytes", "application/pdf")},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Manual upload declaration is required"


def test_submit_revision_passes_persisted_scope_to_queue() -> None:
    registry = FakeManualRegistry()
    app = _test_app(registry)
    queue = FakeIngestionQueue()
    app.dependency_overrides[get_ingestion_task_queue] = lambda: queue
    client = TestClient(app)

    response = client.post(
        "/ingestion/jobs",
        headers=_auth_headers(),
        data={"mode": "revision", "manual_id": MANUAL_ID, "version_label": "v2"},
        files={"file": ("manual-v2.pdf", b"pdf-bytes", "application/pdf")},
    )

    assert response.status_code == 202
    assert queue.enqueued[0]["manual_id"] == MANUAL_ID
    assert queue.enqueued[0]["manual_version_id"] == VERSION_ID
    assert queue.enqueued[0]["document_id"] == DOCUMENT_ID
    assert queue.enqueued[0]["job_id"] == JOB_ID
    assert queue.enqueued[0]["declaration_mode"] == "revision"


def test_submit_revision_hides_unknown_or_cross_tenant_manual() -> None:
    registry = FakeManualRegistry(error=ManualNotFoundError("manual not found"))
    client = TestClient(_test_app(registry))

    response = client.post(
        "/ingestion/jobs",
        headers=_auth_headers(),
        data={"mode": "revision", "manual_id": MANUAL_ID},
        files={"file": ("manual-v2.pdf", b"pdf-bytes", "application/pdf")},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Manual not found"


def test_database_failure_deletes_unreferenced_blob() -> None:
    blob_store = FakeBlobStore()
    registry = FakeManualRegistry(error=ManualRepositoryError("database unavailable"))
    client = TestClient(_test_app(registry, blob_store=blob_store))

    response = client.post(
        "/ingestion/jobs",
        headers=_auth_headers(),
        data={"mode": "new", "manual_key": "manual-a"},
        files={"file": ("manual.pdf", b"%PDF-1.7", "application/pdf")},
    )

    assert response.status_code == 503
    assert blob_store.deleted == ["documents/upload.pdf"]


def test_queue_failure_marks_persistent_job_failed_without_orphaning_blob() -> None:
    blob_store = FakeBlobStore()
    job_repository = FakeJobRepository()
    app = _test_app(blob_store=blob_store, job_repository=job_repository)
    app.dependency_overrides[get_ingestion_task_queue] = lambda: FailingIngestionQueue()
    client = TestClient(app)

    response = client.post(
        "/ingestion/jobs",
        headers=_auth_headers(),
        data={"mode": "new", "manual_key": "manual-a"},
        files={"file": ("manual.pdf", b"%PDF-1.7", "application/pdf")},
    )

    assert response.status_code == 503
    assert job_repository.transitions[0]["error_code"] == "queue_enqueue_failed"
    assert blob_store.deleted == []


def test_idempotent_upload_reuses_existing_job_and_removes_duplicate_blob() -> None:
    blob_store = FakeBlobStore()
    queue = FakeIngestionQueue()
    app = _test_app(FakeManualRegistry(idempotent=True), blob_store=blob_store)
    app.dependency_overrides[get_ingestion_task_queue] = lambda: queue
    client = TestClient(app)

    response = client.post(
        "/ingestion/jobs",
        headers=_auth_headers(),
        data={"mode": "revision", "manual_id": MANUAL_ID},
        files={"file": ("manual.pdf", b"%PDF-1.7", "application/pdf")},
    )

    assert response.status_code == 202
    assert response.json()["idempotent"] is True
    assert queue.enqueued == []
    assert blob_store.deleted == ["documents/upload.pdf"]


def test_legacy_upload_is_explicitly_enabled_and_traced() -> None:
    app = _test_app(legacy_upload_enabled=True)
    queue = FakeIngestionQueue()
    app.dependency_overrides[get_ingestion_task_queue] = lambda: queue
    client = TestClient(app)

    response = client.post(
        "/ingestion/jobs",
        headers=_auth_headers(),
        files={"file": ("Legacy Manual.pdf", b"pdf-bytes", "application/pdf")},
    )

    assert response.status_code == 202
    assert response.json()["compatibility_mode"] is True
    assert queue.enqueued[0]["compatibility_mode"] is True
    assert queue.enqueued[0]["declaration_mode"] == "new"


def _test_app(
    registry: FakeManualRegistry | None = None,
    *,
    legacy_upload_enabled: bool = False,
    blob_store: FakeBlobStore | None = None,
    job_repository: FakeJobRepository | None = None,
):
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(
        auth_jwt_secret="dev-only-change-me",
        legacy_ingestion_upload_enabled=legacy_upload_enabled,
    )
    app.dependency_overrides[get_manual_upload_registry] = lambda: registry or FakeManualRegistry()
    app.dependency_overrides[get_document_blob_store] = lambda: blob_store or FakeBlobStore()
    app.dependency_overrides[get_ingestion_job_repository] = (
        lambda: job_repository or FakeJobRepository()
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
