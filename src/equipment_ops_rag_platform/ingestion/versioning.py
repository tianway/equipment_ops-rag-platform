from enum import StrEnum

from pydantic import BaseModel, Field, model_validator

from equipment_ops_rag_platform.domain import RetrievalUnit


class ManualUploadKind(StrEnum):
    new_manual = "new_manual"
    revision = "revision"


class ManualVersion(BaseModel):
    manual_id: str
    version_id: str
    parent_version_id: str | None = None
    is_current: bool = False


class ManualVersionLineage(BaseModel):
    manual_id: str
    versions: tuple[ManualVersion, ...] = Field(default_factory=tuple)

    @model_validator(mode="after")
    def require_single_current_version(self) -> "ManualVersionLineage":
        current_versions = [version for version in self.versions if version.is_current]
        if len(current_versions) > 1:
            raise ValueError("manual lineage can have only one current version")
        return self

    @property
    def current_version(self) -> ManualVersion | None:
        return next((version for version in self.versions if version.is_current), None)


class ManualUploadDeclaration(BaseModel):
    kind: ManualUploadKind
    manual_id: str | None = None
    source_manual_version: str

    @model_validator(mode="after")
    def require_manual_id_for_revision(self) -> "ManualUploadDeclaration":
        if self.kind is ManualUploadKind.revision and not self.manual_id:
            raise ValueError("revision uploads require an existing manual_id")
        return self


def apply_manual_version_upload(
    lineage: ManualVersionLineage | None,
    declaration: ManualUploadDeclaration,
    *,
    generated_manual_id: str,
) -> ManualVersionLineage:
    manual_id = declaration.manual_id or generated_manual_id
    previous_current = lineage.current_version if lineage is not None else None
    version = ManualVersion(
        manual_id=manual_id,
        version_id=declaration.source_manual_version,
        parent_version_id=previous_current.version_id if previous_current is not None else None,
        is_current=True,
    )
    previous_versions = () if lineage is None else lineage.versions
    retired_versions = tuple(
        previous.model_copy(update={"is_current": False}) for previous in previous_versions
    )
    return ManualVersionLineage(manual_id=manual_id, versions=(*retired_versions, version))


def filter_current_units(
    units: tuple[RetrievalUnit, ...],
    *,
    current_source_manual_version: str,
) -> tuple[RetrievalUnit, ...]:
    return tuple(
        unit
        for unit in units
        if unit.versions.source_manual_version == current_source_manual_version
        and not unit.superseded
    )


def mark_units_superseded(units: tuple[RetrievalUnit, ...]) -> tuple[RetrievalUnit, ...]:
    return tuple(unit.model_copy(update={"superseded": True}) for unit in units)
