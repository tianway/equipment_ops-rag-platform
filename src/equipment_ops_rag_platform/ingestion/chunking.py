from pydantic import BaseModel

from equipment_ops_rag_platform.domain import RetrievalUnit, SourceMetadata, UnitType, VersionTriple


class ChunkedSection(BaseModel):
    parent: RetrievalUnit
    children: tuple[RetrievalUnit, ...]


def chunk_prose_section(
    *,
    tenant_id: str,
    manual_id: str,
    section_id: str,
    text: str,
    source: SourceMetadata,
    versions: VersionTriple,
    max_chunk_chars: int = 800,
) -> ChunkedSection:
    normalized_text = " ".join(text.split())
    parent = RetrievalUnit(
        unit_id=section_id,
        tenant_id=tenant_id,
        manual_id=manual_id,
        unit_type=UnitType.prose,
        text=normalized_text,
        source=source,
        versions=versions,
        metadata={"granularity": "parent"},
    )
    children = tuple(
        RetrievalUnit(
            unit_id=f"{section_id}:chunk:{index}",
            tenant_id=tenant_id,
            manual_id=manual_id,
            unit_type=UnitType.prose,
            text=chunk,
            source=source,
            versions=versions,
            parent_unit_id=section_id,
            metadata={"granularity": "child"},
        )
        for index, chunk in enumerate(_split_text(normalized_text, max_chunk_chars), start=1)
    )
    return ChunkedSection(parent=parent, children=children)


def _split_text(text: str, max_chars: int) -> tuple[str, ...]:
    if max_chars <= 0:
        raise ValueError("max_chunk_chars must be positive")
    words = text.split()
    chunks: list[str] = []
    current: list[str] = []
    current_length = 0
    for word in words:
        separator_length = 1 if current else 0
        if current and current_length + separator_length + len(word) > max_chars:
            chunks.append(" ".join(current))
            current = [word]
            current_length = len(word)
            continue
        current.append(word)
        current_length += separator_length + len(word)
    if current:
        chunks.append(" ".join(current))
    return tuple(chunks) if chunks else ("",)
