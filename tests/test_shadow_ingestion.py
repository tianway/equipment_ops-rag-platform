import pytest

from equipment_ops_rag_platform.ingestion.normalization import MinerUContentListAdapter
from equipment_ops_rag_platform.ingestion.queue import IngestionParsedDocument
from equipment_ops_rag_platform.ingestion.shadow import ShadowIngestionDocumentParser


@pytest.mark.anyio
async def test_shadow_parser_publishes_primary_and_only_reports_candidate_counts() -> None:
    primary = StaticParser(IngestionParsedDocument(text="旧链发布内容"))
    normalized = MinerUContentListAdapter(
        parser_version="3.4.4",
        config_fingerprint="config-v1",
    ).normalize(
        ({"type": "text", "text": "候选内容", "bbox": [1, 2, 3, 4], "page_idx": 0},),
        total_pages=1,
    )
    candidate = StaticParser(IngestionParsedDocument(normalized_document=normalized))

    parsed = await ShadowIngestionDocumentParser(
        primary=primary,
        candidate=candidate,
    ).parse({})

    assert parsed.text == "旧链发布内容"
    assert parsed.normalized_document is None
    shadow = parsed.diagnostics["shadow_mineru"]
    assert shadow["status"] == "succeeded"
    assert shadow["block_count"] == 1
    assert shadow["table_count"] == 0
    assert shadow["parse_issue_count"] == 0
    assert shadow["visual_page_count"] == 0
    assert shadow["primary"]["source_pages"] == []
    assert shadow["candidate"]["source_pages"] == [1]
    assert shadow["reconciliation"] == {
        "source_page_delta": 1,
        "table_count_delta": 0,
        "cache_status": "not_reported",
        "resource_metrics": "not_reported",
    }
    assert shadow["primary_duration_ms"] >= 0
    assert shadow["candidate_duration_ms"] >= 0


@pytest.mark.anyio
async def test_shadow_candidate_failure_does_not_block_primary_publish() -> None:
    parsed = await ShadowIngestionDocumentParser(
        primary=StaticParser(IngestionParsedDocument(text="旧链发布内容")),
        candidate=FailingParser(),
    ).parse({})

    assert parsed.text == "旧链发布内容"
    shadow = parsed.diagnostics["shadow_mineru"]
    assert shadow["status"] == "failed"
    assert shadow["error_code"] == "shadow_parse_failed"
    assert shadow["primary"]["source_pages"] == []
    assert shadow["primary_duration_ms"] >= 0
    assert shadow["candidate_duration_ms"] >= 0


class StaticParser:
    def __init__(self, result: IngestionParsedDocument) -> None:
        self.result = result

    async def parse(self, payload):
        del payload
        return self.result


class FailingParser:
    async def parse(self, payload):
        del payload
        raise RuntimeError("candidate unavailable")
