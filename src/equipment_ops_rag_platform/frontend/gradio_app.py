from __future__ import annotations

import os
from typing import Any

import gradio as gr
import httpx

DEFAULT_API_BASE_URL = "http://127.0.0.1:8000"
API_BASE_URL_ENV = "EQUIPMENT_OPS_API_BASE_URL"


async def ask_api(api_base_url: str, token: str, query: str) -> tuple[str, str]:
    normalized_query = query.strip()
    if not normalized_query:
        return "请输入问题。", ""
    if not token.strip():
        return "请填写 JWT Token。", ""

    endpoint = f"{api_base_url.rstrip('/')}/query"
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(
            endpoint,
            headers={"Authorization": f"Bearer {token.strip()}"},
            json={"query": normalized_query},
        )
    if response.status_code == 401:
        return "认证失败，请检查 JWT Token。", ""
    response.raise_for_status()
    return format_query_response(response.json())


def format_query_response(payload: dict[str, Any]) -> tuple[str, str]:
    answer = str(payload.get("answer", ""))
    refused = bool(payload.get("refused", False))
    status = "拒答" if refused else "已回答"
    citations = _format_citations(payload.get("citations", []))
    return f"状态：{status}\n\n{answer}", citations


def create_blocks(default_api_base_url: str | None = None) -> gr.Blocks:
    api_base_url = default_api_base_url or os.getenv(API_BASE_URL_ENV, DEFAULT_API_BASE_URL)
    with gr.Blocks(title="Equipment Ops RAG") as blocks:
        gr.Markdown("# Equipment Ops RAG")
        with gr.Row():
            api_input = gr.Textbox(
                label="API 地址",
                value=api_base_url,
                placeholder=DEFAULT_API_BASE_URL,
            )
            token_input = gr.Textbox(
                label="JWT Token",
                type="password",
                placeholder="Bearer token without prefix",
            )
        query_input = gr.Textbox(
            label="问题",
            lines=3,
            placeholder="例如：E05 故障码是什么意思？",
        )
        submit_button = gr.Button("查询", variant="primary")
        answer_output = gr.Textbox(label="回答", lines=8, interactive=False)
        citations_output = gr.Textbox(label="引用来源", lines=5, interactive=False)

        submit_button.click(
            fn=ask_api,
            inputs=[api_input, token_input, query_input],
            outputs=[answer_output, citations_output],
        )
        query_input.submit(
            fn=ask_api,
            inputs=[api_input, token_input, query_input],
            outputs=[answer_output, citations_output],
        )
    return blocks


def run() -> None:
    create_blocks().launch()


def _format_citations(citations: Any) -> str:
    if not isinstance(citations, list | tuple) or not citations:
        return "无引用来源。"

    lines: list[str] = []
    for index, citation in enumerate(citations, start=1):
        if not isinstance(citation, dict):
            continue
        unit_id = str(citation.get("unit_id", "unknown"))
        page_numbers = citation.get("page_numbers", [])
        pages = ", ".join(str(page) for page in page_numbers) if page_numbers else "未标页"
        lines.append(f"{index}. unit_id={unit_id}; pages={pages}")
    return "\n".join(lines) if lines else "无引用来源。"
