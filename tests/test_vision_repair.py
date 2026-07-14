import pymupdf
import pytest

from equipment_ops_rag_platform.ingestion.normalization import MinerUContentListAdapter
from equipment_ops_rag_platform.ingestion.tables import parse_mineru_table_block
from equipment_ops_rag_platform.ingestion.vision_repair import MinerUVisionRepairer
from equipment_ops_rag_platform.model_serving.types import ParsedVisualPage


@pytest.mark.anyio
async def test_visual_repair_replaces_only_failed_table_region_and_keeps_source() -> None:
    document = _adapter().normalize(
        (
            {
                "type": "table",
                "table_body": "",
                "bbox": [10, 20, 110, 120],
                "page_idx": 0,
            },
        ),
        total_pages=1,
    )
    parser = RecordingVisionParser()

    result = await MinerUVisionRepairer(parser).repair(_pdf(), document)

    assert result.call_count == 1
    assert parser.image_sizes[0][0] < 500
    assert parser.image_sizes[0][1] < 500
    replacement = result.document.blocks[0]
    assert replacement.block_id == document.blocks[0].block_id
    assert replacement.page_number == 1
    assert replacement.bbox == document.blocks[0].bbox
    assert replacement.parser_backend == "qwen-vl"
    assert replacement.parser_version == "qwen-vl-test"
    assert parse_mineru_table_block(replacement).table is not None
    assert [issue.code for issue in result.document.parse_issues] == [
        "visual_replaced_block"
    ]


@pytest.mark.anyio
async def test_visual_repair_fails_explicitly_when_network_fallback_is_disabled() -> None:
    document = _adapter().normalize(
        (
            {
                "type": "table",
                "table_body": "",
                "bbox": [10, 20, 110, 120],
                "page_idx": 0,
            },
        ),
        total_pages=1,
    )

    result = await MinerUVisionRepairer(None, enabled=False).repair(_pdf(), document)

    assert result.call_count == 0
    assert result.document.blocks[0] == document.blocks[0]
    assert result.document.parse_issues[-1].code == "vision_unavailable"


@pytest.mark.anyio
async def test_visual_repair_propagates_provider_unavailability_without_partial_replacement(
) -> None:
    document = _adapter().normalize(
        (
            {
                "type": "table",
                "table_body": "",
                "bbox": [10, 20, 110, 120],
                "page_idx": 0,
            },
        ),
        total_pages=1,
    )

    with pytest.raises(ConnectionError, match="qwen unavailable"):
        await MinerUVisionRepairer(UnavailableVisionParser()).repair(_pdf(), document)

    assert document.blocks[0].table_html is None


@pytest.mark.anyio
async def test_visual_repair_stops_before_calling_provider_when_limit_is_exceeded() -> None:
    document = _adapter().normalize(
        (
            {"type": "mystery", "bbox": [1, 2, 3, 4], "page_idx": 0},
            {"type": "mystery", "bbox": [1, 2, 3, 4], "page_idx": 1},
        ),
        total_pages=2,
    )
    parser = RecordingVisionParser()

    result = await MinerUVisionRepairer(parser, max_pages=1, max_calls=1).repair(
        _pdf(page_count=2), document
    )

    assert result.call_count == 0
    assert parser.image_sizes == []
    assert result.document.parse_issues[-1].code == "visual_repair_limit_exceeded"


class RecordingVisionParser:
    def __init__(self) -> None:
        self.image_sizes: list[tuple[int, int]] = []

    async def parse_page_image(
        self,
        image: bytes,
        *,
        mime_type: str,
        page_number: int,
    ) -> ParsedVisualPage:
        assert mime_type == "image/png"
        pixmap = pymupdf.Pixmap(image)
        self.image_sizes.append((pixmap.width, pixmap.height))
        return ParsedVisualPage(
            page_number=page_number,
            text="",
            tables=[
                {
                    "headers": ["故障码", "处理"],
                    "rows": [["E01", "检查负载"]],
                }
            ],
            parser_version="qwen-vl-test",
        )


class UnavailableVisionParser:
    async def parse_page_image(
        self,
        image: bytes,
        *,
        mime_type: str,
        page_number: int,
    ) -> ParsedVisualPage:
        del image, mime_type, page_number
        raise ConnectionError("qwen unavailable")


def _adapter() -> MinerUContentListAdapter:
    return MinerUContentListAdapter(
        parser_version="3.4.4",
        config_fingerprint="config-v1",
    )


def _pdf(page_count: int = 1) -> bytes:
    document = pymupdf.open()
    for _ in range(page_count):
        document.new_page(width=600, height=800)
    return document.tobytes()
