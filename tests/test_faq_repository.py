from datetime import UTC, datetime, timedelta
from uuid import UUID

import asyncpg
import pytest

from equipment_ops_rag_platform.faq import (
    FAQMatcher,
    FAQMatchReason,
    FAQRecord,
    FAQRecordPair,
    FAQRepositoryError,
    FAQSource,
    FAQStatus,
    normalize_faq_question,
)
from equipment_ops_rag_platform.storage.postgres.faq import PostgresFAQRepository

CANONICAL_ID = UUID("00000000-0000-0000-0000-000000000001")
ALIAS_ID = UUID("00000000-0000-0000-0000-000000000002")
NOW = datetime(2026, 7, 13, tzinfo=UTC)


class FakeConnection:
    def __init__(self, row: object | None = None, error: Exception | None = None) -> None:
        self.row = row
        self.error = error
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    async def fetchrow(self, query: str, *args: object) -> object | None:
        self.calls.append((query, args))
        if self.error is not None:
            raise self.error
        return self.row


class FakeRepository:
    def __init__(
        self,
        pair: FAQRecordPair | None = None,
        error: bool = False,
    ) -> None:
        self.pair = pair
        self.error = error
        self.calls: list[tuple[str, str, str | None]] = []

    async def find_by_normalized_question(
        self,
        *,
        tenant_id: str,
        normalized_question: str,
        manual_id: str | None,
    ) -> FAQRecordPair | None:
        self.calls.append((tenant_id, normalized_question, manual_id))
        if self.error:
            raise FAQRepositoryError("unavailable")
        return self.pair


@pytest.mark.anyio
async def test_postgres_faq_repository_uses_one_tenant_scoped_self_join() -> None:
    connection = FakeConnection(_joined_row())
    repository = PostgresFAQRepository(connection)  # type: ignore[arg-type]

    pair = await repository.find_by_normalized_question(
        tenant_id="tenant-1",
        normalized_question="故障怎么复位",
        manual_id="manual-1",
    )

    assert pair is not None
    assert pair.matched.id == ALIAS_ID
    assert pair.canonical is not None
    assert pair.canonical.id == CANONICAL_ID
    assert pair.canonical.sources[0].unit_id == "manual-1:reset"
    query, args = connection.calls[0]
    assert query.count("FROM faq_entries") == 1
    assert "LEFT JOIN faq_entries" in query
    assert "matched.tenant_id = $1" in query
    assert args == ("tenant-1", "故障怎么复位", "manual-1")


@pytest.mark.anyio
async def test_postgres_faq_repository_wraps_driver_errors() -> None:
    connection = FakeConnection(error=asyncpg.CannotConnectNowError("offline"))
    repository = PostgresFAQRepository(connection)  # type: ignore[arg-type]

    with pytest.raises(FAQRepositoryError, match="query failed"):
        await repository.find_by_normalized_question(
            tenant_id="tenant-1",
            normalized_question="故障怎么复位",
            manual_id=None,
        )


@pytest.mark.anyio
async def test_faq_matcher_resolves_alias_to_canonical_answer() -> None:
    repository = FakeRepository(_pair())

    match = await FAQMatcher(repository).match(  # type: ignore[arg-type]
        tenant_id="tenant-1",
        query=" 故障怎么复位？ ",
        manual_id="manual-1",
        now=NOW,
    )

    assert match.reason is FAQMatchReason.exact_question
    assert match.matched is not None and match.matched.id == ALIAS_ID
    assert match.canonical is not None and match.canonical.id == CANONICAL_ID
    assert repository.calls == [("tenant-1", "故障怎么复位", "manual-1")]


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("pair_options", "manual_id", "expected"),
    [
        (None, "manual-1", FAQMatchReason.not_found),
        ({"canonical_status": FAQStatus.disabled}, "manual-1", FAQMatchReason.inactive),
        (
            {"canonical_status": FAQStatus.review_required},
            "manual-1",
            FAQMatchReason.inactive,
        ),
        (
            {"valid_until": NOW - timedelta(seconds=1)},
            "manual-1",
            FAQMatchReason.expired,
        ),
        ({}, None, FAQMatchReason.manual_context_required),
        ({}, "manual-2", FAQMatchReason.manual_mismatch),
        ({"canonical_tenant_id": "tenant-2"}, "manual-1", FAQMatchReason.invalid_relation),
        ({"canonical_is_alias": True}, "manual-1", FAQMatchReason.invalid_relation),
    ],
)
async def test_faq_matcher_returns_conservative_fallback_reasons(
    pair_options: dict[str, object] | None,
    manual_id: str | None,
    expected: FAQMatchReason,
) -> None:
    pair = _pair(**pair_options) if pair_options is not None else None
    match = await FAQMatcher(FakeRepository(pair)).match(  # type: ignore[arg-type]
        tenant_id="tenant-1",
        query="故障怎么复位",
        manual_id=manual_id,
        now=NOW,
    )

    assert match.reason is expected


