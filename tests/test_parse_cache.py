from pathlib import Path

import pytest

from equipment_ops_rag_platform.ingestion.mineru import MinerUParseResult
from equipment_ops_rag_platform.ingestion.parse_cache import (
    CachedVisionParser,
    FileSystemParseCache,
    InMemoryParseCache,
    MinerUParseCacheKey,
    ParseCacheKey,
    rendered_page_image_fingerprint,
)
from equipment_ops_rag_platform.model_serving.types import ParsedVisualPage


@pytest.mark.anyio
async def test_cached_vision_parser_reuses_visual_parse_for_same_fingerprint() -> None:
    parser = CountingVisionParser()
    cache = InMemoryParseCache()
    cached_parser = CachedVisionParser(
        parser,
        cache,
        parser_version="parser-v1",
        model_version="qwen3.7-plus",
    )

    first = await cached_parser.parse_page_image(b"image", mime_type="image/png", page_number=3)
    second = await cached_parser.parse_page_image(b"image", mime_type="image/png", page_number=3)

    assert first == second
    assert parser.calls == 1


@pytest.mark.anyio
async def test_cached_vision_parser_separates_model_versions() -> None:
    parser = CountingVisionParser()
    cache = InMemoryParseCache()

    await CachedVisionParser(
        parser,
        cache,
        parser_version="parser-v1",
        model_version="qwen3-vl-plus",
    ).parse_page_image(b"image", mime_type="image/png", page_number=3)
    await CachedVisionParser(
        parser,
        cache,
        parser_version="parser-v1",
        model_version="qwen3.7-plus",
    ).parse_page_image(b"image", mime_type="image/png", page_number=3)

    assert parser.calls == 2


@pytest.mark.anyio
async def test_cached_vision_parser_separates_prompt_schema_and_render_versions() -> None:
    parser = CountingVisionParser()
    cache = InMemoryParseCache()

    await CachedVisionParser(
        parser,
        cache,
        parser_version="prompt-v1:schema-v1:dpi-180",
        model_version="qwen-vl-ocr",
    ).parse_page_image(b"image", mime_type="image/png", page_number=3)
    await CachedVisionParser(
        parser,
        cache,
        parser_version="prompt-v2:schema-v1:dpi-180",
        model_version="qwen-vl-ocr",
    ).parse_page_image(b"image", mime_type="image/png", page_number=3)

    assert parser.calls == 2


def test_rendered_page_image_fingerprint_depends_on_image_bytes_and_mime_type() -> None:
    fingerprint = rendered_page_image_fingerprint(b"page-image", mime_type="image/png")

    assert fingerprint.startswith("rendered-page-image:v1:image/png:")
    assert fingerprint != rendered_page_image_fingerprint(b"other-image", mime_type="image/png")
    assert fingerprint != rendered_page_image_fingerprint(b"page-image", mime_type="image/jpeg")


def test_file_system_parse_cache_round_trips_visual_page(tmp_path: Path) -> None:
    cache = FileSystemParseCache(tmp_path)
    key = ParseCacheKey(
        input_fingerprint="rendered-page-image:v1:image/png:abc",
        parser_version="parser-v1",
        model_version="qwen3.7-plus",
    )
    page = ParsedVisualPage(
        page_number=5,
        text="故障代码表",
        tables=[{"type": "fault_code", "rows": [{"code": "E01"}]}],
        parser_version="qwen3.7-plus",
    )

    cache.put_visual_page(key, page)

    assert cache.get_visual_page(key) == page
    assert FileSystemParseCache(tmp_path).get_visual_page(key) == page


def test_file_system_parse_cache_versions_mineru_document_artifacts(tmp_path: Path) -> None:
    cache = FileSystemParseCache(tmp_path)
    key = MinerUParseCacheKey(
        content_hash="a" * 64,
        mineru_version="3.4.4",
        model_version="model-revision-1",
        backend="pipeline",
        method="auto",
        config_fingerprint="config-v1",
    )
    result = MinerUParseResult(
        version="3.4.4",
        backend="pipeline",
        content_list=({"type": "text", "text": "复位", "page_idx": 0},),
    )

    cache.put_mineru_result(key, result)

    assert FileSystemParseCache(tmp_path).get_mineru_result(key) == result
    changed = key.model_copy(update={"config_fingerprint": "config-v2"})
    assert cache.get_mineru_result(changed) is None


class CountingVisionParser:
    def __init__(self) -> None:
        self.calls = 0

    async def parse_page_image(
        self,
        image: bytes,
        *,
        mime_type: str,
        page_number: int,
    ) -> ParsedVisualPage:
        self.calls += 1
        return ParsedVisualPage(
            page_number=page_number,
            text=f"parsed-{self.calls}",
            tables=[],
            parser_version="qwen3.7-plus",
        )
