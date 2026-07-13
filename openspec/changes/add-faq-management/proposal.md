## Why

当前 FAQ 仅以进程内 `FAQEntry` 形式存在，生产装配没有数据来源、发布状态、租户隔离、适用范围和来源校验，无法作为可运营、可追溯的确定性回答能力。需要在不破坏现有故障码直出与完整 RAG 兜底的前提下，将人工审核 FAQ 纳入统一查询体系。

## What Changes

- 新增 PostgreSQL FAQ 权威数据模型，使用单表自关联：主 FAQ 保存答案、适用范围和来源，其他真实问法通过 `canonical_faq_id` 指向主 FAQ。
- 新增 FAQ 草稿、发布、停用和待复核生命周期，并在发布时校验问法唯一性、租户归属、主 FAQ 关系和来源有效性。
- 在查询改写之后、现有故障码路由之前增加租户内 FAQ 精确匹配；只有唯一、已发布、适用范围明确且来源有效的结果可以确定性直出。
- FAQ 未命中、冲突、过期、范围不明确、来源失效或存储不可用时，保守回落现有故障码或完整 RAG 管道。
- FAQ 直出返回手册来源引用，并记录命中问法、主 FAQ、答案版本、路由结果和回退原因。
- V1 不引入 FAQ 向量检索；仅新增 `asyncpg` 作为现有 PostgreSQL schema 和异步连接协议的生产驱动。Milvus 继续承载手册检索单元，后续如需语义 FAQ 匹配，只作为 PostgreSQL 已发布数据的可重建投影。

## Capabilities

### New Capabilities

- `faq-management`: FAQ 单表自关联数据模型、生命周期、发布校验、精确匹配、适用范围、来源失效和租户隔离。

### Modified Capabilities

- `hybrid-retrieval`: 查询路由增加 FAQ 确定性匹配层，并规定所有不确定或失败情况回落现有故障码/混合检索管道。
- `grounded-answering`: FAQ 直出答案纳入带来源的确定性回答与溯源约束。

## Impact

- PostgreSQL schema 将新增 `faq_entries` 表及查询、唯一性和自关联索引/约束。
- 查询服务将新增 FAQ repository/matcher 依赖，并调整确定性路由顺序；现有故障码和完整 RAG 行为保持兼容。
- 查询追踪将增加 FAQ 路由元数据；API 继续返回答案与引用，新增 `asyncpg` 作为 PostgreSQL 连接池驱动，不引入 ORM 或其他外部服务。
- 后续需要管理端或受保护接口维护和发布 FAQ，并复用现有 JWT 租户上下文与权限范围。