@pytest.mark.anyio
async def test_faq_matcher_degrades_when_repository_is_unavailable() -> None:
    match = await FAQMatcher(FakeRepository(error=True)).match(  # type: ignore[arg-type]
        tenant_id="tenant-1",
        query="故障怎么复位",
        manual_id="manual-1",
    )

    assert match.reason is FAQMatchReason.storage_unavailable


def test_faq_normalization_is_deterministic_for_width_case_and_punctuation() -> None:
    assert normalize_faq_question(" Ｅ０１ 故障？ ") == "e01故障"


def _pair(
    *,
    canonical_status: FAQStatus = FAQStatus.published,
    canonical_tenant_id: str = "tenant-1",
    canonical_is_alias: bool = False,
    valid_until: datetime | None = None,
) -> FAQRecordPair:
    canonical = _record(
        record_id=CANONICAL_ID,
        tenant_id=canonical_tenant_id,
        question="故障解除后如何复位",
        canonical_faq_id=ALIAS_ID if canonical_is_alias else None,
        answer="先排除故障原因，再执行复位。",
        status=canonical_status,
        manual_id="manual-1",
        sources=(_source(),),
        valid_until=valid_until,
    )
    alias = _record(
        record_id=ALIAS_ID,
        tenant_id="tenant-1",
        question="故障怎么复位",
        canonical_faq_id=CANONICAL_ID,
        status=FAQStatus.published,
    )
    return FAQRecordPair(matched=alias, canonical=canonical)


def _record(
    *,
    record_id: UUID,
    tenant_id: str,
    question: str,
    canonical_faq_id: UUID | None = None,
    answer: str | None = None,
    status: FAQStatus,
    manual_id: str | None = None,
    sources: tuple[FAQSource, ...] = (),
    valid_until: datetime | None = None,
) -> FAQRecord:
    return FAQRecord(
        id=record_id,
        tenant_id=tenant_id,
        question=question,
        normalized_question=normalize_faq_question(question),
        canonical_faq_id=canonical_faq_id,
        answer=answer,
        status=status,
        manual_id=manual_id,
        manual_version="v1" if manual_id else None,
        sources=sources,
        revision=1,
        valid_until=valid_until,
        created_by="admin-1",
        updated_by="admin-1",
        published_by="admin-1",
        created_at=NOW,
        updated_at=NOW,
        published_at=NOW,
    )


def _source() -> FAQSource:
    return FAQSource(
        unit_id="manual-1:reset",
        page_numbers=(83, 84),
        manual_id="manual-1",
        manual_version="v1",
    )


def _joined_row() -> dict[str, object]:
    row: dict[str, object] = {}
    for prefix, record in (("matched", _pair().matched), ("canonical", _pair().canonical)):
        assert record is not None
        payload = record.model_dump(mode="python")
        for key, value in payload.items():
            row[f"{prefix}_{key}"] = (
                [source.model_dump(mode="json") for source in record.sources]
                if key == "sources"
                else value
            )
    return row
