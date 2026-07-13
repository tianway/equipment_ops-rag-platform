## Context

平台以 `GroundedQueryService` 为查询装配点，具备 FAQ 与故障码确定性直出、dense+BM25、RRF、重排、small-to-big、召回门槛、生成、引用校验和后验溯源。`harden-rag-retrieval-scope` 先把手册版本真源、统一检索范围、Milvus V2 版本身份和完整引用加固为可复用知识底座；`upgrade-offline-ingestion-with-mineru` 再保证知识单元由可验收的 MinerU 主解析链产生，并携带真实页码、边界框和可靠表格结构。本变更不重复实现这两类能力。现有会话存储只适合查询改写，不能承载点检、异常和工单事实。

本变更服务于一家制造工厂，使用一个 `tenant_id` 表示该工厂。用户仍可直接使用 RAG 知识问答；当用户显式开始点检或上报异常时，进入有状态场景工作流。利益相关方包括一线操作员、设备管理部门、机械/电气/自动化等维修部门和安环部门。

另一个既有项目包含中文 BERT 共享编码器和故障大类、P0-P3 风险等级、处理部门三个分类头。其标签体系可以直接服务异常分诊，但当前可检查目录没有可复现 checkpoint，且代码与开发总结中的部分优化描述不完全一致，因此本设计只定义稳定的推理服务契约；真实联调前必须恢复或重新训练并重新验证模型。

## Prerequisite

实施顺序固定为 `harden-rag-retrieval-scope` → `upgrade-offline-ingestion-with-mineru` → 本 Agent 变更；前两个变更都必须完成实现、迁移验收、严格校验并归档。

Agent 依赖 `harden-rag-retrieval-scope` 交付的：

- PostgreSQL 手册注册表与当前版本解析；
- `ManualRetrievalScope(tenant_id, manual_id, manual_version_id)`；
- 故障码、dense、BM25、父块、FAQ 与证据回读的统一范围实现；
- 包含完整手册版本身份的引用和证据复核能力。

Agent 同时依赖 `upgrade-offline-ingestion-with-mineru` 交付的：

- MinerU 主解析与真实页码、边界框、章节和块标识；
- 故障码、参数和普通表格的确定性父子单元及持久化解析问题；
- Qwen-VL 仅处理异常页/表格的替换式兜底与关键内容失败关闭；
- 基于 47 个真实手册页的解析质量门和可安全发布结果。

任一前置条件未满足时，只允许评审本设计，不得开始 Agent 业务代码实现。

## Goals / Non-Goals

**Goals:**

- 保持现有 `/query` 行为和可信问答链兼容，并为 Agent 提供结构化手册证据工具。
- 用 LangGraph 实现点检和异常处置两个场景 Agent，支持状态持久化、人工中断恢复、有限循环和显式交接。
- 用共享 LangChain 适配层统一 Qwen、工具与结构化输出，并复用到现有 RAG 的答案生成、查询改写和散文 groundedness 判断，不让框架类型侵入领域核心。
- 将资产绑定到一本主维修手册，并复用前置变更的当前版本解析与全链路范围检索。
- 将 BERT 分诊、确定性安全规则、RAG 证据、Qwen 交互和部门路由组合为可解释工单闭环。
- 自动填写工单并只分发到粗粒度责任部门；不分配具体维修人员。
- 将 LangGraph 执行状态与 PostgreSQL 正式业务事实分开保存，并提供幂等和审计能力。

**Non-Goals:**

- 不支持集团级多工厂层级；一个租户即一家工厂。
- V1 不支持一台资产绑定多本同时生效手册。
- 不接入真实传感器流、MES、EAM、ERP 或 IoT 平台。
- 不做预测性维护、剩余寿命预测、复杂检修排程、备件优化或个人派单。
- 不自动控制设备，也不由 Agent 最终决定停机、复产或高风险操作。
- 不采用自由 Supervisor、Agent 群聊、辩论、动态 Agent 创建、知识图谱或新的消息总线。
- 不用 LangChain 重写已经验证的 FAQ/故障码路由、Milvus 检索、RRF、重排、small-to-big、召回门槛、引用白名单与溯源规则；只替换 Qwen provider 调用、提示词装配、类型化输出和单次模型调用重试。

## Decisions

### 1. 一个租户表示一家工厂，资产直接绑定一本主维修手册

