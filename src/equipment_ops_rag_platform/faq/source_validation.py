from equipment_ops_rag_platform.domain import ManualRetrievalScope
from equipment_ops_rag_platform.faq.management import FAQValidationError
from equipment_ops_rag_platform.faq.models import FAQSource
from equipment_ops_rag_platform.retrieval import RetrievalScopeViolation
from equipment_ops_rag_platform.storage.milvus import MilvusManualUnitStore


class MilvusFAQSourceValidator:
    def __init__(self, store: MilvusManualUnitStore) -> None:
        self._store = store

    async def validate(
        self,
        *,
        tenant_id: str,
        manual_id: str | None,
        manual_version: str | None,
        sources: tuple[FAQSource, ...],
    ) -> None:
        if manual_id is None or manual_version is None:
            raise FAQValidationError("FAQ sources require a manual and current version")
        try:
            scope = ManualRetrievalScope(
                tenant_id=tenant_id,
                manual_id=manual_id,
                manual_version_id=manual_version,
            )
            unit_ids = tuple(dict.fromkeys(source.unit_id for source in sources))
            units = self._store.get_units_by_ids(scope=scope, unit_ids=unit_ids)
        except (ValueError, RetrievalScopeViolation) as exc:
            raise FAQValidationError(
                "FAQ source is missing or outside the configured scope"
            ) from exc
        units_by_id = {unit.unit_id: unit for unit in units}
        for source in sources:
            unit = units_by_id.get(source.unit_id)
            if unit is None:
                raise FAQValidationError(f"FAQ source is missing or superseded: {source.unit_id}")
            if unit.tenant_id != tenant_id:
                raise FAQValidationError("FAQ source belongs to another tenant")
            if unit.manual_id != source.manual_id or unit.manual_version != source.manual_version:
                raise FAQValidationError("FAQ source manual identity does not match")
            if manual_id is not None and unit.manual_id != manual_id:
                raise FAQValidationError("FAQ source is outside the configured manual")
            if manual_version is not None and unit.manual_version != manual_version:
                raise FAQValidationError("FAQ source is outside the configured manual version")
            if source.document_id is not None and unit.document_id != source.document_id:
                raise FAQValidationError("FAQ source document identity does not match")
            if (
                source.logical_unit_id is not None
                and unit.logical_unit_id != source.logical_unit_id
            ):
                raise FAQValidationError("FAQ source logical identity does not match")
