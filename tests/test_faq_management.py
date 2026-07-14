import hmac
import json
from base64 import urlsafe_b64encode
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from equipment_ops_rag_platform.api.faq import get_faq_management_service
from equipment_ops_rag_platform.core.config import Settings, get_settings
from equipment_ops_rag_platform.faq import (
    FAQConflictError,
    FAQCreate,
    FAQManagementService,
    FAQNotFoundError,
    FAQRecord,
    FAQSource,
    FAQStatus,
    FAQUpdate,
    FAQValidationError,
    normalize_faq_question,
)
from equipment_ops_rag_platform.faq.source_validation import MilvusFAQSourceValidator
from equipment_ops_rag_platform.main import create_app
from equipment_ops_rag_platform.storage.milvus.store import MilvusRetrievedUnit

NOW = datetime(2026, 7, 13, tzinfo=UTC)


class InMemoryAdminRepository:
    def __init__(self, *records: FAQRecord) -> None:
        self.records = {(record.tenant_id, record.id): record for record in records}
        self.conflict = False

    async def create(
        self,
        *,
        tenant_id: str,
        payload: FAQCreate,
        normalized_question: str,
        actor_id: str,
    ) -> FAQRecord:
        record = _record(
            tenant_id=tenant_id,
            question=payload.question,
            canonical_faq_id=payload.canonical_faq_id,
            answer=payload.answer,
            manual_id=payload.manual_id,
            manual_version=payload.manual_version,
            sources=payload.sources,
            status=FAQStatus.draft,
            actor_id=actor_id,
        )
        self.records[(tenant_id, record.id)] = record
        return record

    async def get(self, *, tenant_id: str, faq_id: UUID) -> FAQRecord | None:
        return self.records.get((tenant_id, faq_id))

    async def list(self, *, tenant_id: str) -> tuple[FAQRecord, ...]:
        return tuple(record for (owner, _), record in self.records.items() if owner == tenant_id)

    async def update(
        self,
        *,
        tenant_id: str,
        faq_id: UUID,
        changes: dict[str, object],
        actor_id: str,
    ) -> FAQRecord | None:
        current = self.records.get((tenant_id, faq_id))
        if current is None:
            return None
        updated = current.model_copy(
            update={
                **changes,
                "status": FAQStatus.draft,
                "revision": current.revision + 1,
                "updated_by": actor_id,
            }
        )
        self.records[(tenant_id, faq_id)] = updated
        return updated

    async def has_published_conflict(self, **_: object) -> bool:
        return self.conflict

    async def publish(
        self,
        *,
        tenant_id: str,
        faq_id: UUID,
        actor_id: str,
    ) -> FAQRecord | None:
        current = self.records.get((tenant_id, faq_id))
        if current is None:
            return None
        published = current.model_copy(
            update={
                "status": FAQStatus.published,
                "revision": current.revision + 1,
                "published_by": actor_id,
                "published_at": NOW,
                "updated_by": actor_id,
            }
        )
        self.records[(tenant_id, faq_id)] = published
        return published

    async def set_status(
        self,
        *,
        tenant_id: str,
        faq_id: UUID,
        status: FAQStatus,
        actor_id: str,
    ) -> FAQRecord | None:
        current = self.records.get((tenant_id, faq_id))
        if current is None:
            return None
        updated = current.model_copy(
            update={
                "status": status,
                "revision": current.revision + 1,
                "updated_by": actor_id,
            }
        )
        self.records[(tenant_id, faq_id)] = updated
        return updated


class RecordingSourceValidator:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def validate(self, **kwargs: object) -> None:
        self.calls.append(kwargs)


class FakeMilvusStore:
    def __init__(self, units: tuple[MilvusRetrievedUnit, ...]) -> None:
        self.units = units
        self.calls: list[dict[str, object]] = []

    def get_units_by_ids(self, **kwargs: object) -> tuple[MilvusRetrievedUnit, ...]:
        self.calls.append(kwargs)
        return self.units


@pytest.mark.anyio
async def test_management_service_publishes_canonical_with_source_audit() -> None:
    draft = _canonical(status=FAQStatus.draft)
    repository = InMemoryAdminRepository(draft)
    validator = RecordingSourceValidator()
    service = FAQManagementService(repository, validator)

    published = await service.publish(
        tenant_id="tenant-1",
        faq_id=draft.id,
        actor_id="publisher-1",
    )

    assert published.status is FAQStatus.published
    assert published.revision == 2
    assert published.published_by == "publisher-1"
    assert validator.calls[0]["tenant_id"] == "tenant-1"
    assert validator.calls[0]["manual_id"] == "manual-1"


