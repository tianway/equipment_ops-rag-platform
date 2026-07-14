from collections import Counter, defaultdict
from collections.abc import Sequence
from enum import StrEnum

from pydantic import BaseModel, ConfigDict


class InventoryDisposition(StrEnum):
    confirmed = "confirmed"
    ambiguous = "ambiguous"
    missing_identity = "missing_identity"


class LegacyManualInventoryItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    tenant_id: str
    source_filename: str
    document_id: str | None = None
    manual_id: str | None = None
    manual_version_id: str | None = None


class InventoryFinding(BaseModel):
    model_config = ConfigDict(frozen=True)

    item: LegacyManualInventoryItem
    disposition: InventoryDisposition
    reason: str


class ManualInventoryReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    findings: tuple[InventoryFinding, ...]

    @property
    def safe_to_backfill(self) -> tuple[LegacyManualInventoryItem, ...]:
        return tuple(
            finding.item
            for finding in self.findings
            if finding.disposition is InventoryDisposition.confirmed
        )


class SnapshotCount(BaseModel):
    model_config = ConfigDict(frozen=True)

    tenant_id: str
    manual_id: str
    manual_version_id: str
    unit_type: str
    count: int


class ReconciliationDifference(BaseModel):
    model_config = ConfigDict(frozen=True)

    tenant_id: str
    manual_id: str
    manual_version_id: str
    unit_type: str
    postgres_count: int
    milvus_count: int


class ShadowRouteResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    case_id: str
    scope: str
    route: str
    retrieved_unit_ids: tuple[str, ...] = ()


class ShadowRouteDifference(BaseModel):
    model_config = ConfigDict(frozen=True)

    case_id: str
    old_scope: str
    new_scope: str
    old_route: str
    new_route: str
    old_unit_ids: tuple[str, ...]
    new_unit_ids: tuple[str, ...]


def build_inventory_report(
    items: Sequence[LegacyManualInventoryItem],
) -> ManualInventoryReport:
    names: dict[tuple[str, str], set[str]] = defaultdict(set)
    for item in items:
        if item.manual_id:
            names[(item.tenant_id, item.source_filename.casefold())].add(item.manual_id)
    findings: list[InventoryFinding] = []
    for item in items:
        if not item.document_id or not item.manual_id or not item.manual_version_id:
            findings.append(
                InventoryFinding(
                    item=item,
                    disposition=InventoryDisposition.missing_identity,
                    reason="authoritative document, manual, or version identity is missing",
                )
            )
        elif len(names[(item.tenant_id, item.source_filename.casefold())]) > 1:
            findings.append(
                InventoryFinding(
                    item=item,
                    disposition=InventoryDisposition.ambiguous,
                    reason="same tenant and source name maps to multiple manuals",
                )
            )
        else:
            findings.append(
                InventoryFinding(
                    item=item,
                    disposition=InventoryDisposition.confirmed,
                    reason="all authoritative identities are explicit",
                )
            )
    return ManualInventoryReport(findings=tuple(findings))


def build_reconciliation_report(
    postgres_counts: Sequence[SnapshotCount],
    milvus_counts: Sequence[SnapshotCount],
) -> tuple[ReconciliationDifference, ...]:
    postgres = _count_map(postgres_counts)
    milvus = _count_map(milvus_counts)
    differences: list[ReconciliationDifference] = []
    for key in sorted(set(postgres) | set(milvus)):
        if postgres[key] == milvus[key]:
            continue
        differences.append(
            ReconciliationDifference(
                tenant_id=key[0],
                manual_id=key[1],
                manual_version_id=key[2],
                unit_type=key[3],
                postgres_count=postgres[key],
                milvus_count=milvus[key],
            )
        )
    return tuple(differences)


def compare_shadow_routes(
    old_results: Sequence[ShadowRouteResult],
    new_results: Sequence[ShadowRouteResult],
) -> tuple[ShadowRouteDifference, ...]:
    old_by_case = {result.case_id: result for result in old_results}
    new_by_case = {result.case_id: result for result in new_results}
    differences: list[ShadowRouteDifference] = []
    for case_id in sorted(set(old_by_case) & set(new_by_case)):
        old = old_by_case[case_id]
        new = new_by_case[case_id]
        if old == new:
            continue
        differences.append(
            ShadowRouteDifference(
                case_id=case_id,
                old_scope=old.scope,
                new_scope=new.scope,
                old_route=old.route,
                new_route=new.route,
                old_unit_ids=old.retrieved_unit_ids,
                new_unit_ids=new.retrieved_unit_ids,
            )
        )
    return tuple(differences)


def build_cutover_environment() -> dict[str, str]:
    return {
        "EQUIPMENT_OPS_MILVUS_READ_COLLECTION": "manual_units_v2",
        "EQUIPMENT_OPS_MILVUS_WRITE_COLLECTION": "manual_units_v2",
        "EQUIPMENT_OPS_MILVUS_ALLOW_LEGACY_WRITES": "false",
    }


def build_rollback_environment() -> dict[str, str]:
    return {
        "EQUIPMENT_OPS_MILVUS_READ_COLLECTION": "manual_units",
        "EQUIPMENT_OPS_MILVUS_WRITE_COLLECTION": "manual_units_v2",
        "EQUIPMENT_OPS_MILVUS_ALLOW_LEGACY_WRITES": "false",
    }


def _count_map(counts: Sequence[SnapshotCount]) -> Counter[tuple[str, str, str, str]]:
    result: Counter[tuple[str, str, str, str]] = Counter()
    for item in counts:
        result[(item.tenant_id, item.manual_id, item.manual_version_id, item.unit_type)] += (
            item.count
        )
    return result
