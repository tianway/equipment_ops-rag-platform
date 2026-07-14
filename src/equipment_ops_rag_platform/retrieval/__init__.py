from equipment_ops_rag_platform.domain import RetrievalScopeViolation
from equipment_ops_rag_platform.retrieval.context_expansion import (
    ExpandedContextHit,
    expand_small_to_big,
)
from equipment_ops_rag_platform.retrieval.query_routing import (
    DirectAnswerQueryRouter,
    FaultCodeQueryRouter,
    QueryRoute,
    QueryRouteDecision,
    QueryRouteReason,
    extract_fault_code_candidates,
)
from equipment_ops_rag_platform.retrieval.reranking import (
    RerankedRecallHit,
    rerank_fused_hits,
)
from equipment_ops_rag_platform.retrieval.rrf import (
    FusedRecallHit,
    FusionStrategy,
    RecallChannel,
    RecallHit,
    fuse_recall_hits,
    reciprocal_rank_fusion,
    weighted_score_fusion,
)
from equipment_ops_rag_platform.retrieval.scope import (
    RetrievalScopeResolver,
    ScopeResolution,
    ScopeResolutionReason,
)

__all__ = [
    "DirectAnswerQueryRouter",
    "ExpandedContextHit",
    "FaultCodeQueryRouter",
    "FusedRecallHit",
    "FusionStrategy",
    "QueryRoute",
    "QueryRouteDecision",
    "QueryRouteReason",
    "RecallChannel",
    "RecallHit",
    "RerankedRecallHit",
    "RetrievalScopeResolver",
    "RetrievalScopeViolation",
    "ScopeResolution",
    "ScopeResolutionReason",
    "expand_small_to_big",
    "extract_fault_code_candidates",
    "fuse_recall_hits",
    "reciprocal_rank_fusion",
    "rerank_fused_hits",
    "weighted_score_fusion",
]
