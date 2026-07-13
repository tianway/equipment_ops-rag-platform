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
当召回为空或最高相关分低于阈值时，系统 SHALL 拒答并提示"手册中未找到相关内容"，MUST NOT 在无支撑时强行作答。

#### Scenario: 无相关内容时拒答
- **WHEN** 召回为空或最高相关分低于阈值
- **THEN** 系统返回拒答提示而非编造答案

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