新增 `assets`，最小字段为 `tenant_id`、`asset_code`、名称、型号、区域、`primary_manual_id` 和状态，并对 `(tenant_id, asset_code)` 建唯一约束。资产只绑定稳定 `manual_id`，不复制容易过期的当前版本字段；Agent 场景必须携带 `asset_id`，由服务端调用前置变更的 `RetrievalScopeResolver` 解析实时当前版本。用户和 LLM 不能自由选择其他资产手册。

V1 采用直接字段而不是 `asset_manual_bindings` 多对多表，是因为演示和面试范围只需要一本当前维修手册。未来出现操作手册、维修手册并行检索时再迁移到关联表。

### 2. 知识问答保留为 RAG 服务，真正的场景 Agent 只有点检和异常处置

现有 `/query` 继续调用 `GroundedQueryService`，不为了“多 Agent”增加额外循环。顶层 `FactoryOpsGraph` 只处理显式的“开始点检”和“上报异常”入口；点检发现异常后通过结构化 handoff 进入异常处置。班组交接 V1 是从未关闭异常和未完成工单生成的确定性汇总，不单独算 Agent。

相比一个自由路由的 Supervisor，这种设计更容易解释、测试和限制权限，也避免普通问答被错误切换为有副作用的业务场景。

### 3. LangGraph 管有状态流程，LangChain 管模型、工具与结构化输出

顶层使用 `StateGraph`，业务 `case_id` 同时作为 checkpoint `thread_id`。场景图使用确定性节点完成资产解析、阈值判断、规则路由和数据库写入；只在补全自然语言信息、生成下一步低风险检查和组织工单草稿时调用 Qwen。

LangGraph checkpoint 保存节点执行位置、待补充问题和临时结果；PostgreSQL 的资产、点检、异常事实与工单表是正式 system-of-record。checkpoint 不能代替业务表，聊天消息也不能直接作为已确认事实。

需要现场输入或高风险确认时使用动态 `interrupt()`；所有可能在 interrupt 前后重跑的写操作必须幂等。每个异常处置最多进行三轮“建议检查—等待反馈”，达到上限后转人工或工单，禁止无限循环。

### 4. Qwen 通过 LangChain 适配，但继续藏在项目端口之后

使用一个共享的 `ChatQwen` 工厂和基础设施适配器统一百炼/Qwen 客户端、超时、提示词模板与结构化输出，但适配器必须实现项目端口并返回项目 Pydantic 模型。RAG 与 Agent 领域层不得依赖 LangChain 的 `AIMessage`、`Document` 或 `Runnable`；`AgentChatModel` 继续作为场景图使用的薄端口。

现有 RAG 只迁移三个明确的模型调用点：答案生成返回既有 `GeneratedAnswer`，查询改写返回既有 `QueryRewriteResult`，散文证据判断返回既有 `GroundednessJudgement`。FAQ/故障码确定性路由、dense+BM25、RRF、重排、small-to-big、召回门槛以及 `validate_generated_answer_citations()`、`validate_answer_provenance()` 保持项目自定义实现；直接故障码命中仍绕过生成和 groundedness 模型调用。

结构化输出落地前必须针对项目实际百炼兼容端点对 `json_mode` 与 `function_calling` 做契约测试，不预设其完整支持 `json_schema`；选择通过类型校验、中文字段、异步调用和错误处理测试的一种方式后锁定版本与方法。重试只包裹单次模型调用和结构化解析，最多总计两次尝试，不重跑检索、数据库写入或整条 LangGraph 节点。

迁移利用既有端口做装配替换，不在生产中长期双跑两套答案。若兼容性回归未通过，可将装配切回现有 HTTP provider；任何适配器输出仍必须经过既有引用与 provenance 两道安全校验。

### 5. 从查询服务抽出结构化知识工具，而不是让 Agent 解析最终答案

新增共享知识端口，至少提供：

- `answer_question`：现有最终问答行为；
- `retrieve_manual_evidence`：接收前置变更的 `ManualRetrievalScope`，返回重排后的版本化证据；
- `lookup_fault_code`：接收同一范围并精确查询；
- `validate_evidence_refs`：复用前置变更的证据复核，额外确认引用仍对应资产绑定手册。

`GroundedQueryService` 与 Agent 工具复用同一个检索实现。Agent 不允许调用 `/query` 后再从自然语言答案反向解析证据。

### 6. Agent 只负责把资产绑定转换为既有检索范围