@pytest.mark.anyio
async def test_management_service_rejects_published_question_conflict() -> None:
    draft = _canonical(status=FAQStatus.draft)
    repository = InMemoryAdminRepository(draft)
    repository.conflict = True

    with pytest.raises(FAQConflictError):
        await FAQManagementService(repository, RecordingSourceValidator()).publish(
            tenant_id="tenant-1",
            faq_id=draft.id,
            actor_id="publisher-1",
        )


@pytest.mark.anyio
async def test_management_service_rejects_cross_tenant_access() -> None:
    record = _canonical(tenant_id="tenant-2", status=FAQStatus.draft)
    service = FAQManagementService(
        InMemoryAdminRepository(record),
        RecordingSourceValidator(),
    )

    with pytest.raises(FAQNotFoundError):
        await service.get(tenant_id="tenant-1", faq_id=record.id)


@pytest.mark.anyio
async def test_management_service_rejects_linked_question_content() -> None:
    canonical = _canonical(status=FAQStatus.published)
    linked = _linked(canonical.id)
    service = FAQManagementService(
        InMemoryAdminRepository(canonical, linked),
        RecordingSourceValidator(),
    )

    with pytest.raises(FAQValidationError, match="inherit"):
        await service.update(
            tenant_id="tenant-1",
            faq_id=linked.id,
            actor_id="editor-1",
            payload=FAQUpdate(answer="不应单独维护"),
        )


@pytest.mark.anyio
async def test_management_service_disables_canonical_and_updates_audit() -> None:
    canonical = _canonical(status=FAQStatus.published)
    service = FAQManagementService(
        InMemoryAdminRepository(canonical),
        RecordingSourceValidator(),
    )

    disabled = await service.disable(
        tenant_id="tenant-1",
        faq_id=canonical.id,
        actor_id="publisher-2",
    )

    assert disabled.status is FAQStatus.disabled
    assert disabled.updated_by == "publisher-2"
    assert disabled.revision == canonical.revision + 1


@pytest.mark.anyio
async def test_milvus_source_validator_requires_current_matching_units() -> None:
    source = _uuid_source()
    store = FakeMilvusStore((_uuid_milvus_unit(),))

    await MilvusFAQSourceValidator(store).validate(  # type: ignore[arg-type]
        tenant_id="tenant-1",
        manual_id="00000000-0000-0000-0000-000000000101",
        manual_version="00000000-0000-0000-0000-000000000201",
        sources=(source,),
    )

    scope = store.calls[0]["scope"]
    assert str(scope.tenant_id) == "tenant-1"
    assert str(scope.manual_version_id) == "00000000-0000-0000-0000-000000000201"


@pytest.mark.anyio
async def test_milvus_source_validator_rejects_missing_or_superseded_units() -> None:
    with pytest.raises(FAQValidationError, match="missing or superseded"):
        await MilvusFAQSourceValidator(FakeMilvusStore(())).validate(  # type: ignore[arg-type]
            tenant_id="tenant-1",
            manual_id="00000000-0000-0000-0000-000000000101",
            manual_version="00000000-0000-0000-0000-000000000201",
            sources=(_uuid_source(),),
        )


def test_faq_api_requires_publish_scope() -> None:
    app = _test_app(_ApiService(_canonical(status=FAQStatus.draft)))
    client = TestClient(app)

    response = client.post(
        f"/faqs/{_ApiService.RECORD_ID}/publish",
        headers=_auth_headers(scopes=("faq:edit",)),
    )

    assert response.status_code == 403


def test_faq_api_uses_authenticated_tenant_and_actor() -> None:
    service = _ApiService(_canonical(status=FAQStatus.draft))
    app = _test_app(service)
    client = TestClient(app)

    response = client.post(
        "/faqs",
        headers=_auth_headers(scopes=("faq:edit",)),
        json={
            "question": "如何复位故障？",
            "answer": "先排除故障原因，再复位。",
            "manual_id": "manual-1",
            "manual_version": "v1",
            "sources": [_source().model_dump(mode="json")],
        },
    )

    assert response.status_code == 201
    assert service.last_create == {"tenant_id": "tenant-1", "actor_id": "user-1"}


