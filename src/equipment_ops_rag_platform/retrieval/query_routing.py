import re
from enum import StrEnum

from pydantic import BaseModel, Field


class QueryRoute(StrEnum):
    direct_faq = "direct_faq"
    direct_fault_code = "direct_fault_code"
    hybrid_retrieval = "hybrid_retrieval"


class QueryRouteReason(StrEnum):
    no_fault_code = "no_fault_code"
    ambiguous_fault_code = "ambiguous_fault_code"
    numeric_code_without_marker = "numeric_code_without_marker"
    extra_constraints = "extra_constraints"
    exact_faq = "exact_faq"
    exact_fault_code = "exact_fault_code"


class FAQEntry(BaseModel):
    faq_id: str
    question: str
    answer: str
    aliases: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()


class QueryRouteDecision(BaseModel):
    route: QueryRoute
    fault_code: str | None = None
    faq_id: str | None = None
    direct_answer: str | None = None
    reasons: tuple[QueryRouteReason, ...] = Field(default_factory=tuple)


class DirectAnswerQueryRouter:
    _code_pattern = re.compile(
        r"(?<![A-Za-z0-9])(?:[A-Za-z]{1,4}(?:[-_.]?[A-Za-z0-9]{1,5})+|\d{1,5})(?![A-Za-z0-9])"
    )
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

    def __init__(self, faq_entries: tuple[FAQEntry, ...] = ()) -> None:
        self._faq_entries = faq_entries

    def route(self, query: str) -> QueryRouteDecision:
        normalized_query = query.strip()
        faq_entry = self._match_faq(normalized_query)
        if faq_entry is not None:
            return QueryRouteDecision(
                route=QueryRoute.direct_faq,
                faq_id=faq_entry.faq_id,
                direct_answer=faq_entry.answer,
                reasons=(QueryRouteReason.exact_faq,),
            )

        codes = self._extract_codes(normalized_query)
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

    def _extract_codes(self, query: str) -> tuple[str, ...]:
        return tuple(
            match.group(0).upper().replace("_", "-")
            for match in self._code_pattern.finditer(query)
        )

    def _match_faq(self, query: str) -> FAQEntry | None:
        normalized_query = _normalize_direct_question(query)
        for entry in self._faq_entries:
            if normalized_query == _normalize_direct_question(entry.question):
                return entry
            if any(
                normalized_query == _normalize_direct_question(alias)
                for alias in entry.aliases
            ):
                return entry
        return None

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


def _normalize_direct_question(query: str) -> str:
    return DirectAnswerQueryRouter._punctuation_pattern.sub("", query).lower()