`AssetKnowledgeContextResolver` 先在租户内读取资产及其 `primary_manual_id`，再委托前置变更的 `RetrievalScopeResolver` 得到当前 `ManualRetrievalScope`。后续故障码、dense、BM25、父单元和引用能力全部调用前置变更交付的共享实现；Agent change 不拼接 Milvus filter，也不缓存 `manual_version_id`。手册绑定缺失、当前版本不可用或资产不属于当前租户时，场景显式失败或要求人工补齐，不跨手册猜测。

### 7. 点检模板是已审核结构化数据，RAG 只负责解释

新增 `inspection_templates`、点检项及其手册来源、输入类型、单位、上下限与必填规则。点检 Agent 加载模板、展示表单、校验完整性并保存 `inspection_runs/results`。LLM 不在每次运行时临时生成完整点检清单，以免遗漏强制项。

任一必填项越界或被明确标记异常时，Agent 幂等创建 `incident`，并传递资产、异常项、读数、操作员说明和模板来源。正常点检直接完成。

### 8. BERT 是外部分诊工具，不是 Agent

定义 `FaultTriageClassifier` 端口，并通过现有 `httpx` 调用独立 BERT 推理服务，避免主 API 进程加载 PyTorch/Transformers。服务契约输入报修文本，输出三个带置信度的结果：`fault_type`、`risk_level`、`department`，以及模型版本。

BERT 不负责最终根因、维修步骤、停机决策或工单事实。服务不可用、输出 schema 非法或置信度不足时，异常处置仍可使用 RAG 辅助排查，但工单部门转设备管理部门并标记人工复核。真实联调前必须恢复或重新训练 checkpoint，并基于去重测试集重新记录三任务指标与置信度校准结果。

### 9. 部门使用六个粗粒度类别加一个兜底

V1 标准部门为：机械维修、电气维修、自动化/仪表、设备与公辅、工艺/质量、安环；设备管理部门作为低置信度、无法判断或跨专业冲突时的兜底。

原 BERT 十个部门标签通过稳定映射归并到六类，不立即重训分类头：

| BERT 原标签 | 标准部门 |
|---|---|
| 机械维修 | 机械维修 |
| 电气维修 | 电气维修 |
| 自动化/仪表、自动化工程师 | 自动化/仪表 |
| 公辅/设备维修、设备保养、设备保养/备件管理 | 设备与公辅 |
| 工艺/设备工程师、质量/工艺/设备 | 工艺/质量 |
| 安全/EHS | 安环 |

自动分发条件为：资产信息完整、部门映射唯一、部门置信度达到经验证集校准的阈值、且没有高风险规则冲突。否则统一分发到设备管理部门。阈值不在设计阶段拍脑袋固定。

### 10. 安全规则只允许保守升级

对冒烟、起火、漏电、人员受伤、急停失效等强风险信号使用确定性规则。规则可以提升 BERT 风险等级、增加安环协作或要求立即人工确认，但模型与 LLM 都不能降低规则判定的风险。

Agent 只给出信息收集和低风险检查建议。停机、复产、带电、拆机等动作必须由有权限人员确认，系统不调用设备控制接口。

### 11. 工单由异常处置 Agent 自动补全，确定性路由器负责部门分发

工单至少包含异常来源、资产、故障现象、BERT 分类与置信度、已完成检查、候选原因、建议措施、安全要求、知识证据、现场事实、责任部门和路由原因。无法从证据确认的字段保留为空或标记待确认，不允许模型补造。

`DepartmentRouter` 根据归并后的 BERT 部门、风险规则和兜底策略返回部门。`WorkOrderService` 使用 `(tenant_id, incident_id)` 唯一约束幂等创建工单；重试返回已有工单而不是重复派发。部门内部如何分配具体人员不在本系统范围。

工单完成不直接关闭异常。必须记录恢复运行、关键检查结果和有权限人员确认后，异常才能进入 `verified/closed`。

### 12. 统一区分知识证据和现场事实

定义统一 `EvidenceRef`，至少支持 `manual_unit`、`faq`、`inspection_reading`、`operator_statement`、`alarm_event` 和 `work_order_result`。其中 `manual_unit` 与 `faq` 直接封装前置变更的版本化知识引用，不另造简化 ID；手册技术建议必须通过前置变更的证据复核。现场状态必须引用结构化事实及采集时间/确认人。对话历史仅用于交互上下文，不能自动升级为已确认现场事实。

### 13. 权限、追踪与评测按业务动作扩展

新增最小 scopes：`inspection:run`、`incident:manage`、`work-order:create`、`work-order:dispatch`、`incident:verify`。所有业务表和工具调用强制携带 `tenant_id`，资产过滤下推到 repository。

