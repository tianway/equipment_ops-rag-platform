# equipment_ops-rag-platform

面向制造业设备运维手册的企业级 RAG 平台样板。项目目标是跑通“公开设备手册 PDF → 分层解析 → Milvus 混合检索 → 带溯源作答 → 评测回归”的闭环，并突出设备手册场景里的表格、故障码、版本、租户隔离和拒答安全。

## 架构

主链路按能力拆分，核心编排不依赖 LangChain：

- API：FastAPI，提供健康检查、上传入库任务、查询问答、Prometheus 指标。
- 入库：arq + Redis 后台任务，串起解析路由、表格处理、small→big 切块、增量 diff、parse cache、embedding、Milvus 写入。
- 检索：Milvus standalone 同时承载 dense、BM25 sparse、code 标量过滤和租户分区；查询走 direct code 短路或 dense+BM25→RRF/weighted→rerank→small→big。
- 生成与溯源：百炼 Qwen 生成结构化 JSON，引用必须落在召回 chunk 内；结构化单元走字段比对，散文单元走 groundedness judge，失败则拒答。
- 模型层：BGE-M3 embedding 与 bge-reranker-v2-m3 自托管；生成用 Qwen-Plus，视觉/文档解析默认 Qwen-VL OCR。
- 观测与评测：Prometheus/Grafana 指标，Langfuse trace 接口，分桶评测与 baseline 回归护栏。

## 前置依赖

- Python 3.11+
- uv
- Docker / Docker Compose
- 百炼 API Key

## 环境配置

项目只提交 `.env.example`，本地密钥放在 `.env`，该文件已被 `.gitignore` 忽略。

```bash
cp .env.example .env
```

`.env` 至少配置：

```env
EQUIPMENT_OPS_BAILIAN_API_KEY=your-bailian-api-key
EQUIPMENT_OPS_AUTH_JWT_SECRET=change-this-secret
```

本地 `uv run` 会读取 `.env`。Docker Compose 的 `api` 和 `worker` 也读取同一个 `.env`，同时通过 `environment` 覆盖容器内服务主机名，例如 `postgres`、`redis`、`milvus-standalone`、`tei-embedder`、`tei-reranker`。

## 本地模型权重准备

TEI embedding/reranker 默认从本地 `./models/` 离线挂载权重，`models/` 已被 `.gitignore` 忽略，不入库。

MinerU 固定为 `3.4.4` 的 CPU `pipeline + auto` 服务，模型同样只从本地目录挂载：

```bash
hf download opendatalab/PDF-Extract-Kit-1.0 --revision ed6b654c018d742e65a17671e379c5e6ecc87ec9 --include "models/Layout/PP-DocLayoutV2/*" "models/MFR/pp_formulanet_plus_m/*" "models/MFR/unimernet_hf_small_2503/*" "models/OCR/paddleocr_torch/*" "models/TabCls/paddle_table_cls/*" "models/TabRec/SlanetPlus/*" "models/TabRec/UnetStructure/*" --local-dir ./models/mineru-pipeline
```

固定 47 页真实 A/B 已通过，`EQUIPMENT_OPS_INGESTION_PARSER_BACKEND` 默认是 `mineru`。设为 `shadow` 时旧链继续发布、MinerU 只记录隔离对比结果；回滚时改回 `legacy` 并重启 worker，已发布的当前版本和 MinerU 缓存都不变。Qwen-VL 只处理异常页或表格裁剪，可用 `EQUIPMENT_OPS_VISION_FALLBACK_ENABLED=false` 完全关闭联网兜底；关键表异常会失败关闭，不会低置信入库。

单机完整栈默认将 MinerU 限为单任务、2 CPU、5 GiB，并把处理窗口降为 4 页、ONNX 线程限为 `1/1`；这是为 PostgreSQL、Milvus、TEI 和查询 API 保留资源，配置变更同时写入解析缓存指纹。MinerU 官方建议系统内存至少 16 GiB；Docker 可用内存低于该值时应优先扩容，不能用放宽质量门替代资源约束。

