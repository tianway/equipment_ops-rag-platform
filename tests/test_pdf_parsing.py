import pymupdf
import pytest

from equipment_ops_rag_platform.ingestion.pdf_parsing import PdfDocumentParser
from equipment_ops_rag_platform.model_serving.types import ParsedVisualPage


@pytest.mark.anyio
async def test_pdf_document_parser_extracts_text_tables_and_page_signals() -> None:
    parser = PdfDocumentParser()

    parsed = await parser.parse(
        {
            "content": _text_table_pdf(),
            "filename": "manual.pdf",
            "content_hash": "abc123",
        }
    )

    assert "E01 over current alarm" in parsed.text
    assert parsed.page_signals.has_text_layer is True
    assert parsed.page_signals.vector_line_count > 0
    assert parsed.product_quality.table_structure_valid is True
    assert any(table.headers[:2] == ("fault code", "symptom") for table in parsed.tables)


@pytest.mark.anyio
async def test_pdf_document_parser_uses_qwen_vision_fallback_for_no_text_pages() -> None:
    vision = FakeVisionParser()
    parser = PdfDocumentParser(vision_parser=vision)

    parsed = await parser.parse(
        {
            "content": _blank_pdf(),
            "filename": "scan.pdf",
            "content_hash": "scan123",
        }
    )

    assert vision.calls == [(1, "image/png")]
    assert "视觉提取的故障码表" in parsed.text
    assert parsed.visual_pages[0].parser_version == "qwen-vl-ocr"
    assert any(table.rows == (("E02", "传感器异常"),) for table in parsed.tables)


@pytest.mark.anyio
async def test_pdf_document_parser_degrades_when_vision_is_unavailable() -> None:
    parsed = await PdfDocumentParser().parse(
        {
            "content": _blank_pdf(),
            "filename": "scan.pdf",
            "content_hash": "scan123",
        }
    )

    assert parsed.text == ""
    assert parsed.page_signals.has_text_layer is False
    assert parsed.visual_pages == ()


class FakeVisionParser:
    def __init__(self) -> None:
        self.calls: list[tuple[int, str]] = []

    async def parse_page_image(
        self,
        image: bytes,
        *,
        mime_type: str,
        page_number: int,
    ) -> ParsedVisualPage:
        assert image.startswith(b"\x89PNG")
        self.calls.append((page_number, mime_type))
        return ParsedVisualPage(
            page_number=page_number,
            text="视觉提取的故障码表",
            tables=[
                {
                    "headers": ["故障码", "现象"],
                    "rows": [["E02", "传感器异常"]],
                }
            ],
            parser_version="qwen-vl-ocr",
        )


def _blank_pdf() -> bytes:
    document = pymupdf.open()
    document.new_page(width=300, height=200)
    return document.tobytes()


def _text_table_pdf() -> bytes:
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((50, 50), "E01 over current alarm, check load and reset.", fontsize=12)

    x_positions = [50, 140, 290, 430]
    y_positions = [100, 130, 160]
    for x in x_positions:
        page.draw_line((x, y_positions[0]), (x, y_positions[-1]))
    for y in y_positions:
        page.draw_line((x_positions[0], y), (x_positions[-1], y))

    cells = [
        ("fault code", "symptom", "resolution"),
        ("E01", "over current", "check load"),
    ]
    for row_index, row in enumerate(cells):
        y = y_positions[row_index] + 20
        for col_index, value in enumerate(row):
            page.insert_text((x_positions[col_index] + 5, y), value, fontsize=10)

    return document.tobytes()
