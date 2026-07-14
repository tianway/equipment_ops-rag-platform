import hashlib
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from equipment_ops_rag_platform.domain import RetrievalUnit, UnitLifecycleStatus, UnitType


class DiffAction(StrEnum):
    add = "add"
    reuse_vector = "reuse_vector"
    reembed = "reembed"
    remove = "remove"


class UnitIdentity(BaseModel):
    model_config = ConfigDict(frozen=True)

    track: str
    key: str


class UnitDiffItem(BaseModel):
    action: DiffAction
    unit: RetrievalUnit
    previous_unit_pk: str | None = None
    previous_manual_version_id: str | None = None
    identity: UnitIdentity


class UnitDiffPlan(BaseModel):
    add: tuple[UnitDiffItem, ...] = Field(default_factory=tuple)
    reuse_vector: tuple[UnitDiffItem, ...] = Field(default_factory=tuple)
    reembed: tuple[UnitDiffItem, ...] = Field(default_factory=tuple)
    remove: tuple[UnitDiffItem, ...] = Field(default_factory=tuple)


def content_hash(text: str) -> str:
    normalized = " ".join(text.split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def stable_unit_id(*, manual_id: str, identity: UnitIdentity) -> str:
    digest = hashlib.sha256(f"{identity.track}:{identity.key}".encode()).hexdigest()[:16]
    return f"{manual_id}:{identity.track}:{digest}"


def diff_units(
    *,
    previous_units: tuple[RetrievalUnit, ...],
    current_units: tuple[RetrievalUnit, ...],
    current_embedding_model_id: str,
) -> UnitDiffPlan:
    previous_by_identity = _units_by_identity(previous_units)
    current_by_identity = _units_by_identity(current_units)

    add: list[UnitDiffItem] = []
    reuse_vector: list[UnitDiffItem] = []
    reembed: list[UnitDiffItem] = []
    remove: list[UnitDiffItem] = []

    for identity, current in current_by_identity.items():
        previous = previous_by_identity.get(identity)
        if previous is None:
            add.append(UnitDiffItem(action=DiffAction.add, unit=current, identity=identity))
            continue
        item = UnitDiffItem(
            action=DiffAction.reuse_vector,
            unit=current,
            previous_unit_pk=previous.unit_pk,
            previous_manual_version_id=previous.manual_version_id,
            identity=identity,
        )
        content_unchanged = previous.content_fingerprint == current.content_fingerprint
        embedding_unchanged = previous.versions.embedding_model_id == current_embedding_model_id
        if content_unchanged and embedding_unchanged:
            reuse_vector.append(item)
        else:
            reembed.append(item.model_copy(update={"action": DiffAction.reembed}))

    for identity, previous in previous_by_identity.items():
        if identity not in current_by_identity:
            remove.append(
                UnitDiffItem(
                    action=DiffAction.remove,
                    unit=previous.model_copy(
                        update={
                            "superseded": True,
                            "lifecycle_status": UnitLifecycleStatus.removed,
                        }
                    ),
                    previous_unit_pk=previous.unit_pk,
                    previous_manual_version_id=previous.manual_version_id,
                    identity=identity,
                )
            )

    return UnitDiffPlan(
        add=tuple(add),
        reuse_vector=tuple(reuse_vector),
        reembed=tuple(reembed),
        remove=tuple(remove),
    )


def _identity_for(unit: RetrievalUnit) -> UnitIdentity:
    if unit.unit_type is UnitType.fault_code and unit.fault_code is not None:
        return UnitIdentity(track="fault_code", key=unit.fault_code.code.upper().replace("_", "-"))
    return UnitIdentity(track=unit.unit_type, key=unit.logical_unit_id or unit.unit_id)


def _units_by_identity(units: tuple[RetrievalUnit, ...]) -> dict[UnitIdentity, RetrievalUnit]:
    result: dict[UnitIdentity, RetrievalUnit] = {}
    for unit in units:
        identity = _identity_for(unit)
        if identity in result:
            raise ValueError(f"duplicate logical unit identity: {identity.track}:{identity.key}")
        result[identity] = unit
    return result
