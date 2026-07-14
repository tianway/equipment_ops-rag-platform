from enum import StrEnum
from typing import Protocol

from pydantic import BaseModel, ConfigDict, ValidationError

from equipment_ops_rag_platform.domain import (
    ManualId,
    ManualRecord,
    ManualRetrievalScope,
    ManualStatus,
)


class ScopeResolutionReason(StrEnum):
    explicit_manual = "explicit_manual"
    unique_active_manual = "unique_active_manual"
    manual_not_found = "manual_not_found"
    manual_has_no_current_version = "manual_has_no_current_version"
    no_available_manual = "no_available_manual"
    manual_selection_required = "manual_selection_required"


class ScopeResolution(BaseModel):
    model_config = ConfigDict(frozen=True)

    scope: ManualRetrievalScope | None = None
    reason: ScopeResolutionReason
    available_manual_ids: tuple[str, ...] = ()

    @property
    def resolved(self) -> bool:
        return self.scope is not None


class ManualScopeRepository(Protocol):
    async def get_manual(self, *, tenant_id: str, manual_id: ManualId | str) -> ManualRecord | None:
        """Return a manual only when it belongs to the supplied tenant."""

    async def list_active_manuals(self, *, tenant_id: str) -> tuple[ManualRecord, ...]:
        """Return active manuals only within the supplied tenant."""


class RetrievalScopeResolver:
    def __init__(self, repository: ManualScopeRepository) -> None:
        self._repository = repository

    async def resolve(
        self,
        *,
        tenant_id: str,
        manual_id: str | None,
    ) -> ScopeResolution:
        if manual_id is not None:
            return await self._resolve_explicit(tenant_id=tenant_id, manual_id=manual_id)
        manuals = await self._repository.list_active_manuals(tenant_id=tenant_id)
        usable = tuple(manual for manual in manuals if manual.current_version_id is not None)
        if not usable:
            return ScopeResolution(reason=ScopeResolutionReason.no_available_manual)
        if len(usable) > 1:
            return ScopeResolution(
                reason=ScopeResolutionReason.manual_selection_required,
                available_manual_ids=tuple(str(manual.manual_id) for manual in usable),
            )
        manual = usable[0]
        assert manual.current_version_id is not None
        return ScopeResolution(
            scope=ManualRetrievalScope(
                tenant_id=tenant_id,
                manual_id=manual.manual_id,
                manual_version_id=manual.current_version_id,
            ),
            reason=ScopeResolutionReason.unique_active_manual,
        )

    async def _resolve_explicit(self, *, tenant_id: str, manual_id: str) -> ScopeResolution:
        try:
            parsed_manual_id = ManualId(manual_id)
        except ValidationError:
            return ScopeResolution(reason=ScopeResolutionReason.manual_not_found)
        manual = await self._repository.get_manual(
            tenant_id=tenant_id,
            manual_id=parsed_manual_id,
        )
        if manual is None or manual.status is not ManualStatus.active:
            return ScopeResolution(reason=ScopeResolutionReason.manual_not_found)
        if manual.current_version_id is None:
            return ScopeResolution(reason=ScopeResolutionReason.manual_has_no_current_version)
        return ScopeResolution(
            scope=ManualRetrievalScope(
                tenant_id=tenant_id,
                manual_id=manual.manual_id,
                manual_version_id=manual.current_version_id,
            ),
            reason=ScopeResolutionReason.explicit_manual,
        )
