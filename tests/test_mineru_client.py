import json

import httpx
import pytest

from equipment_ops_rag_platform.ingestion.mineru import HttpMinerUClient, MinerUClientError


def test_mineru_health_requires_expected_service_and_protocol_version() -> None:
    client = _client(
        lambda request: httpx.Response(
            200,
            json={"status": "healthy", "version": "3.4.4", "protocol_version": 2},
        )
    )

    health = client.health()

    assert health.version == "3.4.4"
    assert health.protocol_version == 2


@pytest.mark.parametrize(
    "content_list",
    [
        [{"type": "text", "text": "复位报警", "page_idx": 0}],
        [
            {
                "type": "table",
                "table_body": "<table><tr><td>E01</td></tr></table>",
                "page_idx": 2,
            }
        ],
        [],
    ],
)
def test_mineru_parse_accepts_text_table_and_blank_content_lists(
    content_list: list[dict[str, object]],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/file_parse"
        assert b'name="backend"' in request.content
        assert b"pipeline" in request.content
        assert b'name="parse_method"' in request.content
        assert b"auto" in request.content
        return httpx.Response(
            200,
            json={
                "backend": "pipeline",
                "version": "3.4.4",
                "results": {"manual": {"content_list": json.dumps(content_list)}},
            },
        )

    result = _client(handler).parse_pdf(b"%PDF-1.7", filename="manual.pdf")

    assert result.content_list == tuple(content_list)


@pytest.mark.parametrize(
    ("handler", "error_code"),
    [
        (
            lambda request: httpx.Response(500, json={"detail": "failed"}),
            "http_error",
        ),
        (
            lambda request: httpx.Response(200, content=b"not-json"),
            "invalid_json",
        ),
        (
            lambda request: httpx.Response(
                200,
                json={"backend": "pipeline", "version": "3.4.4", "results": {}},
            ),
            "invalid_parse_response",
        ),
    ],
)
def test_mineru_parse_maps_invalid_responses_to_stable_errors(handler, error_code: str) -> None:
    with pytest.raises(MinerUClientError) as error:
        _client(handler).parse_pdf(b"%PDF-1.7", filename="manual.pdf")

    assert error.value.code == error_code


def test_mineru_parse_maps_read_timeout() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(MinerUClientError) as error:
        _client(handler).parse_pdf(b"%PDF-1.7", filename="manual.pdf")

    assert error.value.code == "read_timeout"


def test_mineru_health_rejects_version_mismatch() -> None:
    client = _client(
        lambda request: httpx.Response(
            200,
            json={"status": "healthy", "version": "3.4.5", "protocol_version": 2},
        )
    )

    with pytest.raises(MinerUClientError) as error:
        client.health()

    assert error.value.code == "version_mismatch"


def _client(handler) -> HttpMinerUClient:
    return HttpMinerUClient(
        base_url="http://mineru.test",
        transport=httpx.MockTransport(handler),
    )
