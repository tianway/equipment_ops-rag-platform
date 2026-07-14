import hashlib
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel

from equipment_ops_rag_platform.ingestion.mineru import MinerUParseResult
from equipment_ops_rag_platform.model_serving.ports import VisionParser
from equipment_ops_rag_platform.model_serving.types import ParsedVisualPage
from equipment_ops_rag_platform.observability.metrics import record_ingestion_component


class ParseCacheKey(BaseModel, frozen=True):
    input_fingerprint: str
    parser_version: str
    model_version: str


class MinerUParseCacheKey(BaseModel, frozen=True):
    content_hash: str
    mineru_version: str
    model_version: str
    backend: str
    method: str
    config_fingerprint: str


class ParseCacheBackend(Protocol):
    def get_visual_page(self, key: ParseCacheKey) -> ParsedVisualPage | None:
        """Return a cached vision parse artifact when available."""

    def put_visual_page(self, key: ParseCacheKey, page: ParsedVisualPage) -> None:
        """Store a vision parse artifact for later reuse."""

    def get_mineru_result(self, key: MinerUParseCacheKey) -> MinerUParseResult | None:
        """Return a cached raw MinerU content list when available."""

    def put_mineru_result(self, key: MinerUParseCacheKey, result: MinerUParseResult) -> None:
        """Atomically store a raw MinerU content list."""


class InMemoryParseCache:
    def __init__(self) -> None:
        self._visual_pages: dict[ParseCacheKey, ParsedVisualPage] = {}
        self._mineru_results: dict[MinerUParseCacheKey, MinerUParseResult] = {}

    def get_visual_page(self, key: ParseCacheKey) -> ParsedVisualPage | None:
        return self._visual_pages.get(key)

    def put_visual_page(self, key: ParseCacheKey, page: ParsedVisualPage) -> None:
        self._visual_pages[key] = page

    def get_mineru_result(self, key: MinerUParseCacheKey) -> MinerUParseResult | None:
        return self._mineru_results.get(key)

    def put_mineru_result(self, key: MinerUParseCacheKey, result: MinerUParseResult) -> None:
        self._mineru_results[key] = result


class FileSystemParseCache:
    def __init__(self, root: Path) -> None:
        self._visual_root = root / "visual_pages"
        self._mineru_root = root / "mineru_documents"
        self._visual_root.mkdir(parents=True, exist_ok=True)
        self._mineru_root.mkdir(parents=True, exist_ok=True)

    def get_visual_page(self, key: ParseCacheKey) -> ParsedVisualPage | None:
        path = self._path_for_key(key)
        if not path.exists():
            return None
        return ParsedVisualPage.model_validate_json(path.read_text(encoding="utf-8"))

    def put_visual_page(self, key: ParseCacheKey, page: ParsedVisualPage) -> None:
        path = self._path_for_key(key)
        tmp_path = path.with_suffix(".tmp")
        tmp_path.write_text(page.model_dump_json(), encoding="utf-8")
        tmp_path.replace(path)

    def get_mineru_result(self, key: MinerUParseCacheKey) -> MinerUParseResult | None:
        path = self._mineru_path_for_key(key)
        if not path.exists():
            return None
        return MinerUParseResult.model_validate_json(path.read_text(encoding="utf-8"))

    def put_mineru_result(self, key: MinerUParseCacheKey, result: MinerUParseResult) -> None:
        path = self._mineru_path_for_key(key)
        tmp_path = path.with_suffix(".tmp")
        tmp_path.write_text(result.model_dump_json(), encoding="utf-8")
        tmp_path.replace(path)

    def _path_for_key(self, key: ParseCacheKey) -> Path:
        return self._visual_root / f"{parse_cache_key_digest(key)}.json"

    def _mineru_path_for_key(self, key: MinerUParseCacheKey) -> Path:
        return self._mineru_root / f"{mineru_cache_key_digest(key)}.json"


class CachedVisionParser:
    def __init__(
        self,
        parser: VisionParser,
        cache: ParseCacheBackend,
        *,
        parser_version: str,
        model_version: str,
    ) -> None:
        self._parser = parser
        self._cache = cache
        self._parser_version = parser_version
        self._model_version = model_version

    async def parse_page_image(
        self,
        image: bytes,
        *,
        mime_type: str,
        page_number: int,
    ) -> ParsedVisualPage:
        key = ParseCacheKey(
            input_fingerprint=rendered_page_image_fingerprint(image, mime_type=mime_type),
            parser_version=self._parser_version,
            model_version=self._model_version,
        )
        cached = self._cache.get_visual_page(key)
        if cached is not None:
            record_ingestion_component(component="vision_cache", result="hit")
            return cached
        record_ingestion_component(component="vision_cache", result="miss")

        try:
            parsed = await self._parser.parse_page_image(
                image,
                mime_type=mime_type,
                page_number=page_number,
            )
        except Exception:
            record_ingestion_component(component="qwen_vl", result="failed")
            raise
        record_ingestion_component(component="qwen_vl", result="succeeded")
        self._cache.put_visual_page(key, parsed)
        return parsed


def rendered_page_image_fingerprint(image: bytes, *, mime_type: str) -> str:
    digest = hashlib.sha256(image).hexdigest()
    return f"rendered-page-image:v1:{mime_type}:{digest}"


def parse_cache_key_digest(key: ParseCacheKey) -> str:
    return hashlib.sha256(key.model_dump_json().encode("utf-8")).hexdigest()


def mineru_cache_key_digest(key: MinerUParseCacheKey) -> str:
    return hashlib.sha256(key.model_dump_json().encode("utf-8")).hexdigest()
