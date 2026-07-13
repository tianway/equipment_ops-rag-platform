## Context

当前查询链路在会话改写后由 `DirectAnswerQueryRouter` 依次尝试进程内 FAQ 精确匹配、故障码确定性直出，其他问题进入 Milvus dense+BM25、融合、重排、生成与溯源管道。生产装配没有向路由器注入 FAQ，PostgreSQL 也没有 FAQ 数据模型，因此现有 `FAQEntry` 只是未落地的内存能力。

FAQ 属于人工审核的确定性知识：需要编辑、发布、停用、租户隔离、版本和审计，权威数据适合放 PostgreSQL；Milvus 继续承载从手册解析得到的检索单元。项目现有原则是保守短路、数据层租户过滤、答案带来源以及不确定时进入完整 RAG，本设计必须保持这些约束。

## Goals / Non-Goals

**Goals:**

- 用一张 PostgreSQL 表承载主 FAQ 与关联问法，答案只维护一份。
- 将 FAQ 精确匹配接入查询改写之后、故障码路由之前。
- 只在唯一、已发布、适用范围明确且来源有效时直出，否则保守回落。
- 复用现有租户上下文、引用响应和 Langfuse 查询追踪。
- 支持手册更新后使关联 FAQ 进入待复核状态，避免旧答案静默直出。

**Non-Goals:**

- V1 不做 FAQ 向量检索、相似度直出或自动生成关联问法。
- V1 不实现多级审批、完整历史版本表或内容回滚。
- V1 不重构项目现有租户标识、会话存储、故障码路由或 Milvus collection；仅补齐 `asyncpg` PostgreSQL 驱动和连接池装配，不引入 ORM。
- V1 不允许跨租户共享 FAQ；需要共享时显式复制到目标租户。

## Decisions

### 1. PostgreSQL 是 FAQ 权威数据源，Milvus 不参与 V1 FAQ 匹配

FAQ 需要事务、唯一约束、状态和审计，使用 PostgreSQL `faq_entries` 保存。查询通过标准化问法做等值匹配，不依赖 embedding、reranker 或 LLM。相比直接写入 Milvus，这能明确发布边界并避免仅凭语义相似错误短路；相比配置文件或进程内常量，它支持多实例一致性和在线管理。

未来若需要语义 FAQ 召回，Milvus 只能保存已发布 PostgreSQL 数据的可重建投影，不能成为权威数据源；语义候选是否允许直出须另行评测和设计。

项目当前已有 PostgreSQL schema 和 `fetch`/`fetchval`/`execute` 异步连接协议，但没有生产驱动。V1 新增 `asyncpg` 并在 FastAPI lifespan 中创建/关闭连接池；repository 和 store 仍依赖项目协议而非具体 `asyncpg.Connection`，每次请求从池中短暂借用连接。选择 `asyncpg` 是因为其原生 asyncio 连接池及参数占位符接口与现有协议一致，可避免引入 ORM 和额外映射层。

### 2. 单表自关联表示主 FAQ 与关联问法

新增 `faq_entries`，核心字段如下：

| 字段 | 约束与含义 |
|---|---|
| `id` | UUID 主键 |
| `tenant_id` | TEXT，沿用当前 JWT、会话和 Milvus 查询边界中的字符串租户标识 |
| `question` | 原始用户问法 |
| `normalized_question` | 应用层用同一确定性函数生成的匹配键 |
| `canonical_faq_id` | 可空自外键；空表示主 FAQ，非空表示关联问法并直接指向主 FAQ |
| `answer` | 仅主 FAQ 非空 |
| `status` | `draft`、`published`、`disabled`、`review_required` |
| `manual_id` / `manual_version` | 仅主 FAQ可设置；空 `manual_id` 表示租户通用 |
| `sources` | 仅主 FAQ保存的 JSONB 来源列表，元素含 `unit_id`、`page_numbers`、`manual_id`、`manual_version` |
| `revision` | 当前记录内容版本，更新时递增 |
| 生效时间与审计字段 | `valid_from`、`valid_until`、创建/更新/发布人及时间 |

关联问法不复制答案、来源或适用范围，查询命中后解析到主 FAQ。使用 `(tenant_id, canonical_faq_id)` 复合自外键阻止跨租户引用；发布逻辑要求目标记录本身没有 `canonical_faq_id`，从而禁止关联问法链和循环。

对已发布记录建立 `(tenant_id, normalized_question)` 部分唯一索引，主问题和关联问法共享同一匹配命名空间。草稿可暂时冲突，但冲突记录不能同时发布。

### 3. 生命周期由主 FAQ 和关联问法共同控制

主 FAQ 与关联问法都可以独立处于草稿、发布或停用状态。关联问法只有在自身和主 FAQ 都为 `published`、时间有效时才能命中；主 FAQ 被停用或标记 `review_required` 后，其全部关联问法自动失效，无需批量更新。

发布主 FAQ时必须验证答案非空、租户归属、匹配键唯一、适用范围和来源；发布关联问法时必须验证同租户主 FAQ 已发布、目标不是关联问法、匹配键唯一，并禁止保存独立答案和来源。物理删除不是正常生命周期操作，主 FAQ存在关联问法时使用外键 `ON DELETE RESTRICT` 阻止删除。

