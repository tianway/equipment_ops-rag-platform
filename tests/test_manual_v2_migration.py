from equipment_ops_rag_platform.operations.manual_v2_migration import (
    InventoryDisposition,
    LegacyManualInventoryItem,
    ShadowRouteResult,
    SnapshotCount,
    build_cutover_environment,
    build_inventory_report,
    build_reconciliation_report,
    build_rollback_environment,
    compare_shadow_routes,
)


def test_inventory_only_backfills_explicit_unambiguous_identity() -> None:
    report = build_inventory_report(
        (
            _inventory("a.pdf", "manual-a", "version-a"),
            _inventory("same.pdf", "manual-a", "version-a"),
            _inventory("same.pdf", "manual-b", "version-b"),
            _inventory("missing.pdf", None, None),
        )
    )

    assert [finding.disposition for finding in report.findings] == [
        InventoryDisposition.confirmed,
        InventoryDisposition.ambiguous,
        InventoryDisposition.ambiguous,
        InventoryDisposition.missing_identity,
    ]
    assert [item.source_filename for item in report.safe_to_backfill] == ["a.pdf"]


def test_reconciliation_and_shadow_reports_explain_differences() -> None:
    postgres = (SnapshotCount(**_count(2)),)
    milvus = (SnapshotCount(**_count(1)),)

    differences = build_reconciliation_report(postgres, milvus)
    shadow = compare_shadow_routes(
        (ShadowRouteResult(case_id="case-1", scope="tenant", route="direct"),),
        (ShadowRouteResult(case_id="case-1", scope="manual", route="hybrid"),),
    )

    assert differences[0].postgres_count == 2
    assert differences[0].milvus_count == 1
    assert shadow[0].old_route == "direct"
    assert shadow[0].new_route == "hybrid"


def test_cutover_and_rollback_keep_v2_data_and_legacy_read_only() -> None:
    assert build_cutover_environment()["EQUIPMENT_OPS_MILVUS_READ_COLLECTION"] == (
        "manual_units_v2"
    )
    rollback = build_rollback_environment()
    assert rollback["EQUIPMENT_OPS_MILVUS_READ_COLLECTION"] == "manual_units"
    assert rollback["EQUIPMENT_OPS_MILVUS_WRITE_COLLECTION"] == "manual_units_v2"
    assert rollback["EQUIPMENT_OPS_MILVUS_ALLOW_LEGACY_WRITES"] == "false"


def _inventory(
    filename: str,
    manual_id: str | None,
    version_id: str | None,
) -> LegacyManualInventoryItem:
    return LegacyManualInventoryItem(
        tenant_id="tenant-1",
        source_filename=filename,
        document_id="document-1",
        manual_id=manual_id,
        manual_version_id=version_id,
    )


def _count(count: int) -> dict[str, object]:
    return {
        "tenant_id": "tenant-1",
        "manual_id": "manual-1",
        "manual_version_id": "version-1",
        "unit_type": "prose",
        "count": count,
    }
