## 1. 数据模型与约束

- [x] 1.0 使用项目现有 `uv` 流程新增 `asyncpg`，装配可复用的 FastAPI PostgreSQL 连接池并保持 store/repository 依赖异步连接协议
- [x] 1.1 在 PostgreSQL schema 中新增 `faq_entries` 单表自关联模型，包含状态、标准化问法、主 FAQ 指针、答案、手册范围、来源、revision、生效时间和审计字段
- [x] 1.2 添加主 FAQ/关联问法字段 CHECK、同租户复合自外键、发布问法部分唯一索引和查询索引，并阻止删除仍被引用的主 FAQ
- [x] 1.3 补充 schema 测试，验证单表结构、租户内自关联、发布问法唯一性和主从字段约束

## 2. FAQ 领域与 PostgreSQL 访问

- [x] 2.1 定义 FAQ 状态、主 FAQ/关联问法模型、匹配结果和 `FAQRepository` 协议，复用一个确定性问题标准化函数
- [x] 2.2 实现 PostgreSQL FAQ repository，以单次租户内自连接查询按 `normalized_question` 返回命中记录及主 FAQ
- [x] 2.3 实现 `FAQMatcher`，校验匹配记录与主 FAQ状态、生效时间、`manual_id` 和关系不变量，并为未命中或不适用返回明确原因
- [x] 2.4 添加 repository/matcher 测试，覆盖主问题、关联问法、跨租户、关联问法链、停用、待复核、过期和手册范围

## 3. FAQ 管理与发布

- [x] 3.1 实现受 JWT 保护、限定当前租户的 FAQ 创建、修改、查询、发布和停用接口或服务，并定义读取、编辑、发布 scopes
- [x] 3.2 在发布事务中校验标准化问法冲突、主 FAQ答案和来源、关联问法直接指向已发布同租户主 FAQ，并记录操作人、时间和递增 revision
- [x] 3.3 添加管理接口/服务测试，覆盖权限拒绝、跨租户拒绝、冲突发布失败、主 FAQ停用和审计字段更新

## 4. 查询路由与回答接线

- [x] 4.1 为查询请求和 `QueryService` 增加可选 `manual_id`，保持未传参数的现有客户端兼容
- [x] 4.2 将 FAQ 匹配接在会话改写之后、故障码路由之前；有效唯一命中直出，未命中、不适用或 PostgreSQL 异常时回落现有故障码/完整 RAG 管道
- [x] 4.3 移除 `DirectAnswerQueryRouter` 的进程内 FAQ 数据职责，保留现有故障码确定性规则及其测试行为
- [x] 4.4 将主 FAQ `sources` 转换为现有 `QueryCitation`，确保 FAQ答案原样返回且不调用 LLM
- [x] 4.5 补充查询服务和 API 测试，覆盖主问题/关联问法直出、手册范围不符、FAQ 存储故障降级、故障码继续直出和一般问题继续走完整 RAG

## 5. 来源失效与可观测性

- [x] 5.1 发布主 FAQ时校验来源 Milvus 单元属于当前租户、匹配手册版本且未被 supersede
- [x] 5.2 在手册版本切换或来源单元替代流程中，将受影响已发布主 FAQ标记为 `review_required`，失败时显式中止版本切换或入库任务
- [x] 5.3 在 QueryTrace/Langfuse metadata 中记录 FAQ 路由、命中记录 ID、主 FAQ ID、答案 revision 和回退原因
- [x] 5.4 添加来源更新与追踪测试，覆盖来源有效发布、来源失效待复核、失效处理失败和 FAQ 路由元数据

## 6. 验证

- [x] 6.1 运行 Ruff 和 FAQ、查询、PostgreSQL、入库相关 focused pytest，修复本变更引入的问题
- [x] 6.2 运行完整 pytest，确认原有故障码直出、混合检索、多租户和会话行为无回归
- [x] 6.3 使用 OpenSpec 严格校验本变更，并核对未新增 FAQ 向量索引、ORM 或 `asyncpg` 以外的外部依赖
