## Context

空仓奠基。目标是用公开设备手册搭一个工程质量足够"企业级"的设备运维 RAG 平台第一版，作为能力展示项目——判定标准是"懂行的人认为作者会搞生产级 RAG"。设备手册场景的特殊性（手册满是表格/故障码/接线图、满是字母数字标识符、答错涉安全需溯源、中文为主）决定了它不能照搬通用文档问答。

约束：无多机资源做模型横评；生成/视觉依赖外部百炼 API（需可降级）；具体模型 ID、第三方工具能力以官方文档为准。

## Goals / Non-Goals

**Goals:**
- 跑通脊柱闭环：手册 PDF → 分层解析 → Milvus 混合检索 → 带溯源生成 → 评测回归。
- 把领域差异化做实：手册表格/故障码的结构化解析-检索-溯源（行级展开）。
- 落地企业工程：异步可重跑增量入库、多租户鉴权、可观测、CI 评测护栏。
- 关键能力解耦成可切换/可插拔层（模型、视觉解析），支持降级。
- 为演进到"故障诊断助手"留结构化数据接口。

**Non-Goals:**
- 不做实时传感器/时序数据融合、预测性维护（第一版只做手册问答，诊断仅留口）。
- 不做模型多候选横向评测对比（资源所限，直接选定 BGE-M3 + bge-reranker-v2-m3）。
- 不做重型基础设施（K8s、Keycloak）；用 Docker Compose、JWT，标注可升级。
- 不投入正规前端（React/Next.js）；用 Gradio 薄前端，精力压后端深度。
- 不做设备层级知识建模（公开手册多为单设备，仅预留 metadata 字段）。

## Decisions

### 解析：分层置信度路由 + 表格类型感知
分层解析（廉价确定性解析为主 → ML 解析 → Qwen-VL 兜底难页），按页置信度路由；视觉层可插拔，不可用则降级纯开源解析。
- 为何不全量上视觉 LLM：贵/慢/不稳；按页路由 + batch 半价后，"大多数页走开源、难页才升级"是更有工程含金量的叙事。
- 表格分两类处理：**故障码表按行展开成独立结构化记录**（code/现象/原因/处理 + 来源），参数表作查表单元。整表当一个 chunk 会让目标行被淹没、生成串行——这是本项目的领域押注，且同时打通"精确检索 + 溯源 + 评测集自动生成"三件事。

### 检索：Milvus 一套承载 + 双路 RRF + 重排 + 故障码精确路径
- 选 Milvus standalone：dense + 内置 BM25 + scalar 精确过滤 + metadata 一套系统承载，省去单养 ES、避免跨库同步。故障码精确查找也用 scalar 过滤实现。
- 双路（dense + BM25）必须都要：设备手册满是型号/备件号/端子号等字母数字标识符，embedding 会把它们糊掉，BM25 不可替代。
- 融合先 **RRF**：dense 与 BM25 分数量纲不可比（"同体系"不改变这一点），RRF 只看排名、零调参、稳。**是否上加权融合交给评测决定**——这正是评测驱动工程决策的活案例。
- 重排：bge-reranker-v2-m3，召回要广（双路候选集）、重排要精（top-k）。
- 故障码走正则精确路径（精度高、零成本），复合查询/LLM 路由留口。
- small→big：小块检索、父段生成、溯源指向小块。

### 生成与溯源：双轨
- 生成用 Qwen-Plus，**结构化 JSON 输出**答案片段 + 引用 chunk_id（机器可校验，优于行内 [n] 标记）；兜底：schema 校验 + 重试。
- **双轨溯源**：结构化轨（故障码/参数）= 带出处的查表，零幻觉，无需 LLM judge；非结构化轨（散文）= 引用 + groundedness 校验（LLM-as-judge，与评测的忠实度指标同一套机制）+ 召回门槛拒答。
- 为何自实现溯源：换 Qwen 后无 Claude 那种内置 page_location citations；自实现"chunk 级溯源 + 校验"反而是更有说服力的工程展示。

### 模型层：可切换 + 混合部署
- 按能力抽象接口（Embedder/Reranker/ChatLLM/VisionParser），上层不见 provider，配置驱动。
- 混合部署：embedding/rerank（BGE）**自托管**（高频、便宜、评测随便跑、数据不出域），生成/视觉（Qwen）走**百炼 API**（省 GPU）；各能力独立可切换。
- ChatLLM 一接口两角：生成 + groundedness judge（同模型不同 prompt）；judge 若拦不准可单独换更强档。
- **embedding 是粘的**：选定 BGE-M3 即长期承诺；模型标识写进索引元数据，启动校验"当前模型==建库模型"，不一致即阻断/提示重建。

### 工程栈
FastAPI（异步、OpenAPI）+ 自写薄编排（核心逻辑握在手里、可展示，不用 LangChain 一把梭）+ arq（纯 asyncio 异步管道，与 FastAPI 一致）+ Redis + PostgreSQL（多租户/任务状态/评测结果/故障码结构表）+ TEI/Infinity（自托管 BGE）+ Langfuse（RAG 链路/成本）+ Prometheus/Grafana + RAGAS + Gradio 薄前端 + Docker Compose。

## Risks / Trade-offs

- [百炼 API 依赖/可用性/限流] → 模型层做成可插拔，断网降级（纯开源解析 + 自托管模型），生成不可用时至少能返回检索结果与来源。
- [故障码/表格解析准确率是项目成败关键，但 PDF 表格解析本就是难点] → 分层 + 视觉兜底 + 用评测集量化解析质量，别靠肉眼。
- [embedding 选定后换模型代价极大（全量重建）] → 版本钉死 + 索引元数据校验，杜绝"顺手升级"破坏线上。
- [自写薄编排省了框架但增加自研量] → 仅核心差异化自写，边缘件（PDF 解析、Milvus 客户端、RAGAS）用现成库。
- [groundedness judge 用 Qwen-Plus 可能拦不准] → judge 角色可单独切更强档（Max）；judge 逻辑与评测忠实度指标复用，可量化其有效性。
- [arq 无 Flower 式现成看板] → 队列可观测由 Langfuse + Prometheus 覆盖。
- [Docker Compose 非生产级编排] → 够展示规模；标注 K8s-ready 留口。

## Open Questions

- 百炼具体模型 ID/版本（Qwen-Plus 写法 "qwen-3.7plus" 待映射到确切 ID）、Qwen-VL 具体型号。
- TEI 是否同时托管 reranker；否则 reranker 用 Infinity 或 FlagEmbedding 自起服务。
- Milvus 内置 BM25 / scalar 过滤的版本要求与具体语法。
- Qwen 稳定出 JSON 的机制（response_format json_schema / function-calling）。
- 廉价解析层与 ML 解析层的具体选型（PyMuPDF/pdfplumber/Camelot vs docling/marker）及置信度阈值定法——落地时以小批手册实测定。
