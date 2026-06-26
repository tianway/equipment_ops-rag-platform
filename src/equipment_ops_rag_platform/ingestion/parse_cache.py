import hashlib
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel

from equipment_ops_rag_platform.model_serving.ports import VisionParser
from equipment_ops_rag_platform.model_serving.types import ParsedVisualPage


class ParseCacheKey(BaseModel, frozen=True):
    input_fingerprint: str
    parser_version: str
    model_version: str


class ParseCacheBackend(Protocol):
    def get_visual_page(self, key: ParseCacheKey) -> ParsedVisualPage | None:
        """Return a cached vision parse artifact when available."""

    def put_visual_page(self, key: ParseCacheKey, page: ParsedVisualPage) -> None:
        """Store a vision parse artifact for later reuse."""


class InMemoryParseCache:
    def __init__(self) -> None:
        self._visual_pages: dict[ParseCacheKey, ParsedVisualPage] = {}

    def get_visual_page(self, key: ParseCacheKey) -> ParsedVisualPage | None:
        return self._visual_pages.get(key)

    def put_visual_page(self, key: ParseCacheKey, page: ParsedVisualPage) -> None:
        self._visual_pages[key] = page


class FileSystemParseCache:
    def __init__(self, root: Path) -> None:
        self._visual_root = root / "visual_pages"
        self._visual_root.mkdir(parents=True, exist_ok=True)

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

    def _path_for_key(self, key: ParseCacheKey) -> Path:
        return self._visual_root / f"{parse_cache_key_digest(key)}.json"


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
            return cached

        parsed = await self._parser.parse_page_image(
            image,
            mime_type=mime_type,
            page_number=page_number,
        )
        self._cache.put_visual_page(key, parsed)
        return parsed


def rendered_page_image_fingerprint(image: bytes, *, mime_type: str) -> str:
    digest = hashlib.sha256(image).hexdigest()
    return f"rendered-page-image:v1:{mime_type}:{digest}"


def parse_cache_key_digest(key: ParseCacheKey) -> str:
    return hashlib.sha256(key.model_dump_json().encode("utf-8")).hexdigest()
