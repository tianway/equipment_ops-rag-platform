from typing import Protocol
from uuid import UUID

from equipment_ops_rag_platform.domain import ManualUploadDeclaration, ManualUploadRegistration


class ManualUploadRegistry(Protocol):
    async def register_upload(
        self,
        *,
        tenant_id: str,
        declaration: ManualUploadDeclaration,
        content_hash: str,
        content_size: int,
        storage_key: str,
        source_filename: str,
        actor_id: str,
        document_id: UUID | None = None,
    ) -> ManualUploadRegistration:
        """Persist and return the authoritative identity for an upload."""
