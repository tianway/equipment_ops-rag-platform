# hybrid-retrieval Specification

## Purpose
TBD - created by archiving change bootstrap-rag-platform. Update Purpose after archive.
## Requirements
### Requirement: 双路混合检索与 RRF 融合
检索 SHALL 同时执行 dense 向量召回与 BM25 关键词召回，并以 RRF 融合两路排名产生候选集。融合策略 SHALL 可配置，便于后续以评测对比 RRF 与加权融合。

#### Scenario: 语义查询双路召回融合
- **WHEN** 用户提交一条自然语言查询
- **THEN** 系统执行 dense 与 BM25 两路召回并用 RRF 融合为统一候选集

#### Scenario: 标识符精确命中靠 BM25
- **WHEN** 查询包含型号/备件号等字母数字标识符
- **THEN** BM25 路精确召回含该标识符的单元并参与融合

### Requirement: 重排
系统 SHALL 用 cross-encoder 重排器（bge-reranker-v2-m3）对融合候选集逐对打分，取最终 top-k 供生成。重排 SHALL 可对异构单元（散文块与故障码行）统一打分。

#### Scenario: 候选集重排取 top-k
- **WHEN** 融合候选集形成后
- **THEN** 重排器对候选逐对打分并返回精度更高的 top-k

### Requirement: 确定性直出判定与查询路由
查询路由 SHALL 在会话改写后先做租户内 FAQ 确定性匹配，再执行故障码确定性直出判定。唯一、已发布、时间有效、适用范围明确且来源有效的 FAQ SHALL 直接返回主 FAQ 审核答案及引用，不经 LLM 生成。未命中 FAQ、FAQ 不确定或 FAQ 存储失败时，系统 SHALL 保守进入现有故障码判定；可由结构化故障码记录确定性回答的查询 SHALL 按 code 精确命中对应行及邻近行短路返回。所有直出未命中或查询带额外语义约束的情况 SHALL 进入完整混合检索（dense+BM25 → RRF → 重排 → top-k → 生成）。直出判定 SHALL 保守触发，FAQ 能力失败 MUST NOT 阻断现有查询管道。

#### Scenario: FAQ 精确命中优先直出
- **WHEN** 改写后问题唯一命中当前租户有效 FAQ 且查询手册上下文满足其适用范围
- **THEN** 系统直接返回主 FAQ 审核答案和来源引用，不执行故障码查询、混合检索或 LLM 生成

#### Scenario: FAQ 不确定时回落
- **WHEN** FAQ 未命中、已停用、待复核、范围不明、来源失效或 PostgreSQL 查询失败
- **THEN** 系统记录回退原因并继续现有故障码判定或完整混合检索，不返回不确定 FAQ 答案

#### Scenario: 纯故障码查询直出
- **WHEN** FAQ 未命中且查询仅为故障码、或“故障码 + 其含义/处理”这类可由记录直接回答的问法
- **THEN** 系统按 code 精确命中对应行及邻近行，短路返回结构化结果，不经 LLM 生成

#### Scenario: 故障码 + 额外约束走完整管道
- **WHEN** FAQ 未命中且查询含故障码但附带表格列无法覆盖的约束（如“E05 一直清不掉怎么办”）
- **THEN** 系统不短路，进入完整混合检索；故障码行经向量索引仍可被召回并参与重排

#### Scenario: 无故障码的症状描述走完整管道
- **WHEN** FAQ 未命中且查询为自然语言症状描述、不含故障码
- **THEN** 系统走 dense+BM25 → RRF → 重排完整路径

### Requirement: 异构单元共存与类型透传
索引 SHALL 同时容纳散文块、故障码行、参数行等异构单元；故障码行 SHALL 既可被语义召回也可被精确命中。每个返回单元 SHALL 透传其类型，供生成与溯源按轨别处理。

#### Scenario: 故障码行双通道可达
- **WHEN** 系统建立索引
- **THEN** 同一故障码行既存在于向量索引（可语义召回）又可按 code 精确查找
