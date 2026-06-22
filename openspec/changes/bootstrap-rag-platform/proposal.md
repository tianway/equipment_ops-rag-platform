## Why

面向制造业设备运维的现场工人和工程师，查手册/SOP/故障码慢、老师傅经验难沉淀。本项目用公开设备手册做数据，搭一个工程质量足够"企业级"的设备运维 RAG 平台第一版——既解决"查手册问答"这一最易落地、价值清晰的场景，又为演进到"故障诊断助手"留好结构化数据接口。项目当前为空仓，本变更是从零搭建的奠基性变更。

定位：能力展示/简历级"企业级"项目。判定标准不是"用户满意度"，而是"懂行的人看了觉得作者会搞生产级 RAG"——因此刻意把工程深度（分层解析、混合检索、溯源、评测、可观测）作为重点，而非堆功能。

## What Changes

- 新增**异步可重跑、可增量**的入库管道：手册 PDF → 分层解析（廉价确定性解析为主、ML 解析、Qwen-VL 兜底难页，可插拔降级）→ **表格类型感知**（故障码表行级展开成独立结构化记录、参数表单独处理）→ 向量化 → 入 Milvus。
- 新增 **Milvus 混合检索**：dense + 内置 BM25 双路（RRF 起步，是否上加权由评测决定）+ bge-reranker-v2-m3 重排 + **故障码正则精确路径**（结构化精确命中，结构化/非结构化单元共存）+ small→big 检索粒度解耦。
- 新增**带溯源的生成**：Qwen-Plus 输出带 JSON 引用的答案；**双轨溯源**——结构化轨（故障码/参数）确定性溯源、零幻觉；非结构化轨（散文）引用 + groundedness 校验 + 召回门槛拒答。
- 新增**可切换模型层**：embedding/reranker（BGE-M3 + bge-reranker-v2-m3）自托管为独立服务（TEI/Infinity）；生成/视觉（Qwen-Plus/Qwen-VL）走百炼 API；上层逻辑不见 provider，配置驱动可切换。
- 新增**评测体系**：评测集（含故障码自动生成、带 gold 行）、RAGAS 忠实度/召回指标、故障码命中率、引用页码准确率，进 CI 做回归护栏。
- 新增**多租户鉴权**：FastAPI + JWT/OAuth2，租户级数据隔离。
- 新增**可观测**：Langfuse（RAG 链路/成本/评测）+ Prometheus/Grafana（系统指标）。
- 交付形态：FastAPI 异步服务 + Gradio 薄前端 + Docker Compose 一键拉起全套（标注 K8s-ready 留口）。

无 BREAKING（空仓奠基，无既有行为被破坏）。

## Capabilities

### New Capabilities
- `document-ingestion`: 异步可重跑/可增量的入库管道——上传、分层解析（含表格类型感知与故障码行级展开）、向量化、入库；产物落盘、幂等、版本钉死。
- `hybrid-retrieval`: Milvus 混合检索——dense+BM25 双路 RRF、bge-reranker 重排、故障码正则精确路径、异构单元共存、small→big。
- `grounded-answering`: 带溯源的生成——Qwen-Plus 带 JSON 引用作答、双轨溯源（确定性/引用+groundedness 校验）、召回门槛拒答。
- `model-serving`: 可切换模型层——BGE 自托管服务 + 百炼 Qwen API，provider 对上层透明，配置驱动切换，embedding 版本与索引绑定校验。
- `retrieval-evaluation`: 评测体系——评测集构建（含故障码 gold 行自动生成）、RAGAS+故障码命中率指标、CI 回归。
- `tenant-access-control`: 多租户鉴权——JWT/OAuth2 认证、租户级资源隔离。
- `platform-observability`: 可观测——Langfuse 链路/成本追踪 + Prometheus/Grafana 系统指标。

### Modified Capabilities
（无既有 spec，空仓奠基。）

## Impact

- 影响范围：全新建。新增 Python 3.11+ 项目骨架（FastAPI、arq、pydantic-settings、uv、ruff）。
- 存储/中间件：Milvus standalone、PostgreSQL、Redis。
- 模型服务：TEI/Infinity（自托管 BGE）、阿里云百炼 API（Qwen-Plus/Qwen-VL）。
- 外部依赖：依赖百炼 API（生成/视觉），架构上做成可插拔，断网可降级（纯开源解析、自托管模型）。
- 部署：Docker Compose 编排全套服务。
- 待核实（落地时查官方文档）：百炼具体模型 ID/版本（Qwen-Plus 写法为 "qwen-3.7plus"）、TEI 是否托管 reranker、Infinity OpenAI 兼容性、Milvus 内置 BM25/scalar 过滤的版本与语法、Langfuse 自托管方式。