class _ApiService:
    RECORD_ID = UUID("00000000-0000-0000-0000-000000000010")

    def __init__(self, record: FAQRecord) -> None:
        self.record = replace_record_id(record, self.RECORD_ID)
        self.last_create: dict[str, str] | None = None

    async def create(self, *, tenant_id: str, actor_id: str, payload: FAQCreate) -> FAQRecord:
        self.last_create = {"tenant_id": tenant_id, "actor_id": actor_id}
        return self.record.model_copy(
            update={
                "tenant_id": tenant_id,
                "question": payload.question,
                "normalized_question": normalize_faq_question(payload.question),
                "created_by": actor_id,
                "updated_by": actor_id,
            }
        )

    async def publish(self, **_: object) -> FAQRecord:
        return self.record


def _test_app(service: object):
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(auth_jwt_secret="dev-only-change-me")
    app.dependency_overrides[get_faq_management_service] = lambda: service
    return app


def _canonical(
    *,
    tenant_id: str = "tenant-1",
    status: FAQStatus,
) -> FAQRecord:
    return _record(
        tenant_id=tenant_id,
        question="故障解除后如何复位",
        answer="先排除故障原因，再执行复位。",
        status=status,
        manual_id="manual-1",
        manual_version="v1",
        sources=(_source(),),
    )


def _linked(canonical_id: UUID) -> FAQRecord:
    return _record(
        tenant_id="tenant-1",
        question="故障怎么复位",
        canonical_faq_id=canonical_id,
        status=FAQStatus.draft,
    )


def _record(
    *,
    tenant_id: str,
    question: str,
    status: FAQStatus,
    canonical_faq_id: UUID | None = None,
    answer: str | None = None,
    manual_id: str | None = None,
    manual_version: str | None = None,
    sources: tuple[FAQSource, ...] = (),
    actor_id: str = "admin-1",
) -> FAQRecord:
    return FAQRecord(
        id=uuid4(),
        tenant_id=tenant_id,
        question=question,
        normalized_question=normalize_faq_question(question),
        canonical_faq_id=canonical_faq_id,
        answer=answer,
        status=status,
        manual_id=manual_id,
        manual_version=manual_version,
        sources=sources,
        created_by=actor_id,
        updated_by=actor_id,
        published_by=actor_id if status is FAQStatus.published else None,
        created_at=NOW,
        updated_at=NOW,
        published_at=NOW if status is FAQStatus.published else None,
    )


def replace_record_id(record: FAQRecord, record_id: UUID) -> FAQRecord:
    return record.model_copy(update={"id": record_id})


def _source() -> FAQSource:
    return FAQSource(
        unit_id="manual-1:reset",
        page_numbers=(83, 84),
        manual_id="manual-1",
        manual_version="v1",
    )


def _milvus_unit() -> MilvusRetrievedUnit:
    return MilvusRetrievedUnit(
        unit_id="manual-1:reset",
        tenant_id="tenant-1",
        document_id="document-1",
        manual_id="manual-1",
        manual_version="v1",
        unit_type="prose",
        text="先排除故障原因，再执行复位。",
        embedding_model_id="bge-m3-onnx-int8",
        parser_version="v1",
    )


def _uuid_source() -> FAQSource:
    return FAQSource(
        unit_id="manual-1:reset",
        page_numbers=(83, 84),
        manual_id="00000000-0000-0000-0000-000000000101",
        manual_version="00000000-0000-0000-0000-000000000201",
        document_id="document-1",
        logical_unit_id="manual-1:reset",
    )


def _uuid_milvus_unit() -> MilvusRetrievedUnit:
    return _milvus_unit().model_copy(
        update={
            "manual_id": "00000000-0000-0000-0000-000000000101",
            "manual_version": "00000000-0000-0000-0000-000000000201",
            "manual_version_id": "00000000-0000-0000-0000-000000000201",
            "logical_unit_id": "manual-1:reset",
        }
    )


def _auth_headers(*, scopes: tuple[str, ...]) -> dict[str, str]:
    payload = {"sub": "user-1", "tenant_id": "tenant-1", "scopes": list(scopes)}
    return {"Authorization": f"Bearer {_jwt(payload)}"}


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