### 4. FAQ 存储访问与路由规则分层

新增 `FAQRepository` 协议及 PostgreSQL 实现，负责按租户和标准化问法取数；新增 `FAQMatcher` 负责标准化、解析主 FAQ并判断状态、时间和手册范围。查询服务负责整体编排，不让现有正则路由器直接执行 SQL：

```text
鉴权 tenant_id
  → 会话改写
  → FAQMatcher.match(tenant_id, rewritten_query, manual_id)
      → 唯一有效命中：FAQ 直出
      → 未命中/不确定/存储失败：现有故障码路由
          → 故障码直出或完整 RAG
```

FAQ 查询失败只记录错误和回退原因，不阻断现有查询能力。现有 `DirectAnswerQueryRouter` 中的进程内 FAQ 职责在实现时移出，故障码规则保持原行为。

### 5. V1 使用可选 `manual_id` 判定适用范围

查询 API 和服务协议增加可选 `manual_id`。主 FAQ 的 `manual_id` 为空时视为租户通用；非空时只在请求当前手册相同时直出。请求没有手册上下文时，只允许租户通用 FAQ命中，不能在多个设备答案间猜测。

`manual_version` 用于发布校验、来源失效和追踪；V1 不要求客户端必须传版本，也不改变完整 RAG 的手册过滤行为。更细的厂家、型号和固件条件留待后续以明确需求扩展，避免 V1 使用难以验证的自由 JSON 条件驱动直出。

### 6. FAQ 直出沿用手册引用，并增加路由追踪元数据

主 FAQ `sources` 必须能转换为现有 `QueryCitation(unit_id, page_numbers)`；设备知识 FAQ 没有有效来源时不能发布。直出不调用 LLM，其溯源是人工审核答案到手册单元的确定性绑定。

QueryTrace metadata 记录 `route=direct_faq`、`matched_faq_id`、`canonical_faq_id`、`canonical_revision` 和匹配原因。未直出时记录 `faq_fallback_reason`，例如未命中、手册范围不符、待复核或存储不可用，便于解释查询路径。

### 7. 手册变更显式使 FAQ 待复核

FAQ 发布时校验 `sources` 指向当前租户、当前手册版本且未被 supersede 的 Milvus 单元。手册版本切换或相关单元被替代时，入库编排必须找到受影响的已发布主 FAQ并更新为 `review_required`；该步骤失败时入库任务显式失败或保持旧版本未切换，不能静默留下已知失效的直出答案。

V1 查询热路径不为每次 FAQ 命中同步访问 Milvus，以免 FAQ 直出反而增加跨存储延迟和故障耦合；一致性由发布校验、入库失效和手册范围判断共同维护。

## Risks / Trade-offs

- [单表包含两种记录角色，部分字段为空] → 使用数据库 CHECK、复合自外键和发布服务校验明确主 FAQ/关联问法不变量。
- [标准化规则变化可能导致已有匹配键失效或冲突] → 标准化函数版本化；升级时先离线重算并报告冲突，再切换版本。
- [PostgreSQL 查询增加热路径延迟] → 先用带索引的单次自连接查询验证实际延迟；FAQ 规模和查询量证明需要后再使用现有 Redis 做版本化缓存，不在 V1 提前引入缓存一致性复杂度。
- [PostgreSQL 暂时不可用] → FAQ 层失败开放到现有故障码/RAG 管道并记录追踪；不返回可能过期的未知缓存答案。
- [跨 PostgreSQL 与 Milvus 无法使用单库事务] → 发布前验证来源，手册切换时先完成 FAQ 失效；失败显式中止，不把跨库一致性伪装成原子事务。
- [相同问法在不同设备下存在不同答案] → V1 通过 `manual_id` 限定；没有明确手册上下文时只允许租户通用 FAQ直出。
- [仅保存当前 revision 无法完整回滚] → V1 通过审计字段和查询追踪满足定位；出现正式审计/回滚需求后再新增 append-only revision 表。

## Migration Plan

1. 新增 `faq_entries` 表、约束和索引；空表迁移不影响现有查询。
2. 实现 repository、matcher 和受保护的 FAQ 管理/发布服务，先通过集成测试验证租户隔离、冲突和来源校验。
3. 在查询 API 增加可选 `manual_id`，接入 FAQ 匹配和追踪；未配置 FAQ repository 时保持现有路由行为。
4. 接入手册变更导致 FAQ `review_required` 的失效流程，并完成端到端测试。
5. 按租户录入并发布少量人工审核 FAQ，观察命中、回退、延迟和错误直出指标后扩大使用。

回滚时先停用全部 FAQ 或关闭 FAQ matcher 装配，使请求全部回到原有路由；保留表和数据便于恢复，不需要回滚 Milvus 数据。

## Open Questions

- 实现前需确认 FAQ 管理接口使用哪些具体 JWT scopes；建议至少区分读取、编辑与发布权限。
- 当前项目内 PostgreSQL 租户列同时存在 UUID 与 TEXT，本变更按查询运行时边界使用 TEXT；后续若统一租户主键，应作为独立迁移处理。