真实评测使用两本哈希固定的公开中文手册，共 47 页；PDF 仅用于本地验证，不随仓库分发。执行 `uv run python scripts/run_real_parse_ab.py --base-url http://localhost:8003` 可复验，CI 只校验已审核的固定离线产物并明确提示真实 MinerU/Qwen 未在 CI 运行。

本地解析抽样使用哈希固定的公开中文手册，不提交原 PDF：

```bash
uv run python scripts/prepare_public_manual_samples.py
```

embedder 权重：

```bash
hf download MahradHosseini/bge-m3-onnx-int8 --local-dir ./models/bge-m3-int8
```

TEI 要求 ONNX 文件名为 `model.onnx`，该仓库 onnx 文件名为 `model_quantized.onnx`，需重命名为 `./models/bge-m3-int8/model.onnx`。

reranker 权重：

```bash
hf download onnx-community/bge-reranker-v2-m3-ONNX onnx/model_int8.onnx config.json tokenizer.json tokenizer_config.json special_tokens_map.json --local-dir ./models/bge-reranker-int8
```

TEI 要求 ONNX 文件名为 `model.onnx`，需将 `./models/bge-reranker-int8/onnx/model_int8.onnx` 重命名为 `./models/bge-reranker-int8/onnx/model.onnx`。

本地默认使用精简参数：`OMP_NUM_THREADS=2`、`--tokenization-workers 2`、`--max-batch-tokens 1024`、`--max-client-batch-size 4`。生产环境可通过 `EQUIPMENT_OPS_TEI_OMP_THREADS`、`EQUIPMENT_OPS_TEI_TOKENIZATION_WORKERS`、`EQUIPMENT_OPS_TEI_MAX_BATCH_TOKENS`、`EQUIPMENT_OPS_TEI_MAX_CLIENT_BATCH` 调大。

## 本地启动

安装依赖：

```bash
uv sync
```

启动 API：

```bash
uv run equipment-ops-api
```

启动 worker：

```bash
uv run arq equipment_ops_rag_platform.worker.WorkerSettings
```

本地模式默认连接 `localhost` 上的 PostgreSQL、Redis、Milvus、TEI embedding、TEI reranker。

## Compose 启动

基础服务和应用：

```bash
docker compose up --build
```

TEI embedding/reranker 是端到端闭环必需服务，默认随栈启动。监控服务默认不启动；需要 Prometheus/Grafana 时显式打开 profile：

```bash
docker compose --profile monitoring up --build
```

主要端口：

- API: `http://localhost:8000`
- Gradio UI: `http://localhost:7860`
- Prometheus: `http://localhost:9093`
- Grafana: `http://localhost:3000`

## API 示例

受保护接口需要 Bearer JWT，payload 至少包含 `sub` 和 `tenant_id`，签名密钥来自 `EQUIPMENT_OPS_AUTH_JWT_SECRET`。

提交入库任务：

```bash
curl -X POST http://localhost:8000/ingestion/jobs \
  -H "Authorization: Bearer <jwt>" \
  -F "file=@manual.pdf"
```

查询入库状态：

```bash
curl http://localhost:8000/ingestion/jobs/<job_id> \
  -H "Authorization: Bearer <jwt>"
```

查询问答：

```bash
curl -X POST http://localhost:8000/query \
  -H "Authorization: Bearer <jwt>" \
  -H "Content-Type: application/json" \
  -d '{"query":"E05 故障怎么处理？","session_id":"demo-session"}'
```

## 测试与评测

代码检查：

```bash
uv run ruff check .
```

单元与 smoke 测试：

```bash
uv run pytest
```

OpenSpec 校验：

```bash
openspec validate bootstrap-rag-platform --strict
```

部署用 `requirements.txt` 由 `uv.lock` 导出，更新依赖后使用同一命令刷新：

```bash
uv export --no-emit-project --no-hashes --no-dev --format requirements-txt -o requirements.txt
```

公开手册 smoke 会构建评测指标并通过 `tests/fixtures/evaluation/public_manual_baseline.json` 执行 baseline 回归护栏。评测相关能力集中在 `src/equipment_ops_rag_platform/evaluation/`。
