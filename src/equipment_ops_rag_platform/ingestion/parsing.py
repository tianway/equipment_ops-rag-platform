from enum import StrEnum

from pydantic import BaseModel, Field


class ParserTier(StrEnum):
    deterministic = "deterministic"
    vision = "vision"


class ParseRouteReason(StrEnum):
    missing_text_layer = "missing_text_layer"
    image_heavy_page = "image_heavy_page"
    dense_vector_lines = "dense_vector_lines"
    encoding_anomaly = "encoding_anomaly"
    garbage_text = "garbage_text"
    collapsed_layout = "collapsed_layout"
    table_structure_invalid = "table_structure_invalid"
    uncertain_fault_table = "uncertain_fault_table"
    vision_unavailable = "vision_unavailable"


class PageStructureSignals(BaseModel):
    has_text_layer: bool = True
    image_coverage_ratio: float = 0.0
    vector_line_count: int = 0
    has_encoding_anomaly: bool = False


class ParseProductQuality(BaseModel):
    garbage_character_ratio: float = 0.0
    layout_collapsed: bool = False
    table_structure_valid: bool = True
    fault_table_uncertain: bool = False


class ParseRouteDecision(BaseModel):
    tier: ParserTier
    reasons: tuple[ParseRouteReason, ...] = Field(default_factory=tuple)
    degraded: bool = False


class ParseRouter:
    def __init__(
        self,
        *,
        vision_available: bool,
        image_coverage_threshold: float = 0.65,
        vector_line_threshold: int = 150,
        garbage_character_threshold: float = 0.15,
    ) -> None:
        self._vision_available = vision_available
        self._image_coverage_threshold = image_coverage_threshold
        self._vector_line_threshold = vector_line_threshold
        self._garbage_character_threshold = garbage_character_threshold

    def route_before_parse(self, signals: PageStructureSignals) -> ParseRouteDecision:
        reasons: list[ParseRouteReason] = []
        if not signals.has_text_layer:
            reasons.append(ParseRouteReason.missing_text_layer)
        if signals.image_coverage_ratio >= self._image_coverage_threshold:
            reasons.append(ParseRouteReason.image_heavy_page)
        if signals.vector_line_count >= self._vector_line_threshold:
            reasons.append(ParseRouteReason.dense_vector_lines)
        if signals.has_encoding_anomaly:
            reasons.append(ParseRouteReason.encoding_anomaly)
        return self._decision_for_reasons(reasons)

    def route_after_parse(self, quality: ParseProductQuality) -> ParseRouteDecision:
        reasons: list[ParseRouteReason] = []
        if quality.garbage_character_ratio >= self._garbage_character_threshold:
            reasons.append(ParseRouteReason.garbage_text)
        if quality.layout_collapsed:
            reasons.append(ParseRouteReason.collapsed_layout)
        if not quality.table_structure_valid:
            reasons.append(ParseRouteReason.table_structure_invalid)
        if quality.fault_table_uncertain:
            reasons.append(ParseRouteReason.uncertain_fault_table)
        return self._decision_for_reasons(reasons)

    def _decision_for_reasons(
        self,
        reasons: list[ParseRouteReason],
    ) -> ParseRouteDecision:
        if not reasons:
            return ParseRouteDecision(tier=ParserTier.deterministic)
        if self._vision_available:
            return ParseRouteDecision(tier=ParserTier.vision, reasons=tuple(reasons))
        return ParseRouteDecision(
            tier=ParserTier.deterministic,
            reasons=(*reasons, ParseRouteReason.vision_unavailable),
            degraded=True,
        )
