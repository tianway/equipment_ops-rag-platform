## Why

当前平台已经能对设备手册进行可信问答，但制造工厂内部的点检、异常上报和维修派单仍依赖人工串联，RAG 证据、现场事实与工单状态也没有形成闭环。需要在保留现有问答入口的前提下，将可信 RAG、多任务 BERT 分诊和有状态 Agent 编排组合成一套面向单一工厂的设备运维与生产保障能力。

## Prerequisite

本变更依赖两个 RAG 变更按顺序完成并归档：先完成 `harden-rag-retrieval-scope`，再完成 `upgrade-offline-ingestion-with-mineru`。前者负责手册/版本真源、Milvus V2 版本化身份、统一 `ManualRetrievalScope`、全链路过滤和完整引用；后者负责 MinerU 主解析、真实页码与边界框、表格父子单元、Qwen-VL 异常替换和解析质量门。Agent 只消费二者交付的已发布知识能力，MUST NOT 再实现并行检索范围或文档解析链路。

## What Changes

- 保留现有知识问答 API，并将故障码查询、混合检索、引用与溯源能力暴露为 Agent 可复用的结构化知识工具。
- 新增工厂资产上下文，一台资产在 V1 绑定一本主维修手册；运行时通过前置变更的版本真源解析当前版本，并复用统一范围执行知识查询。
- 使用 LangGraph 构建按场景划分的点检 Agent 与异常处置 Agent，支持持久化状态、人工补充信息、断点恢复和显式场景交接。
- 使用共享的 LangChain `ChatQwen` 适配层统一 Qwen 调用、结构化输出和工具调用，并复用到现有 RAG 的答案生成、查询改写和散文 groundedness 判断；不用通用 Supervisor、Agent 群聊或自由规划替代确定性业务流程。
- 将既有多任务 BERT 模型作为外部故障分诊工具，同时输出故障大类、P0-P3 风险等级和候选处理部门；低置信度或规则冲突时保守转设备管理部门。
- 新增结构化点检、异常事实和维修工单数据，并由异常处置 Agent 自动补全工单、按粗粒度部门规则分发和跟踪恢复验证。
- 新增 Agent 运行、场景转移、工具调用、人工确认、BERT 分诊、RAG 证据和工单分发追踪与评测。
- V1 不接入真实 MES/EAM/IoT，不分配具体维修人员，不自动控制设备，不实现预测性维护或复杂检修排程。

## Capabilities

### New Capabilities

- `factory-asset-context`: 单一工厂内的设备资产、区域、型号及当前主维修手册绑定与解析。
- `agent-orchestration`: 基于 LangGraph 的场景路由、持久化状态、人工中断恢复、步骤上限和 Agent 交接。
- `inspection-agent`: 基于已审核点检模板执行点检、采集结构化结果并在发现异常时创建事件。
- `incident-response-agent`: 结合 BERT 分诊、RAG 证据、规则校验和人工反馈完成异常处置、工单自动补全、部门级分发与恢复验证。

### Modified Capabilities

- `grounded-answering`: Agent 生成的技术建议和工单技术内容必须绑定有效手册证据，并与现场操作事实分开记录。
- `tenant-access-control`: 将资产、点检、异常、工单和 Agent 运行状态纳入单工厂租户隔离与操作权限范围。
- `platform-observability`: 从单次 RAG 查询追踪扩展到 Agent 运行、场景转移、工具调用、人工确认和工单分发追踪。

## Impact

- 新增 Agent、资产、点检、异常和工单领域模块及 API；现有 `/query` 的请求响应、直接故障码路径、召回门槛、引用与溯源安全行为保持兼容。
- PostgreSQL 新增资产、点检模板与结果、异常事实、工单及 Agent checkpoint 相关存储；Milvus schema、路由、检索、重排、召回门槛、引用与溯源继续复用既有实现，本变更只统一 Qwen 模型调用适配，不修改这些 RAG 底层规则。
- 新增并锁定 LangChain、LangGraph、`langchain-qwq` 和持久化 checkpoint 依赖，通过项目端口隔离具体模型与框架；LangChain 消息、Document 和 Runnable 类型不进入 RAG/Agent 领域模型。
- 通过现有 `httpx` 和 `FaultTriageClassifier` 端口调用独立 BERT 推理服务，避免在主 API 进程直接加载 PyTorch；BERT 服务需恢复或重新训练可复现 checkpoint 后才能进行真实联调。
- Langfuse 继续作为统一可观测平台，不额外引入 LangSmith、Kafka、知识图谱或新的向量数据库。
