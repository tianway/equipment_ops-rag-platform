import json
from pathlib import Path

from equipment_ops_rag_platform.ingestion.quality_dataset import (
    ExpectedParserTier,
    ParseQualityPageClass,
    load_parse_quality_annotations,
)

DATASET_PATH = (
    Path(__file__).parent / "fixtures" / "parse_quality" / "manual_page_annotations.json"
)


def test_parse_quality_dataset_is_sized_for_manual_calibration() -> None:
    annotations = load_parse_quality_annotations(DATASET_PATH)

    assert 20 <= len(annotations) <= 50


def test_parse_quality_dataset_covers_required_source_and_page_spectrum() -> None:
    annotations = load_parse_quality_annotations(DATASET_PATH)
    vendors = {annotation.source.vendor for annotation in annotations}
    languages = {annotation.source.language for annotation in annotations}
    page_classes = {annotation.page_class for annotation in annotations}
    zh_pages = sum(annotation.source.language == "zh-CN" for annotation in annotations)
    assert vendors == {"Siemens", "博能"}
    assert languages == {"zh-CN"}
    assert zh_pages == 47
    assert {
        ParseQualityPageClass.clean_text,
        ParseQualityPageClass.procedure_text,
        ParseQualityPageClass.parameter_table,
        ParseQualityPageClass.fault_code_table,
        ParseQualityPageClass.troubleshooting_text,
        ParseQualityPageClass.complex_table,
    } <= page_classes


def test_parse_quality_dataset_marks_fault_tables_for_conservative_upgrade() -> None:
    annotations = load_parse_quality_annotations(DATASET_PATH)
    fault_pages = [annotation for annotation in annotations if annotation.fault_table_present]

    assert fault_pages
    assert all(page.expected_tier is ExpectedParserTier.vision for page in fault_pages)
    assert all(
        any(table.table_type == "fault_code" for table in page.expected_tables)
        for page in fault_pages
    )
    fault_tables = [
        table
        for page in fault_pages
        for table in page.expected_tables
        if table.table_type == "fault_code"
    ]
    code_markers = ("code", "代码", "故障", "报警")
    assert all(
        any(any(marker in column for marker in code_markers) for column in table.required_columns)
        for table in fault_tables
    )
    content_columns = {
        "alarm",
        "cause",
        "description",
        "fault",
        "fault_name",
        "action",
        "what_to_do",
        "corrective_action",
        "possible_solutions",
        "原因",
        "处理",
        "解决对策",
        "应对措施",
        "故障名称",
        "子码含义",
    }
    assert all(
        any(column in content_columns for column in table.required_columns)
        for table in fault_tables
    )


def test_parse_quality_dataset_contains_cross_page_table_groups() -> None:
    annotations = load_parse_quality_annotations(DATASET_PATH)
    groups = {
        table.cross_page_group
        for annotation in annotations
        for table in annotation.expected_tables
        if table.cross_page_group
    }

    assert {"boneng_fault_codes", "siemens_fault_codes"} <= groups


def test_parse_quality_dataset_materializes_source_block_and_bbox_gold() -> None:
    annotations = load_parse_quality_annotations(DATASET_PATH)

    assert len(annotations) == 47
    assert all(item.expected_source_page == item.source.pdf_page for item in annotations)
    assert all(item.expected_block_types for item in annotations)
    assert all(item.expected_text_anchors for item in annotations)
    assert all(item.requires_bounding_box for item in annotations)
    assert all(item.expected_page_disposition == "accepted" for item in annotations)
    assert all(len(item.source.source_sha256) == 64 for item in annotations)
    assert all(item.source.page_bbox[2] > 0 for item in annotations)


def test_public_chinese_manual_manifest_is_hash_pinned_and_not_redistributed() -> None:
    path = DATASET_PATH.with_name("public_manual_sources.json")
    sources = json.loads(path.read_text(encoding="utf-8"))
    annotation_urls = {
        str(item.source.url) for item in load_parse_quality_annotations(DATASET_PATH)
    }

    assert len(sources) == 2
    assert all(source["language"] == "zh-CN" for source in sources)
    assert all(len(source["sha256"]) == 64 for source in sources)
    assert all(source["url"] in annotation_urls for source in sources)
    assert all("do_not_commit_pdf" in source["redistribution"] for source in sources)
