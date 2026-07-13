from equipment_ops_rag_platform.faq.management import FAQValidationError
from equipment_ops_rag_platform.faq.models import FAQSource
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
        unit_ids = tuple(dict.fromkeys(source.unit_id for source in sources))
        units = self._store.get_units_by_ids(
            tenant_id=tenant_id,
            unit_ids=unit_ids,
            current_manual_version=manual_version,
        )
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
