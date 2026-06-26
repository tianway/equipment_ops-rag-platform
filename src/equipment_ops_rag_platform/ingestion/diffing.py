import hashlib
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from equipment_ops_rag_platform.domain import RetrievalUnit, UnitType


class DiffAction(StrEnum):
    add = "add"
    reuse = "reuse"
    reembed = "reembed"
    supersede = "supersede"


class UnitIdentity(BaseModel):
    model_config = ConfigDict(frozen=True)

    track: str
    key: str


class UnitDiffItem(BaseModel):
    action: DiffAction
    unit: RetrievalUnit
    previous_unit_id: str | None = None
    identity: UnitIdentity


class UnitDiffPlan(BaseModel):
    add: tuple[UnitDiffItem, ...] = Field(default_factory=tuple)
    reuse: tuple[UnitDiffItem, ...] = Field(default_factory=tuple)
    reembed: tuple[UnitDiffItem, ...] = Field(default_factory=tuple)
    supersede: tuple[UnitDiffItem, ...] = Field(default_factory=tuple)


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
    previous_by_identity = {_identity_for(unit): unit for unit in previous_units}
    current_by_identity = {_identity_for(unit): unit for unit in current_units}

    add: list[UnitDiffItem] = []
    reuse: list[UnitDiffItem] = []
    reembed: list[UnitDiffItem] = []
    supersede: list[UnitDiffItem] = []

    for identity, current in current_by_identity.items():
        previous = previous_by_identity.get(identity)
        if previous is None:
            add.append(UnitDiffItem(action=DiffAction.add, unit=current, identity=identity))
            continue
        item = UnitDiffItem(
            action=DiffAction.reuse,
            unit=current,
            previous_unit_id=previous.unit_id,
            identity=identity,
        )
        if previous.versions.embedding_model_id == current_embedding_model_id:
            reuse.append(item)
        else:
            reembed.append(item.model_copy(update={"action": DiffAction.reembed}))

    for identity, previous in previous_by_identity.items():
        if identity not in current_by_identity:
            supersede.append(
                UnitDiffItem(
                    action=DiffAction.supersede,
                    unit=previous.model_copy(update={"superseded": True}),
                    previous_unit_id=previous.unit_id,
                    identity=identity,
                )
            )

    return UnitDiffPlan(
        add=tuple(add),
        reuse=tuple(reuse),
        reembed=tuple(reembed),
        supersede=tuple(supersede),
    )


def _identity_for(unit: RetrievalUnit) -> UnitIdentity:
    if unit.unit_type is UnitType.fault_code and unit.fault_code is not None:
        return UnitIdentity(track="fault_code", key=unit.fault_code.code.upper())
    return UnitIdentity(track="content", key=content_hash(unit.text))
