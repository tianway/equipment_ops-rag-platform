from equipment_ops_rag_platform.ingestion.normalization import (
    MinerUContentListAdapter,
    NormalizedBlockType,
    PageDisposition,
    ParseQualityStatus,
)


def test_adapter_converts_page_index_once_and_maintains_heading_stack() -> None:
    adapter = _adapter()
    content = (
        {"type": "text", "text": "故障诊断", "text_level": 1, "bbox": [1, 2, 3, 4], "page_idx": 0},
        {"type": "text", "text": "过流报警", "text_level": 2, "bbox": [1, 5, 3, 8], "page_idx": 0},
        {"type": "text", "text": "检查负载。", "bbox": [1, 9, 3, 12], "page_idx": 1},
    )

    document = adapter.normalize(content, total_pages=2)

    assert [block.page_number for block in document.blocks] == [1, 1, 2]
    assert document.blocks[2].section_path == ("故障诊断", "过流报警")
    assert document.blocks[0].block_type is NormalizedBlockType.title


def test_adapter_preserves_table_image_equation_metadata_and_stable_ids() -> None:
    adapter = _adapter()
    content = (
        {
            "type": "table",
            "table_body": "<table><tr><td>E01</td></tr></table>",
            "table_caption": ["故障表"],
            "bbox": [10, 20, 30, 40],
            "page_idx": 0,
        },
        {"type": "image", "image_caption": ["接线图"], "bbox": [1, 2, 3, 4], "page_idx": 0},
        {"type": "equation", "text": "U=RI", "bbox": [4, 5, 6, 7], "page_idx": 0},
    )

    first = adapter.normalize(content, total_pages=1)
    second = adapter.normalize(content, total_pages=1)

    assert first.blocks[0].table_html is not None
    assert first.blocks[0].caption == ("故障表",)
    assert first.blocks[0].table_id == first.blocks[0].block_id
    assert first.blocks[1].caption == ("接线图",)
    assert first.blocks[2].text == "U=RI"
    assert [block.block_id for block in first.blocks] == [
        block.block_id for block in second.blocks
    ]


def test_adapter_records_unknown_and_invalid_blocks_without_silent_drop() -> None:
    document = _adapter().normalize(
        (
            {"type": "mystery", "bbox": [1, 2, 3, 4], "page_idx": 0},
            {"type": "table", "table_body": "", "bbox": None, "page_idx": 0},
        ),
        total_pages=2,
    )

    assert [issue.code for issue in document.parse_issues] == [
        "unknown_block_type",
        "invalid_or_missing_bbox",
        "empty_table_body",
    ]
    assert document.blocks[0].quality_status is ParseQualityStatus.isolated
    assert document.pages[1].disposition is PageDisposition.blank
    assert document.pages[1].reason_code == "no_content_blocks"


def test_adapter_isolates_metadata_only_image_explicitly() -> None:
    document = _adapter().normalize(
        ({"type": "image", "bbox": [1, 2, 3, 4], "page_idx": 0},),
        total_pages=1,
    )

    assert document.blocks[0].quality_status is ParseQualityStatus.isolated


def test_adapter_marks_garbage_and_collapsed_text_for_visual_repair() -> None:
    document = _adapter().normalize(
        (
            {"type": "text", "text": "\ufffd" * 20, "bbox": [1, 2, 3, 4], "page_idx": 0},
            {"type": "text", "text": "故" * 500, "bbox": [1, 2, 3, 4], "page_idx": 1},
        ),
        total_pages=2,
    )

    assert [issue.code for issue in document.parse_issues] == [
        "garbage_text",
        "layout_collapsed",
    ]
    assert [page.disposition for page in document.pages] == ["isolated", "isolated"]


def _adapter() -> MinerUContentListAdapter:
    return MinerUContentListAdapter(
        parser_version="3.4.4",
        config_fingerprint="config-v1",
    )
