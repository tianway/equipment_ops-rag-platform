from typing import Protocol


class FAQInvalidationError(RuntimeError):
    """FAQ sources could not be invalidated before a manual change."""


class FAQSourceInvalidator(Protocol):
    async def mark_review_required(
        self,
        *,
        tenant_id: str,
        source_unit_ids: tuple[str, ...],
        actor_id: str,
    ) -> int:
        """Mark published canonical FAQs that reference source units for review."""
