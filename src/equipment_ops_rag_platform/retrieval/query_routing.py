import re
from enum import StrEnum

from pydantic import BaseModel, Field

_FAULT_CODE_CANDIDATE_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])(?:[A-Za-z]{1,4}(?:[-_.]?[A-Za-z0-9]{1,5})+|\d{1,5})(?![A-Za-z0-9])"
)


def extract_fault_code_candidates(query: str) -> tuple[str, ...]:
    candidates: list[str] = []
    for match in _FAULT_CODE_CANDIDATE_PATTERN.finditer(query):
        candidate = match.group(0).upper().replace("_", "-")
        if not any(character.isdigit() for character in candidate):
            continue
        if candidate not in candidates:
            candidates.append(candidate)
    return tuple(candidates)


class QueryRoute(StrEnum):
    direct_fault_code = "direct_fault_code"
    hybrid_retrieval = "hybrid_retrieval"


class QueryRouteReason(StrEnum):
    no_fault_code = "no_fault_code"
    ambiguous_fault_code = "ambiguous_fault_code"
    numeric_code_without_marker = "numeric_code_without_marker"
    extra_constraints = "extra_constraints"
    exact_fault_code = "exact_fault_code"


class QueryRouteDecision(BaseModel):
    route: QueryRoute
    fault_code: str | None = None
    reasons: tuple[QueryRouteReason, ...] = Field(default_factory=tuple)


class DirectAnswerQueryRouter:
    _code_pattern = _FAULT_CODE_CANDIDATE_PATTERN
    _punctuation_pattern = re.compile(r"[\s,，。.?？!！:：;；'\"“”‘’（）()【】\[\]{}<>《》/\\|-]+")
    _fault_marker_pattern = re.compile(r"故障码|故障代码|报警码|报警代码|故障|报警|代码")
    _constraint_marker_pattern = re.compile(r"手册|第几页|第.*页|页码|参数|版本|型号")
    _allowed_phrases = (
        "故障码",
        "故障代码",
        "报警码",
        "报警代码",
        "故障",
        "报警",
        "代码",
        "是什么",
        "什么意思",
        "意思",
        "啥意思",
        "含义",
        "原因",
        "怎么处理",
        "如何处理",
        "怎么解决",
        "如何解决",
        "处理方法",
        "解决办法",
        "解决方案",
        "查一下",
        "查询",
        "显示",
        "报",
        "的",
        "是",
    )

    def route(self, query: str) -> QueryRouteDecision:
        normalized_query = query.strip()
        codes = extract_fault_code_candidates(normalized_query)
        if not codes:
            return QueryRouteDecision(
                route=QueryRoute.hybrid_retrieval,
                reasons=(QueryRouteReason.no_fault_code,),
            )
        if len(codes) > 1 and self._constraint_marker_pattern.search(normalized_query):
            return QueryRouteDecision(
                route=QueryRoute.hybrid_retrieval,
                fault_code=codes[0],
                reasons=(QueryRouteReason.extra_constraints,),
            )
        if len(codes) > 1:
            return QueryRouteDecision(
                route=QueryRoute.hybrid_retrieval,
                reasons=(QueryRouteReason.ambiguous_fault_code,),
            )

        code = codes[0]
        if code.isdigit() and not self._fault_marker_pattern.search(normalized_query):
            return QueryRouteDecision(
                route=QueryRoute.hybrid_retrieval,
                fault_code=code,
                reasons=(QueryRouteReason.numeric_code_without_marker,),
            )
        if self._has_extra_constraints(normalized_query, code):
            return QueryRouteDecision(
                route=QueryRoute.hybrid_retrieval,
                fault_code=code,
                reasons=(QueryRouteReason.extra_constraints,),
            )
        return QueryRouteDecision(
            route=QueryRoute.direct_fault_code,
            fault_code=code,
            reasons=(QueryRouteReason.exact_fault_code,),
        )

    def _has_extra_constraints(self, query: str, code: str) -> bool:
        remainder = self._code_pattern.sub("", query)
        remainder = self._punctuation_pattern.sub("", remainder)
        previous = None
        while previous != remainder:
            previous = remainder
            for phrase in self._allowed_phrases:
                remainder = remainder.replace(phrase, "")
        return bool(remainder)


class FaultCodeQueryRouter(DirectAnswerQueryRouter):
    pass
