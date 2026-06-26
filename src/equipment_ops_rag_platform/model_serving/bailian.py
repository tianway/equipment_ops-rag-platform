import base64
from collections.abc import Mapping, Sequence

import httpx

from equipment_ops_rag_platform.model_serving.types import (
    ChatMessage,
    GroundednessJudgement,
    ParsedVisualPage,
)


class BailianChatLLM:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model_id: str,
        timeout_seconds: float = 30.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model_id = model_id
        self._timeout = timeout_seconds

    async def complete(
        self,
        messages: Sequence[ChatMessage],
        *,
        response_schema: Mapping[str, object] | None = None,
    ) -> str:
        payload: dict[str, object] = {
            "model": self._model_id,
            "messages": [message.model_dump(mode="json") for message in messages],
        }
        if response_schema is not None:
            # DashScope 兼容模式只支持 json_object（不认 json_schema），
            # 结构由调用方在 prompt 中描述、对返回做 pydantic 校验+重试兜底
            payload["response_format"] = {"type": "json_object"}
        response = await self._post_chat_completion(payload)
        return _extract_text(response)

    async def judge_groundedness(self, claim: str, evidence: str) -> GroundednessJudgement:
        prompt = (
            "判断证据是否直接支持论断。只回答 JSON："
            '{"supported": true|false, "rationale": "简短理由"}\n\n'
            f"论断：{claim}\n\n证据：{evidence}"
        )
        payload = {
            "model": self._model_id,
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"},
        }
        response = await self._post_chat_completion(payload)
        return GroundednessJudgement.model_validate_json(_extract_text(response))

    async def _post_chat_completion(self, payload: Mapping[str, object]) -> dict[str, object]:
        async with httpx.AsyncClient(base_url=self._base_url, timeout=self._timeout) as client:
            response = await client.post(
                "/chat/completions",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json=payload,
            )
            response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Bailian chat completion response must be an object")
        return payload


class BailianVisionParser:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model_id: str,
        timeout_seconds: float = 60.0,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._model_id = model_id
        self._timeout = timeout_seconds

    async def parse_page_image(
        self,
        image: bytes,
        *,
        mime_type: str,
        page_number: int,
    ) -> ParsedVisualPage:
        image_url = f"data:{mime_type};base64,{base64.b64encode(image).decode('ascii')}"
        payload = {
            "model": self._model_id,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": (
                                "解析这页设备手册，输出 JSON："
                                '{"text": "页内文本", "tables": []}。'
                                "保留故障码、表头和页内可见结构。"
                            ),
                        },
                        {"type": "image_url", "image_url": {"url": image_url}},
                    ],
                }
            ],
            "response_format": {"type": "json_object"},
        }
        async with httpx.AsyncClient(base_url=self._base_url, timeout=self._timeout) as client:
            response = await client.post(
                "/chat/completions",
                headers={"Authorization": f"Bearer {self._api_key}"},
                json=payload,
            )
            response.raise_for_status()

        content = _extract_text(response.json())
        parsed = _parse_visual_content(content)
        return ParsedVisualPage(
            page_number=page_number,
            text=parsed["text"],
            tables=parsed["tables"],
            parser_version=self._model_id,
        )


def _extract_text(payload: Mapping[str, object]) -> str:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ValueError("Bailian response is missing choices")
    first_choice = choices[0]
    if not isinstance(first_choice, dict):
        raise ValueError("Bailian response choice must be an object")
    message = first_choice.get("message")
    if not isinstance(message, dict):
        raise ValueError("Bailian response choice is missing message")
    content = message.get("content")
    if not isinstance(content, str):
        raise ValueError("Bailian response message content must be text")
    return content


def _parse_visual_content(content: str) -> dict:
    import json

    payload = json.loads(content)
    text = payload.get("text", "")
    tables = payload.get("tables", [])
    if not isinstance(text, str):
        raise ValueError("Vision parser JSON field 'text' must be a string")
    if not isinstance(tables, list):
        raise ValueError("Vision parser JSON field 'tables' must be a list")
    return {"text": text, "tables": tables}
