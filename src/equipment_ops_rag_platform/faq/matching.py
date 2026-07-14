import re
import unicodedata
from datetime import UTC, datetime

from equipment_ops_rag_platform.faq.models import (
    FAQMatch,
    FAQMatchReason,
    FAQRecord,
    FAQRecordPair,
    FAQStatus,
)
from equipment_ops_rag_platform.faq.repository import FAQRepository, FAQRepositoryError

FAQ_NORMALIZATION_VERSION = "v1"
_IGNORED_PATTERN = re.compile(r"[\s,，。.?？!！:：;；'\"“”‘’（）()【】\[\]{}<>《》/\\|-]+")


def normalize_faq_question(question: str) -> str:
    normalized = unicodedata.normalize("NFKC", question).strip().casefold()
    return _IGNORED_PATTERN.sub("", normalized)


class FAQMatcher:
    def __init__(self, repository: FAQRepository) -> None:
        self._repository = repository

    async def match(
        self,
        *,
        tenant_id: str,
        query: str,
        manual_id: str | None = None,
        now: datetime | None = None,
    ) -> FAQMatch:
        normalized_question = normalize_faq_question(query)
        if not normalized_question:
            return FAQMatch(reason=FAQMatchReason.not_found)
        try:
            pair = await self._repository.find_by_normalized_question(
                tenant_id=tenant_id,
                normalized_question=normalized_question,
                manual_id=manual_id,
            )
        except FAQRepositoryError:
            return FAQMatch(reason=FAQMatchReason.storage_unavailable)
        if pair is None:
            return FAQMatch(reason=FAQMatchReason.not_found)
        return _validate_match(pair, tenant_id=tenant_id, manual_id=manual_id, now=now)


def _validate_match(
    pair: FAQRecordPair,
    *,
    tenant_id: str,
    manual_id: str | None,
    now: datetime | None,
) -> FAQMatch:
    matched = pair.matched
    canonical = pair.canonical or matched
    if not _valid_relation(matched, canonical, tenant_id=tenant_id):
        return FAQMatch(reason=FAQMatchReason.invalid_relation, matched=matched)
    if matched.status is not FAQStatus.published or canonical.status is not FAQStatus.published:
        return FAQMatch(reason=FAQMatchReason.inactive, matched=matched, canonical=canonical)
    instant = now or datetime.now(UTC)
    if not _is_current(matched, instant) or not _is_current(canonical, instant):
        return FAQMatch(reason=FAQMatchReason.expired, matched=matched, canonical=canonical)
    if canonical.manual_id is not None and manual_id is None:
        return FAQMatch(
            reason=FAQMatchReason.manual_context_required,
            matched=matched,
            canonical=canonical,
        )
    if canonical.manual_id is not None and canonical.manual_id != manual_id:
        return FAQMatch(
            reason=FAQMatchReason.manual_mismatch,
            matched=matched,
            canonical=canonical,
        )
    if not canonical.sources:
        return FAQMatch(
            reason=FAQMatchReason.missing_sources,
            matched=matched,
            canonical=canonical,
        )
    return FAQMatch(
        reason=FAQMatchReason.exact_question,
        matched=matched,
        canonical=canonical,
    )


def _valid_relation(matched: FAQRecord, canonical: FAQRecord, *, tenant_id: str) -> bool:
    if matched.tenant_id != tenant_id or canonical.tenant_id != tenant_id:
        return False
    if matched.canonical_faq_id is None:
        return matched.id == canonical.id and canonical.canonical_faq_id is None
    return matched.canonical_faq_id == canonical.id and canonical.canonical_faq_id is None


def _is_current(record: FAQRecord, instant: datetime) -> bool:
    return not (
        (record.valid_from is not None and instant < record.valid_from)
        or (record.valid_until is not None and instant >= record.valid_until)
    )
