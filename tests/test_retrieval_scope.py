from datetime import UTC, datetime

import pytest

from equipment_ops_rag_platform.domain import (
    ManualRecord,
    ManualRetrievalScope,
    ManualStatus,
)
from equipment_ops_rag_platform.retrieval import (
    RetrievalScopeResolver,
    RetrievalScopeViolation,
    ScopeResolutionReason,
)
from equipment_ops_rag_platform.storage.milvus import (
    assert_units_in_scope,
    build_manual_scope_filter,
)
from equipment_ops_rag_platform.storage.milvus.store import MilvusRetrievedUnit

MANUAL_A = "00000000-0000-0000-0000-000000000101"
MANUAL_B = "00000000-0000-0000-0000-000000000102"
VERSION_A = "00000000-0000-0000-0000-000000000201"


class FakeManualRepository:
    def __init__(self, manuals: tuple[ManualRecord, ...]) -> None:
        self.manuals = manuals

    async def get_manual(self, *, tenant_id: str, manual_id: object) -> ManualRecord | None:
        return next(
            (
                manual
                for manual in self.manuals
                if str(manual.tenant_id) == tenant_id and str(manual.manual_id) == str(manual_id)
            ),
            None,
        )

    async def list_active_manuals(self, *, tenant_id: str) -> tuple[ManualRecord, ...]:
        return tuple(
            manual
            for manual in self.manuals
            if str(manual.tenant_id) == tenant_id and manual.status is ManualStatus.active
        )


@pytest.mark.anyio
async def test_scope_resolver_resolves_explicit_and_unique_manual() -> None:
    resolver = RetrievalScopeResolver(FakeManualRepository((_manual(MANUAL_A),)))

    explicit = await resolver.resolve(tenant_id="tenant-1", manual_id=MANUAL_A)
    automatic = await resolver.resolve(tenant_id="tenant-1", manual_id=None)

    assert explicit.reason is ScopeResolutionReason.explicit_manual
    assert explicit.scope == automatic.scope
    assert automatic.reason is ScopeResolutionReason.unique_active_manual


@pytest.mark.anyio
async def test_scope_resolver_fails_closed_for_cross_tenant_stale_and_ambiguous() -> None:
    stale = _manual(MANUAL_A).model_copy(update={"current_version_id": None})
    resolver = RetrievalScopeResolver(
        FakeManualRepository((stale, _manual(MANUAL_B), _manual(MANUAL_A, tenant="tenant-2")))
    )

    cross_tenant = await resolver.resolve(tenant_id="tenant-1", manual_id=MANUAL_A)
    ambiguous = await resolver.resolve(tenant_id="tenant-1", manual_id=None)

    assert cross_tenant.reason is ScopeResolutionReason.manual_has_no_current_version
    assert ambiguous.reason is ScopeResolutionReason.unique_active_manual
    unknown = await resolver.resolve(tenant_id="tenant-1", manual_id="not-a-uuid")
    assert unknown.reason is ScopeResolutionReason.manual_not_found

    two_usable = RetrievalScopeResolver(
        FakeManualRepository((_manual(MANUAL_A), _manual(MANUAL_B)))
    )
    selection = await two_usable.resolve(tenant_id="tenant-1", manual_id=None)
    assert selection.reason is ScopeResolutionReason.manual_selection_required
    assert selection.available_manual_ids == (MANUAL_A, MANUAL_B)


def test_manual_scope_filter_contains_all_dimensions_and_escapes_tenant() -> None:
    scope = _scope(tenant='tenant-"quoted')

    expression = build_manual_scope_filter(scope, v2=True)

    assert 'tenant_id == "tenant-\\"quoted"' in expression
    assert f'manual_id == "{MANUAL_A}"' in expression
    assert f'manual_version_id == "{VERSION_A}"' in expression
    with pytest.raises(TypeError, match="ManualRetrievalScope"):
        build_manual_scope_filter(None, v2=True)  # type: ignore[arg-type]


def test_candidate_scope_assertion_rejects_cross_manual_unit() -> None:
    unit = _unit().model_copy(update={"manual_id": MANUAL_B})

    with pytest.raises(RetrievalScopeViolation, match="outside"):
        assert_units_in_scope((unit,), _scope())


def _manual(manual_id: str, *, tenant: str = "tenant-1") -> ManualRecord:
    now = datetime(2026, 7, 13, tzinfo=UTC)
    return ManualRecord(
        tenant_id=tenant,
        manual_id=manual_id,
        manual_key=f"manual-{manual_id[-3:]}",
        display_name="Manual",
        status=ManualStatus.active,
        current_version_id=VERSION_A,
        created_at=now,
        updated_at=now,
    )


def _scope(*, tenant: str = "tenant-1") -> ManualRetrievalScope:
    return ManualRetrievalScope(
        tenant_id=tenant,
        manual_id=MANUAL_A,
        manual_version_id=VERSION_A,
    )


def _unit() -> MilvusRetrievedUnit:
    return MilvusRetrievedUnit(
        unit_id="unit-1",
        tenant_id="tenant-1",
        document_id="document-1",
        manual_id=MANUAL_A,
        manual_version=VERSION_A,
        unit_type="prose",
        text="text",
        embedding_model_id="bge-m3",
        parser_version="parser-v1",
    )
