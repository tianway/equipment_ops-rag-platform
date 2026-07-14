# grounded-answering Specification

## Purpose
TBD - created by archiving change bootstrap-rag-platform. Update Purpose after archive.
## Requirements
### Requirement: 带引用的答案生成
生成 SHALL 仅基于检索到的上下文作答，并以结构化（JSON）形式输出答案片段及其引用的单元标识。模型 MUST NOT 引用不在本次召回集中的单元。本要求适用于经 LLM 生成的答案（语义路径，含引用故障码/参数单元的情形）；精确码命中的答案直接由记录组装，不经本生成路径。

#### Scenario: 生成带引用答案
- **WHEN** 检索返回 top-k 上下文且达到作答门槛
- **THEN** 系统输出带 JSON 引用（指向召回单元）的答案

#### Scenario: 拒绝凭空引用
- **WHEN** 模型输出引用了不在召回集中的单元标识
- **THEN** 系统校验失败并剔除或标注该引用，不将其当作有效来源

### Requirement: 召回门槛拒答
当召回为空或最高相关分低于当前配置阈值时，系统 SHALL 拒答并提示“手册中未找到相关内容”，MUST NOT 在无支撑时强行作答。阈值 SHALL 以配置方式注入并记录其适用的 reranker 模型版本和评测基线；切换 reranker 或评测分布明显变化时 MUST 重新校准，不得静默沿用未经验证的常量。每次门槛判断 SHALL 追踪最高分、生效阈值和最终决定。

#### Scenario: 无相关内容时拒答
- **WHEN** 召回为空或最高相关分低于当前配置阈值
- **THEN** 系统返回拒答提示而非编造答案，并记录最高分与生效阈值

#### Scenario: 达到已校准阈值时继续生成
- **WHEN** 最高重排分达到当前 reranker 对应的已校准阈值
- **THEN** 系统允许进入生成阶段，并在追踪中记录阈值版本和通过决定

#### Scenario: 更换 reranker 后重新校准
- **WHEN** 配置切换到尚未建立对应阈值基线的 reranker 模型版本
- **THEN** 系统阻止以旧阈值完成生产切流或保持安全拒答配置，直到新基线验收通过

### Requirement: 引用包含完整版本证据身份
系统 SHALL 为 LLM 生成、FAQ 直出和故障码直出的每条引用返回可独立定位的 `tenant_id`、`manual_id`、`manual_version_id`、`document_id`、版本化 `unit_id`、`logical_unit_id` 和页码。`unit_id` SHALL 指向具体版本的物理证据实体，MUST NOT 只表示跨版本逻辑身份；已有答案主体字段 SHALL 保持兼容，新增证据字段以扩展方式返回。

#### Scenario: LLM 答案携带版本化引用
- **WHEN** 系统基于当前手册版本的召回上下文生成答案
- **THEN** 每条有效引用都包含与本次范围一致的租户、手册、版本、文档和物理单元身份

#### Scenario: 确定性直出使用同一引用结构
- **WHEN** FAQ 或故障码路径直接组装答案
- **THEN** 响应使用与生成路径相同的完整版本证据字段，而不是只返回 code、页码或裸单元标识

### Requirement: 引用范围与版本复核
系统 SHALL 在引用成员校验和论断支撑校验前，验证每条引用属于本次 `ManualRetrievalScope`，并使用相同租户、手册、版本和物理单元身份回读证据。范围字段缺失、身份不一致、实体不存在或已不满足所声明版本状态时，该引用 MUST 被判为无效；系统 MUST NOT 删除范围条件后重试。持久化证据在后续被 Agent 或其他流程复用前 SHALL 执行相同复核。

#### Scenario: 拒绝候选集中的异范围引用
- **WHEN** 引用的 `unit_id` 出现在候选数据中但其租户、手册或版本与本次查询范围不同
- **THEN** 系统将该引用判为无效并记录范围校验失败，MUST NOT 进入后续 groundedness 判定

#### Scenario: 证据回读保持完整范围
- **WHEN** 系统按引用重新读取证据实体
- **THEN** 读取条件同时包含租户、手册、手册版本和物理单元身份，返回实体必须逐项一致

#### Scenario: 旧版本持久化引用被识别
- **WHEN** 已保存引用所指向的版本不再是手册当前版本
- **THEN** 系统明确返回“历史版本证据”或“需要复核”状态，MUST NOT 将其冒充当前版本证据继续自动执行

### Requirement: 双轨溯源
系统 SHALL 按每条论断所引用单元的类型选择校验方式（后验定轨，而非检索前预路由）：引用结构化单元（故障码/参数）的论断 SHALL 以确定性字段比对校验（论断须为所引记录字段内容所支撑），无需 LLM-judge——为使比对确定，来自结构化单元的论断 SHALL 引用其字段内容而非自由改写；引用散文单元的论断 SHALL 经 LLM-judge groundedness 校验。校验不通过的论断 SHALL 被标注"未充分支撑"或剔除；全部论断不通过则拒答。精确码命中的答案直接由记录组装、不经生成，其溯源即记录自带来源，是结构化校验的退化特例。

#### Scenario: 结构化引用走确定性字段比对
- **WHEN** 某论断引用故障码/参数单元
- **THEN** 系统以字段比对校验该论断是否被记录字段支撑，不调用 LLM-judge

#### Scenario: 散文引用走 groundedness 校验
- **WHEN** 某论断引用散文单元
- **THEN** 系统以 LLM-judge 校验该单元是否支撑该论断，不通过则标注或剔除

#### Scenario: 全部论断不通过则拒答
- **WHEN** 答案的所有论断均未通过校验
- **THEN** 系统拒答而非输出无支撑答案

#### Scenario: 精确码命中直接组装
- **WHEN** 答案来自故障码精确命中
- **THEN** 答案直接由记录组装并携带该行来源，不经生成与校验

### Requirement: FAQ 确定性答案溯源
FAQ 直出答案 SHALL 来自已发布主 FAQ 的审核内容，并携带该 FAQ 绑定的当前手册单元与页码引用。系统 SHALL 在查询追踪中记录实际命中问法、主 FAQ、主答案 revision、路由结果和回退原因；FAQ 直出 MUST NOT 调用 LLM 改写答案内容。

#### Scenario: FAQ 直出携带手册引用
- **WHEN** 唯一有效 FAQ 通过精确匹配确定性直出
- **THEN** 响应包含主 FAQ 审核答案及其绑定手册单元和页码引用

#### Scenario: FAQ 路由可追踪
- **WHEN** FAQ 命中或因状态、范围、来源、冲突或存储错误而回落
- **THEN** 查询追踪记录 `matched_faq_id`、`canonical_faq_id`、答案 revision 或明确的回退原因
