from equipment_ops_rag_platform.retrieval import (
    DirectAnswerQueryRouter,
    FAQEntry,
    FaultCodeQueryRouter,
    QueryRoute,
    QueryRouteReason,
)


def test_query_router_directs_single_fault_code_question_to_short_circuit() -> None:
    decision = FaultCodeQueryRouter().route("E01 故障怎么处理？")

    assert decision.route is QueryRoute.direct_fault_code
    assert decision.fault_code == "E01"
    assert decision.reasons == (QueryRouteReason.exact_fault_code,)


def test_query_router_directs_exact_faq_to_short_circuit() -> None:
    router = DirectAnswerQueryRouter(
        faq_entries=(
            FAQEntry(
                faq_id="reset-fault",
                question="如何复位故障？",
                answer="先排除故障原因，再按手册要求执行复位操作。",
                aliases=("故障怎么复位",),
                tags=("fault",),
            ),
        )
    )

    decision = router.route("故障怎么复位？")

    assert decision.route is QueryRoute.direct_faq
    assert decision.faq_id == "reset-fault"
    assert decision.direct_answer == "先排除故障原因，再按手册要求执行复位操作。"
    assert decision.reasons == (QueryRouteReason.exact_faq,)


def test_query_router_allows_faq_to_cover_fault_code_questions() -> None:
    router = DirectAnswerQueryRouter(
        faq_entries=(
            FAQEntry(
                faq_id="faq-e01",
                question="E01故障是什么？",
                answer="E01 表示过流，按手册记录检查负载与驱动参数。",
                tags=("fault_code",),
            ),
        )
    )

    decision = router.route("E01 故障是什么")

    assert decision.route is QueryRoute.direct_faq
    assert decision.faq_id == "faq-e01"
    assert decision.fault_code is None


def test_query_router_directs_single_alarm_code_question_to_short_circuit() -> None:
    decision = FaultCodeQueryRouter().route("报警 A511 是什么意思")

    assert decision.route is QueryRoute.direct_fault_code
    assert decision.fault_code == "A511"


def test_query_router_requires_marker_for_numeric_only_codes() -> None:
    decision = FaultCodeQueryRouter().route("21")

    assert decision.route is QueryRoute.hybrid_retrieval
    assert decision.fault_code == "21"
    assert decision.reasons == (QueryRouteReason.numeric_code_without_marker,)


def test_query_router_allows_numeric_code_when_fault_marker_is_present() -> None:
    decision = FaultCodeQueryRouter().route("故障代码 21")

    assert decision.route is QueryRoute.direct_fault_code
    assert decision.fault_code == "21"


def test_query_router_recognizes_alpha_dot_fault_codes() -> None:
    decision = FaultCodeQueryRouter().route("E.OL1 故障怎么处理")

    assert decision.route is QueryRoute.direct_fault_code
    assert decision.fault_code == "E.OL1"


def test_query_router_sends_multiple_codes_to_hybrid_retrieval() -> None:
    decision = FaultCodeQueryRouter().route("E01 和 E02 有什么区别")

    assert decision.route is QueryRoute.hybrid_retrieval
    assert decision.reasons == (QueryRouteReason.ambiguous_fault_code,)


def test_query_router_sends_extra_constraints_to_hybrid_retrieval() -> None:
    decision = FaultCodeQueryRouter().route("E01 在西门子 V20 手册第几页")

    assert decision.route is QueryRoute.hybrid_retrieval
    assert decision.fault_code == "E01"
    assert decision.reasons == (QueryRouteReason.extra_constraints,)


def test_query_router_sends_general_questions_to_hybrid_retrieval() -> None:
    decision = FaultCodeQueryRouter().route("变频器过热有哪些可能原因")

    assert decision.route is QueryRoute.hybrid_retrieval
    assert decision.reasons == (QueryRouteReason.no_fault_code,)
