
import pymupdf
import pytest

from equipment_ops_rag_platform.ingestion.mineru import MinerUParseResult
from equipment_ops_rag_platform.ingestion.mineru_parser import MinerUDocumentParser
from equipment_ops_rag_platform.ingestion.parse_cache import InMemoryParseCache
from equipment_ops_rag_platform.ingestion.vision_repair import MinerUVisionRepairer
from equipment_ops_rag_platform.model_serving.types import ParsedVisualPage


class FakeMinerUClient:
    def __init__(self, content_list: tuple[dict[str, object], ...]) -> None:
        self.content_list = content_list
        self.calls: list[tuple[bytes, str]] = []

    def parse_pdf(self, content: bytes, *, filename: str) -> MinerUParseResult:
        self.calls.append((content, filename))
        return MinerUParseResult(
            version="3.4.4",
            backend="pipeline",
            content_list=self.content_list,
        )

    def health(self):
        raise NotImplementedError


@pytest.mark.anyio
async def test_mineru_document_parser_uses_normalized_blocks_not_markdown_root_text() -> None:
    client = FakeMinerUClient(
        (
            {
                "type": "text",
                "text": "故障诊断",
                "text_level": 1,
                "bbox": [1, 2, 3, 4],
                "page_idx": 0,
            },
            {
                "type": "text",
                "text": "检查负载并复位。",
                "bbox": [1, 5, 3, 8],
                "page_idx": 1,
            },
        )
    )
    parser = MinerUDocumentParser(
        client=client,
        parser_version="3.4.4",
        config_fingerprint="config-v1",
    )
    pdf = _pdf(2)

    parsed = await parser.parse({"content": pdf, "filename": "manual.pdf"})

    assert parsed.text == ""
    assert parsed.normalized_document is not None
    assert [block.page_number for block in parsed.normalized_document.blocks] == [1, 2]
    assert client.calls == [(pdf, "manual.pdf")]


@pytest.mark.anyio
async def test_mineru_document_parser_converts_table_html_with_precise_source() -> None:
    parser = MinerUDocumentParser(
        client=FakeMinerUClient(
            (
                {
                    "type": "table",
                    "table_body": (
                        "<table><tr><th>故障码</th><th>处理</th></tr>"
                        "<tr><td>E01</td><td>检查负载</td></tr></table>"
                    ),
                    "table_caption": ["故障表"],
                    "bbox": [10, 20, 30, 40],
                    "page_idx": 1,
                },
            )
        ),
        parser_version="3.4.4",
        config_fingerprint="config-v1",
    )

    parsed = await parser.parse({"content": _pdf(2), "filename": "manual.pdf"})

    assert len(parsed.tables) == 1
    table = parsed.tables[0]
    assert table.headers == ("故障码", "处理")
    assert table.rows == (("E01", "检查负载"),)
    assert table.page_numbers == (2,)
    assert table.bounding_boxes == ((10.0, 20.0, 30.0, 40.0),)
    assert table.source_block_ids


@pytest.mark.anyio
async def test_mineru_document_parser_reuses_raw_cache_but_renormalizes() -> None:
    client = FakeMinerUClient(
        ({"type": "text", "text": "复位报警", "bbox": [1, 2, 3, 4], "page_idx": 0},)
    )
    cache = InMemoryParseCache()
    parser = MinerUDocumentParser(
        client=client,
        parser_version="3.4.4",
        config_fingerprint="config-v1",
        parse_cache=cache,
    )
    payload = {"content": _pdf(1), "filename": "manual.pdf", "content_hash": "a" * 64}

    first = await parser.parse(payload)
    second = await parser.parse(payload)

    assert len(client.calls) == 1
    assert first.normalized_document is not second.normalized_document
    assert first.normalized_document == second.normalized_document


@pytest.mark.anyio
async def test_mineru_normal_page_does_not_call_vision() -> None:
    vision = TextVisionParser()
    parser = MinerUDocumentParser(
        client=FakeMinerUClient(
            ({"type": "text", "text": "正常内容", "bbox": [1, 2, 3, 4], "page_idx": 0},)
        ),
        parser_version="3.4.4",
        config_fingerprint="config-v1",
        vision_repairer=MinerUVisionRepairer(vision),
    )

    await parser.parse({"content": _pdf(1), "filename": "manual.pdf"})

    assert vision.calls == []


@pytest.mark.anyio
async def test_mineru_missing_page_blocks_uses_page_vision_replacement() -> None:
    vision = TextVisionParser()
    parser = MinerUDocumentParser(
        client=FakeMinerUClient(()),
        parser_version="3.4.4",
        config_fingerprint="config-v1",
        vision_repairer=MinerUVisionRepairer(vision),
    )

    parsed = await parser.parse({"content": _pdf_with_text(), "filename": "manual.pdf"})

    assert vision.calls == [1]
    assert parsed.normalized_document is not None
    assert parsed.normalized_document.pages[0].disposition == "accepted"
    assert parsed.normalized_document.blocks[0].parser_backend == "qwen-vl"


class TextVisionParser:
    def __init__(self) -> None:
        self.calls: list[int] = []

    async def parse_page_image(
        self,
        image: bytes,
        *,
        mime_type: str,
        page_number: int,
    ) -> ParsedVisualPage:
        del image, mime_type
        self.calls.append(page_number)
        return ParsedVisualPage(
            page_number=page_number,
            text="视觉恢复内容",
            parser_version="qwen-vl-test",
        )


def _pdf(page_count: int) -> bytes:
    document = pymupdf.open()
    for _ in range(page_count):
        document.new_page()
    return document.tobytes()


def _pdf_with_text() -> bytes:
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "source text")
    return document.tobytes()
