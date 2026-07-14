from typing import Protocol

from equipment_ops_rag_platform.faq.models import FAQRecordPair


class FAQRepositoryError(RuntimeError):
    """FAQ persistence operation failed."""


class FAQRepository(Protocol):
    async def find_by_normalized_question(
        self,
        *,
        tenant_id: str,
        normalized_question: str,
        manual_id: str | None,
    ) -> FAQRecordPair | None:
        """Return a published FAQ record and its canonical record."""
