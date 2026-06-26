from equipment_ops_rag_platform.ingestion.parsing import (
    PageStructureSignals,
    ParseProductQuality,
    ParseRouter,
    ParseRouteReason,
    ParserTier,
)


def test_parse_router_keeps_normal_text_page_on_deterministic_tier() -> None:
    router = ParseRouter(vision_available=True)

    decision = router.route_before_parse(PageStructureSignals())

    assert decision.tier is ParserTier.deterministic
    assert decision.reasons == ()


def test_parse_router_upgrades_complex_page_before_parse() -> None:
    router = ParseRouter(vision_available=True)

    decision = router.route_before_parse(
        PageStructureSignals(
            has_text_layer=False,
            image_coverage_ratio=0.9,
            vector_line_count=200,
        )
    )

    assert decision.tier is ParserTier.vision
    assert ParseRouteReason.missing_text_layer in decision.reasons
    assert ParseRouteReason.image_heavy_page in decision.reasons
    assert ParseRouteReason.dense_vector_lines in decision.reasons


def test_parse_router_upgrades_fault_table_uncertainty_after_parse() -> None:
    router = ParseRouter(vision_available=True)

    decision = router.route_after_parse(
        ParseProductQuality(
            table_structure_valid=False,
            fault_table_uncertain=True,
        )
    )

    assert decision.tier is ParserTier.vision
    assert ParseRouteReason.table_structure_invalid in decision.reasons
    assert ParseRouteReason.uncertain_fault_table in decision.reasons


def test_parse_router_degrades_when_vision_is_unavailable() -> None:
    router = ParseRouter(vision_available=False)

    decision = router.route_after_parse(
        ParseProductQuality(garbage_character_ratio=0.8)
    )

    assert decision.tier is ParserTier.deterministic
    assert decision.degraded is True
    assert decision.reasons == (
        ParseRouteReason.garbage_text,
        ParseRouteReason.vision_unavailable,
    )