Langfuse 继续作为统一追踪平台，新增 Agent run、场景转移、节点、工具调用、BERT 模型版本与结果、RAG 证据、interrupt、人工确认和工单分发事件。不额外引入 LangSmith。

评测同时保留现有 RAG 指标，并新增点检必填项完成率、异常信息提取准确率、BERT 三任务指标、工单字段完整率、部门路由准确率、重复工单率、无证据建议率、高风险拦截率和场景交接正确率。

## Risks / Trade-offs

- [按场景拆成多个 Agent 仍可能被误解为模块改名] → 只把具有独立状态、工具权限、人工中断和 handoff 的点检/异常流程称为 Agent；问答与交接保持普通服务。
- [BERT 历史指标不可复现或数据增强导致泛化偏高] → 恢复 checkpoint 后重新运行去重测试与置信度校准；未验证前不把历史文档指标作为现状声明。
- [BERT 外部服务增加一次网络调用] → 使用同步短请求、超时与断路式保守降级；不引入消息队列和独立模型平台。
- [一资产一本手册过于简化] → 满足 V1 演示；未来通过关联表扩展，不在当前范围提前增加多文档决策复杂度。
- [LLM 生成的点检项或工单字段可能遗漏/编造] → 点检项来自已审核模板，工单使用结构化 schema，技术字段必须有证据，无证据字段留空。
- [interrupt 恢复导致副作用重复执行] → 所有业务写操作使用唯一键和幂等服务；中断前不执行不可重试的外部动作。
- [自动部门分发误派] → 仅在置信度校准、映射唯一和规则无冲突时自动分发；其他情况统一进入设备管理部门。
- [LangChain/Qwen 集成仍处于演进期且百炼兼容端点能力可能不同] → 锁定 `langchain-qwq` 与结构化输出方法，通过项目端口隔离，并以真实端点契约测试覆盖 `json_mode`/`function_calling`、异步、超时、非法输出和有界重试。
- [统一模型适配引入现有 `/query` 回归] → 只迁移三个模型调用点，保持直接故障码与检索/安全规则不变，运行 `/query`、查询改写、引用和 provenance 回归；失败时通过既有端口切回原 HTTP 装配。
- [范围过大影响面试可讲性] → 按资产与知识底座、两个场景 Agent、评测三阶段实施，明确排除真实企业系统集成和设备控制。
- [两项 RAG 前置变更延后 Agent 开发] → 先稳定证据生产、来源、检索范围和引用契约，避免 Agent state、工具和工单证据二次迁移。

## Migration Plan

1. 先完成并归档 `harden-rag-retrieval-scope`，确认手册版本真源、V2 集合、统一范围、完整引用和跨手册回归全部通过。
2. 再完成并归档 `upgrade-offline-ingestion-with-mineru`，确认真实来源、三类表格、异常视觉兜底和 47 页解析质量门全部通过。
3. 锁定 LangChain/Qwen 兼容版本和结构化输出方法，在既有端口后迁移 RAG 三个模型调用点并完成 `/query` 安全回归。
4. 增加资产表，将资产绑定到稳定 `manual_id`，并通过既有 `RetrievalScopeResolver` 解析当前版本。
5. 在既有范围检索、来源准确单元与版本化引用之上抽出 Agent 结构化知识 tools，不修改底层解析和过滤规则。
6. 增加业务表、LangGraph checkpoint 和显式场景 API，先在关闭自动分发的模式下运行。
7. 接入点检 Agent 和异常处置 Agent，使用 fake BERT 端口完成确定性测试。
8. 恢复或重新训练外部 BERT checkpoint，部署简单 `/predict` 服务并完成真实联调与阈值校准。
9. 开启部门级自动分发，观察误派、低置信度和重复工单指标。
10. 增加班组交接汇总、Agent 全链路追踪和端到端场景评测。

回滚时关闭 Agent 场景入口和自动分发开关，保留业务数据；现有 `/query` 与 RAG 入口继续工作。资产手册过滤属于安全收紧，不因 Agent 回滚而撤销。

## Open Questions

- 实现前需恢复或重新训练 BERT checkpoint，并确认推理服务的模型版本和置信度校准结果；这不改变端口契约。
- 演示数据优先选择一条自动包装/装配产线及一本公开设备手册，最终资产名称和点检模板在实现阶段确定。
- `ChatQwen`、checkpoint PostgreSQL 适配器的精确版本，以及百炼端点采用 `json_mode` 还是 `function_calling`，在依赖落地时依据官方兼容信息和真实契约测试锁定。
