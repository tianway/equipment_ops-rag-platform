import json
from pathlib import Path

import pytest

from equipment_ops_rag_platform.domain import ManualRetrievalScope
from equipment_ops_rag_platform.evaluation.ci_guard import (
    assert_no_metric_regressions,
    load_metric_baselines,
)
from equipment_ops_rag_platform.evaluation.dataset import build_evaluation_dataset
from equipment_ops_rag_platform.evaluation.metrics import (
    DomainEvaluationResult,
    GenerationEvaluationResult,
    RetrievalEvaluationResult,
    build_metrics_report,
)
from equipment_ops_rag_platform.model_serving.types import (
    EmbeddingBatch,
    GroundednessJudgement,
    RerankResult,
)
from equipment_ops_rag_platform.query import GroundedQueryService
from equipment_ops_rag_platform.retrieval import ScopeResolution, ScopeResolutionReason
from equipment_ops_rag_platform.storage.milvus.store import (
    FaultCodeLookupResult,
    MilvusRetrievedUnit,
    MilvusSearchHit,
)

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "e2e" / "public_manual_fault_units.json"
BASELINE_PATH = Path(__file__).parent / "fixtures" / "evaluation" / "public_manual_baseline.json"


@pytest.mark.anyio
async def test_public_manual_fault_code_e2e_smoke() -> None:
    units = _load_public_manual_units()
    store = InMemoryManualStore(units)
    service = GroundedQueryService(store=store, scope_resolver=FakeScopeResolver(store))

    dataset = build_evaluation_dataset(fault_code_units=units)
    query_results = [
        await service.answer_query(
            tenant_id="tenant-smoke",
            user_id="smoke-user",
            query=case.question,
            manual_id=next(
                unit.manual_id for unit in units if unit.unit_id in case.gold_unit_ids
            ),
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

    assert_no_metric_regressions(report.overall, load_metric_baselines(BASELINE_PATH))


@pytest.mark.anyio
async def test_public_manual_e2e_smoke_falls_back_when_fault_code_lookup_misses() -> None:
    store = InMemoryManualStore(_load_public_manual_units())
    fallback_unit = store.units_by_code["F1"]
    service = GroundedQueryService(
        store=store,
        embedder=FakeEmbedder(),
        reranker=FakeReranker(),
        llm=FakeLLM(fallback_unit.unit_id, "手册建议先检查负载、电机和电缆。"),
        scope_resolver=FakeScopeResolver(store),
    )

    result = await service.answer_query(
        tenant_id="tenant-smoke",
        user_id="smoke-user",
        query="E999 故障怎么处理？",
        manual_id=fallback_unit.manual_id,
    )

    assert result.refused is False
    assert store.lookup_codes == ["E999"]
    assert store.bm25_queries == ["E999 故障怎么处理？"]
    assert result.citations[0].unit_id == fallback_unit.unit_id


class InMemoryManualStore:
    def __init__(self, units: tuple[MilvusRetrievedUnit, ...]) -> None:
        self.units_by_code = {unit.code: unit for unit in units if unit.code}
        self.lookup_codes: list[str] = []
        self.bm25_queries: list[str] = []

    def lookup_fault_code(
        self,
        *,
        scope: ManualRetrievalScope,
        code: str,
    ) -> FaultCodeLookupResult:
        self.lookup_codes.append(code)
        unit = self.units_by_code.get(code)
        exact_units = (
            (unit,)
            if unit
            and unit.tenant_id == str(scope.tenant_id)
            and unit.manual_id == str(scope.manual_id)
            and unit.manual_version == str(scope.manual_version_id)
            else ()
        )
        return FaultCodeLookupResult(code=code, exact_units=exact_units)

    def search_bm25(
        self,
        *,
        scope: ManualRetrievalScope,
        query_text: str,
        limit: int,
    ) -> tuple[MilvusSearchHit, ...]:
        self.bm25_queries.append(query_text)
        fallback = next(
            (
                unit
                for unit in self.units_by_code.values()
                if unit.manual_id == str(scope.manual_id)
            ),
            None,
        )
        return (MilvusSearchHit(unit=fallback, score=0.8),) if fallback else ()

    def search_dense(
        self,
        *,
        scope: ManualRetrievalScope,
        dense_vector: list[float],
        limit: int,
    ) -> tuple[MilvusSearchHit, ...]:
        return ()

    def get_units_by_ids(
        self,
        *,
        scope: ManualRetrievalScope,
        unit_ids: tuple[str, ...],
    ) -> tuple[MilvusRetrievedUnit, ...]:
        units_by_id = {unit.unit_id: unit for unit in self.units_by_code.values()}
        return tuple(units_by_id[unit_id] for unit_id in unit_ids if unit_id in units_by_id)


def _load_public_manual_units() -> tuple[MilvusRetrievedUnit, ...]:
    raw_units = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    return tuple(
        MilvusRetrievedUnit.model_validate(unit).model_copy(
            update={
                "manual_id": f"00000000-0000-0000-0000-{index:012d}",
                "manual_version": f"10000000-0000-0000-0000-{index:012d}",
                "manual_version_id": f"10000000-0000-0000-0000-{index:012d}",
            }
        )
        for index, unit in enumerate(raw_units, start=1)
    )


class FakeScopeResolver:
    def __init__(self, store: InMemoryManualStore) -> None:
        self._store = store

    async def resolve(self, *, tenant_id: str, manual_id: str | None) -> ScopeResolution:
        unit = next(
            unit for unit in self._store.units_by_code.values() if unit.manual_id == manual_id
        )
        return ScopeResolution(
            scope=ManualRetrievalScope(
                tenant_id=tenant_id,
                manual_id=unit.manual_id,
                manual_version_id=unit.manual_version,
            ),
            reason=ScopeResolutionReason.explicit_manual,
        )


class FakeEmbedder:
    async def embed_texts(self, texts):
        return EmbeddingBatch(model_id="BAAI/bge-m3", vectors=[[0.1, 0.2, 0.3] for _ in texts])


class FakeReranker:
    async def rerank(self, query, candidates, *, top_k=None):
        return [
            RerankResult(unit_id=candidate.unit_id, score=0.9 - index * 0.1, rank=index + 1)
            for index, candidate in enumerate(candidates[:top_k])
        ]


class FakeLLM:
    def __init__(self, cited_unit_id: str, answer: str) -> None:
        self.cited_unit_id = cited_unit_id
        self.answer = answer

    async def complete(self, messages, *, response_schema=None) -> str:
        return (
            '{"segments":[{"text":"'
            + self.answer
            + '","citations":["'
            + self.cited_unit_id
            + '"]}]}'
        )

    async def judge_groundedness(self, claim: str, evidence: str) -> GroundednessJudgement:
        return GroundednessJudgement(supported=True)
