# grounded-answering

## ADDED Requirements

### Requirement: 带引用的答案生成
生成 SHALL 仅基于检索到的上下文作答，并以结构化（JSON）形式输出答案片段及其引用的单元标识。模型 MUST NOT 引用不在本次召回集中的单元。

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
系统 SHALL 按单元类型分轨溯源：结构化轨（故障码/参数）以单元自带来源直接确定性溯源；非结构化轨（散文）对每个论断执行 groundedness 校验，校验不通过的论断 SHALL 被标注"未充分支撑"或剔除。

#### Scenario: 故障码答案确定性溯源
- **WHEN** 答案来自故障码精确命中
- **THEN** 答案直接携带该行自带的来源页码，无需额外校验

#### Scenario: 散文论断 groundedness 校验
- **WHEN** 答案的某散文论断引用了某散文块
- **THEN** 系统校验该块是否支撑该论断，不通过则标注或剔除

#### Scenario: 全部论断不通过则拒答
- **WHEN** 非结构化答案的所有论断均未通过 groundedness 校验
- **THEN** 系统拒答而非输出无支撑答案
