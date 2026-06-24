import json
from pathlib import Path

import pytest

from equipment_ops_rag_platform.evaluation.dataset import build_evaluation_dataset
from equipment_ops_rag_platform.evaluation.metrics import (
    DomainEvaluationResult,
    GenerationEvaluationResult,
    RetrievalEvaluationResult,
    build_metrics_report,
)
from equipment_ops_rag_platform.query import GroundedQueryService
from equipment_ops_rag_platform.storage.milvus.store import (
    FaultCodeLookupResult,
    MilvusRetrievedUnit,
    MilvusSearchHit,
)

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "e2e" / "public_manual_fault_units.json"


@pytest.mark.anyio
async def test_public_manual_fault_code_e2e_smoke() -> None:
    units = _load_public_manual_units()
    store = InMemoryManualStore(units)
    service = GroundedQueryService(store=store)

    dataset = build_evaluation_dataset(fault_code_units=units)
    query_results = [
        await service.answer_query(
            tenant_id="tenant-smoke",
            user_id="smoke-user",
            query=case.question,
        )
        for case in dataset.cases
    ]

    assert len([unit for unit in units if unit.source_metadata["language"] == "zh-CN"]) == 2
    assert all(not result.refused for result in query_results)
    assert {result.citations[0].unit_id for result in query_results} == {
        "boneng-am-e-ol1",
        "siemens-v20-f1",
        "rockwell-powerflex-f005",
    }

    report = build_metrics_report(
        retrieval_results=[
            RetrievalEvaluationResult(
                case_id=case.case_id,
                bucket=case.bucket,
                retrieved_unit_ids=(result.citations[0].unit_id,),
                gold_unit_ids=case.gold_unit_ids,
                bm25_gold_rank=1,
            )
            for case, result in zip(dataset.cases, query_results, strict=True)
        ],
        generation_results=[
            GenerationEvaluationResult(
                case_id=case.case_id,
                bucket=case.bucket,
                faithful=not result.refused,
                correct=case.gold_unit_ids[0] == result.citations[0].unit_id,
                refused=result.refused,
            )
            for case, result in zip(dataset.cases, query_results, strict=True)
        ],
        domain_results=[
            DomainEvaluationResult(
                case_id=case.case_id,
                bucket=case.bucket,
                fault_code_correct=case.metadata["code"] in result.answer,
                citation_page_correct=bool(result.citations[0].page_numbers),
            )
            for case, result in zip(dataset.cases, query_results, strict=True)
        ],
    )

    assert report.overall.retrieval_recall == 1.0
    assert report.overall.fault_code_accuracy == 1.0
    assert report.overall.citation_page_accuracy == 1.0


@pytest.mark.anyio
async def test_public_manual_e2e_smoke_refuses_unknown_fault_code() -> None:
    service = GroundedQueryService(store=InMemoryManualStore(_load_public_manual_units()))

    result = await service.answer_query(
        tenant_id="tenant-smoke",
        user_id="smoke-user",
        query="E999 故障怎么处理？",
    )

    assert result.refused is True
    assert result.citations == ()


class InMemoryManualStore:
    def __init__(self, units: tuple[MilvusRetrievedUnit, ...]) -> None:
        self._units_by_code = {unit.code: unit for unit in units if unit.code}

    def lookup_fault_code(
        self,
        *,
        tenant_id: str,
        code: str,
    ) -> FaultCodeLookupResult:
        unit = self._units_by_code.get(code)
        exact_units = (unit,) if unit and unit.tenant_id == tenant_id else ()
        return FaultCodeLookupResult(code=code, exact_units=exact_units)

    def search_bm25(
        self,
        *,
        tenant_id: str,
        query_text: str,
        limit: int,
    ) -> tuple[MilvusSearchHit, ...]:
        return ()


def _load_public_manual_units() -> tuple[MilvusRetrievedUnit, ...]:
    raw_units = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    return tuple(MilvusRetrievedUnit.model_validate(unit) for unit in raw_units)
