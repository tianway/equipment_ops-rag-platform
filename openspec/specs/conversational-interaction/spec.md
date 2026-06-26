# conversational-interaction Specification

## Purpose
TBD - created by archiving change bootstrap-rag-platform. Update Purpose after archive.
## Requirements
### Requirement: 上下文感知的查询改写
系统 SHALL 在路由与检索之前，仅当查询依赖会话历史时，用历史将其改写为独立查询；已独立或话题转移的查询 SHALL 原样直通。改写器 MUST NOT 向独立查询注入历史上下文，且 MUST 保留查询中的故障码字面，以免下游精确路径无法抽取。

#### Scenario: 指代/省略查询被改写
- **WHEN** 当前查询含指代或省略、依赖上文（如"那 E06 呢"）
- **THEN** 系统用会话历史将其补成独立查询（如"E06 故障码怎么处理"），再进入路由

#### Scenario: 独立/话题转移查询直通
- **WHEN** 当前查询自带完整语义、与上文无关
- **THEN** 系统不改写、原样进入路由，不将上文实体注入该查询

### Requirement: 会话历史防火墙
会话历史 SHALL 仅用于查询改写，MUST NOT 作为答案的事实来源。每条事实论断 SHALL 由当轮新检索的单元支撑并经既有溯源校验，系统 MUST NOT 依据对话记忆作答。

#### Scenario: 追问答案重新检索并溯源
- **WHEN** 用户就上文话题追问
- **THEN** 系统对改写后的独立查询重新检索、重新溯源作答，而非复述对话记忆

### Requirement: 会话历史管理
系统 SHALL 以"滑动窗口 + 滚动摘要"管理会话历史：保留最近 N 轮逐字；仅当轮次滑出窗口时，将其增量并入一份保留关键实体（故障码/设备/章节/结论）的摘要。窗口与摘要 SHALL 仅用于查询改写。

#### Scenario: 窗口内逐字、窗口外滚动摘要
- **WHEN** 会话轮次超出滑动窗口
- **THEN** 最早滑出的轮次被增量并入实体摘要，最近 N 轮仍逐字保留，二者一并作为改写背景

### Requirement: 会话存储与隔离
系统 SHALL 按租户、用户、会话存储多轮会话；会话数据 SHALL 遵循多租户隔离，一个租户 MUST NOT 访问另一租户的会话。

#### Scenario: 会话按租户隔离
- **WHEN** 某租户用户访问会话历史
- **THEN** 系统仅返回该租户该用户的会话，不返回他租户会话

