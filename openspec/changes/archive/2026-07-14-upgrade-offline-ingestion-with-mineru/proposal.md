## Why

当前离线入库虽然能串起 PDF 解析、切块、增量 diff、embedding 和 Milvus 写入，但原始文件直接进入 Redis、任务状态缺少持久化阶段与租户归属校验，解析结果又将散文压平成第 1 页文本，跨页表格、视觉修正版替换和异常记录隔离均未形成可靠闭环。`harden-rag-retrieval-scope` 会先解决手册身份、版本快照与安全发布；在 Agent 使用这些知识证据前，还需要把解析入口和入库运行链路升级为可复现、可追踪、可验收的生产级底座。

## What Changes

- 本变更依赖 `harden-rag-retrieval-scope` 完成并归档，直接消费其手册注册表、`staging` 版本、Milvus V2 和安全发布协议；二者都完成前，`add-manufacturing-ops-agents` 不进入实现。
- **BREAKING INTERNAL**：上传 API 不再把完整文件字节放入 arq/Redis payload；原始 PDF 先流式写入持久文件存储，队列只传递租户、入库任务、文档引用和内容哈希。
- PostgreSQL 入库任务记录成为公开状态真源，按租户查询并返回排队、解析、规范化、向量化、索引、发布及失败阶段；Redis 只负责执行队列，不再决定对外任务归属和最终状态。
- 以独立、固定版本的 `mineru-api` 作为 PDF 主解析服务，V1 使用本地模型的 `pipeline + auto`；主应用通过既有 HTTP 客户端调用，不把 MinerU 及其模型依赖装入 API/worker 镜像。
- 消费 MinerU 稳定的 `content_list.json`，建立包含内容类型、1 基页码、边界框、标题层级、章节路径、表格来源、解析后端和版本的规范化文档块；禁止直接把 Markdown 或整篇文本作为唯一切块输入。
- 散文先按章节和真实来源组成父段，再使用独立的 `langchain-text-splitters` 在父段内做中英文标点感知的递归切分；切分结果仍转换为项目自己的检索单元并保留精确页码、边界框和 small-to-big 关系。参数表、故障码表和普通表格均保留，不再静默丢弃未知表格。
- 初版关闭 MinerU 的跨页表格自动合并，保留逐页片段和来源页码，再由确定性领域规则合并相邻同结构片段；无法高置信合并的故障码表进入视觉异常路径。
- 保留现有百炼 Qwen-VL，但仅对 MinerU 质量门未通过的页或逻辑表做定向重解析；视觉结果通过同一规范化与质量检查后替换失败块，禁止与原结果直接追加或全量双跑。
- Qwen-VL 不可用或二次检查失败时，关键故障码表阻止暂存版本发布；普通散文异常块可以隔离并标记降级，但只有剩余页面完整度满足确定性发布条件时才允许继续。
- 增加整文档 MinerU 产物缓存和视觉异常缓存，缓存键包含输入指纹、解析器/模型版本、后端、配置与提示词 schema 版本，保证重复入库结果可复现。
- 为 worker 增加显式并发、任务超时、依赖就绪和失败恢复配置；为上传增加 PDF 类型、空文件和可配置大小限制，避免大文件同时驻留在 API 与 Redis 内存。
- 将真实公开手册样本落成可运行解析评测，比较现有解析器与 MinerU 的页码、文本块、故障码行、跨页表格、延迟和资源占用；页码映射错误、无效故障行入索引和静默丢表均作为零容忍失败。
- 在迁移验收通过后移除默认的 PyMuPDF/pdfplumber/Camelot + 全页 Qwen-VL 主链；仅保留受控回滚开关，不使用 LangChain/LangGraph 编排确定性入库流程，`langchain-text-splitters` 只作为无状态切分工具使用。

## Capabilities

### New Capabilities

无；本变更升级现有离线入库、观测和评测能力。

### Modified Capabilities

- `document-ingestion`: 将文件交接、任务状态、MinerU 主解析、Qwen-VL 异常替换、精确来源、表格隔离和解析缓存纳入正式入库契约。
- `platform-observability`: 增加入库阶段、解析后端、质量门、视觉升级、缓存、隔离、耗时和资源指标，并禁止记录原始文档内容。
- `retrieval-evaluation`: 增加基于真实手册页的解析质量与入库发布回归门禁，确保改解析器不会破坏检索来源和故障码单元。

## Impact

- 影响上传 API、arq payload、入库任务 repository、worker 配置与健康检查、解析器端口、规范化文档模型、表格处理、切块、parse cache 和版本发布前校验。
- 新增独立 MinerU 服务、模型目录和解析产物卷；主项目不直接新增 MinerU Python 依赖，继续使用已有 `httpx` 调用服务。
- 通过项目现有 `uv` 方式新增并锁定轻量 `langchain-text-splitters` 依赖；不为离线入库引入 LangChain Agent、Retriever、DocumentLoader 或 LangGraph 运行时。
- PostgreSQL 与 Milvus 的手册/版本身份和安全切版直接复用前置变更；本变更不再定义第二套版本或检索范围规则。
- Qwen-VL 继续使用既有百炼 provider 和凭证配置，但从默认页解析器收敛为有原因、有缓存、有成本上限的异常路径。
- 更新 `add-manufacturing-ops-agents` 的前置门禁：只有检索范围加固与本变更的离线入库升级均完成、验收并归档后，才开始 Agent 业务代码实现。
