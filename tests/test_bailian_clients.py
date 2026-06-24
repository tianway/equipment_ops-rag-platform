import json

import httpx
import pytest

from equipment_ops_rag_platform.model_serving import (
    BailianChatLLM,
    BailianVisionParser,
    ChatMessage,
    ChatRole,
)


@pytest.mark.anyio
async def test_bailian_chat_llm_posts_openai_compatible_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_async_client = httpx.AsyncClient

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert request.url.path == "/compatible-mode/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer test-key"
        assert body["model"] == "qwen3.7-plus"
        assert body["messages"] == [{"role": "user", "content": "你好"}]
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "你好，我是千问。"}}]},
        )

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(
            transport=httpx.MockTransport(handler),
            base_url=kwargs["base_url"],
        ),
    )
    client = BailianChatLLM(
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "test-key",
        "qwen3.7-plus",
    )

    result = await client.complete([ChatMessage(role=ChatRole.user, content="你好")])

    assert result == "你好，我是千问。"


@pytest.mark.anyio
async def test_bailian_vision_parser_returns_structured_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_async_client = httpx.AsyncClient

    async def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["model"] == "qwen3.7-plus"
        content = body["messages"][0]["content"]
        assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {"text": "E05 过载报警", "tables": [{"kind": "fault_code"}]}
                            )
                        }
                    }
                ]
            },
        )

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(
            transport=httpx.MockTransport(handler),
            base_url=kwargs["base_url"],
        ),
    )
    parser = BailianVisionParser(
        "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "test-key",
        "qwen3.7-plus",
    )

    result = await parser.parse_page_image(b"image", mime_type="image/png", page_number=7)

    assert result.page_number == 7
    assert result.text == "E05 过载报警"
    assert result.tables == [{"kind": "fault_code"}]
