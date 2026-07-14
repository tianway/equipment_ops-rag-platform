from equipment_ops_rag_platform.retrieval import (
    FaultCodeQueryRouter,
    QueryRoute,
    QueryRouteReason,
    extract_fault_code_candidates,
)


def test_query_router_directs_single_fault_code_question_to_short_circuit() -> None:
    decision = FaultCodeQueryRouter().route("E01 故障怎么处理？")

    assert decision.route is QueryRoute.direct_fault_code
    assert decision.fault_code == "E01"
    assert decision.reasons == (QueryRouteReason.exact_fault_code,)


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


def test_fault_code_candidate_extractor_rejects_words_and_keeps_code_shapes() -> None:
    assert extract_fault_code_candidates("reset PLC") == ()
    assert extract_fault_code_candidates("V20 E01 21 E01") == ("V20", "E01", "21")
