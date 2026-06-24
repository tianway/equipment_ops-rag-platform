from equipment_ops_rag_platform.frontend.gradio_app import create_blocks, format_query_response


def test_format_query_response_shows_answer_status_and_citations() -> None:
    answer, citations = format_query_response(
        {
            "answer": "E05 表示过载。",
            "refused": False,
            "citations": [{"unit_id": "fault-e05", "page_numbers": [15, 16]}],
        }
    )

    assert "状态：已回答" in answer
    assert "E05 表示过载。" in answer
    assert "unit_id=fault-e05; pages=15, 16" in citations


def test_format_query_response_shows_refusal_without_citations() -> None:
    answer, citations = format_query_response(
        {
            "answer": "未找到足够可靠的手册依据，无法回答。",
            "refused": True,
            "citations": [],
        }
    )

    assert "状态：拒答" in answer
    assert "未找到足够可靠的手册依据" in answer
    assert citations == "无引用来源。"


def test_create_blocks_builds_gradio_ui() -> None:
    blocks = create_blocks(default_api_base_url="http://api.example.test")

    assert blocks.title == "Equipment Ops RAG"
