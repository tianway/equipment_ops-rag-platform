## 0. 实现约束（开始任何 task 前必读）

> 完整项目级约定见 `openspec/project.md`；但 apply 阶段只注入本 change 的 artifact，故核心硬约束在此重申，**实现必须遵守**：
> - **模型**：生成/视觉用百炼 Qwen（Qwen-Plus / Qwen-VL），**禁止 Claude/Anthropic API 或 `anthropic` SDK**；embedding/rerank 用自托管 BGE；模型一律藏能力接口（Embedder/Reranker/ChatLLM/VisionParser）后。
> - **依赖**：用 uv（不用 conda）、`uv.lock` 锁定、导出 requirements.txt；不擅自加依赖；编排不依赖 LangChain 全家桶；商品化边缘件借库并藏端口后、差异化/安全核心自写。
> - **Git**：每完成一个 task 即 commit（中文、简洁清晰、说清做了什么）；每完成一个阶段 push 到远端 GitHub；v1 大版本完成且确认无误后从 dev 向 main 提 PR。
> - **编码**：注释用中文、简洁讲"为什么"；中文文件 UTF-8；Windows 用 pwsh。
> - **安全心法**：拿不准 → 倒向"最不静默误导"的路（解析升级 / 拒答 / 改写不注入 / 直出落完整管道）；静默错 > 显性失败。
> - **求证**：涉及模型 ID / API / 框架 / 版本先查官方文档核实、不臆断（如**百炼 Qwen 具体模型 ID**）；改完实际运行 / 测试 / 验证；CI 护栏不得绕过。

## 1. 项目骨架与基础设施

- [x] 1.1 初始化 Python 3.11+ 项目（uv 管理虚拟环境与依赖、ruff 配置、目录结构）；用 uv.lock 锁定，并以 `uv export --format requirements-txt` 导出 requirements.txt 供部署
- [x] 1.2 引入 FastAPI、arq、pydantic-settings，建立配置驱动的 settings（含各能力 provider 选择项）
- [x] 1.3 编写 Docker Compose，拉起 Milvus standalone、PostgreSQL、Redis
- [x] 1.4 配置结构化日志与基础健康检查接口

## 2. 可切换模型层（model-serving）

- [x] 2.1 定义按能力抽象接口：Embedder / Reranker / ChatLLM / VisionParser（上层不见 provider）
- [x] 2.2 用 TEI/Infinity 自托管 BGE-M3 与 bge-reranker-v2-m3，纳入 Compose，实现 Embedder/Reranker 客户端
- [x] 2.3 实现 ChatLLM（Qwen-Plus 百炼）与 VisionParser（Qwen-VL 百炼）客户端，核实并固定模型 ID/版本
- [x] 2.4 实现 provider 配置驱动切换；ChatLLM 支持"生成"与"judge"两种调用
- [x] 2.5 实现 embedding 模型标识写入索引元数据 + 启动/检索前一致性校验（不一致即阻断）；作为版本三元组兼容性检查的一轴，stale 单元标记、不自动重建

## 3. 数据模型与存储

- [x] 3.1 设计 Postgres schema：租户、文档登记、入库任务状态、评测结果（应用层 system-of-record；故障码数据归 Milvus，不在此另存）
- [x] 3.2 设计 Milvus collection：dense 向量 + BM25/sparse + scalar 字段（code 等）+ metadata（来源/类型/embedding 模型）；故障码展开行作为带 code 标量字段的 entity，精确查找用 `code==` 标量过滤、语义召回用其向量
- [x] 3.3 定义统一单元数据模型（散文块/故障码行/参数行）与不可变来源元数据、small→big 父子关系、版本三元组（源手册版本/解析器版本/embedding 模型版本）与 superseded 标记

## 4. 异步入库管道（document-ingestion）

- [x] 4.1 实现上传接口与 arq 任务派发，返回任务标识、可查状态
- [x] 4.2 实现分层解析与升级路由：结构分诊（解析前）+ 产物体检（解析后，含表结构合理性）决定升级；故障码表拿不准保守升级；v1 先两层（廉价+VLM）、中间 ML 层据解析质量集决定是否补；视觉层可插拔降级；记录解析路径与升级原因
- [x] 4.3 实现表格类型感知与故障码表处理：表头同义词词典 + code 列内容信号双信号识别故障码表/参数表（不确定则升级 VLM）；跨页表按"开表状态机 + 拼接判据"整体处理（剔重复表头、合并跨页断行）；行级展开为结构化记录；入库前行级校验（可配置 code 模式 + ≥1 内容字段非空，不合格隔离）；参数表作查表单元
- [x] 4.4 实现 small→big 切块与来源元数据钉死
- [x] 4.5 实现向量化与写入：所有单元（含故障码展开行）写入 Milvus；故障码行携带 code 标量字段，精确查找与语义召回共用同一份数据
- [x] 4.6 实现幂等与内容寻址增量 diff：身份=内容哈希+稳定 unit_id（扛页码偏移/移动）；分轨 diff（故障码按 code 键保谱系、散文按哈希集合）；在 small→big 树上复用（留向量+刷新位置/父子）、复用以 embedding 版本一致为前提；移除单元标记 superseded 不硬删
- [x] 4.7 构建解析质量人工标注集（20~50 页覆盖谱系），校准升级阈值、量化各 tier 准确率与故障码表漏判率，纳入回归
- [x] 4.8 实现知识库版本管理：版本三元组 + 手册当前版本指针（检索默认 current）；上传声明"修订版 vs 新手册"；移除即 superseded 保留、永不硬删；GC/保留期留口默认关；溯源与评测记录依据版本
- [x] 4.9 实现解析产物缓存 parse_cache（键=输入指纹+parser_version+model_version）：v1 必须覆盖视觉解析页以保障重复入库幂等（VLM 非确定性），无文本层页用渲染图像哈希指纹；廉价确定性页缓存可后补

## 5. 混合检索（hybrid-retrieval）

- [x] 5.1 实现查询路由：确定性直出判定（保守触发，命中则按 code 短路返回结构化结果、不过 LLM）；未命中或带额外约束则进入完整混合检索
- [x] 5.2 实现故障码精确查找（Milvus 按 code 标量过滤命中行及邻近行），既供直出短路也作完整管道召回兜底
- [x] 5.3 实现 dense + BM25 双路召回与 RRF 融合（融合策略可配置）
- [x] 5.4 接入 bge-reranker 重排，输出 top-k；支持异构单元与类型透传
- [x] 5.5 实现 small→big 上下文展开

## 6. 生成与溯源（grounded-answering）

- [x] 6.1 实现召回门槛判定与拒答
- [x] 6.2 实现 Qwen-Plus 结构化 JSON 生成（答案片段 + 引用 chunk_id），含 schema 校验与重试兜底
- [x] 6.3 实现引用校验（引用必须在召回集内）
- [x] 6.4 实现双轨溯源（后验定轨、按引用单元类型选校验）：精确码命中直接组装记录、不过 LLM；生成答案中引用结构化单元的论断走确定性字段比对、引用散文的走 groundedness judge；标注/剔除/全不通过则拒答

## 7. 评测体系（retrieval-evaluation）

- [x] 7.1 实现评测集构建（分桶）：码键自动集（gold=故障码行）、人工金标集 50~100 条（手写真实问法、不从行生成）、负例/近形码集；改写工厂（症状改写+忠实度/泄漏双闸门+距离梯度）留口、v1 不做；评测对钉生成版本，依赖单元被改/废止时失效或重生成
- [x] 7.2 实现检索指标（召回率/命中 gold 行/MRR）、生成指标（RAGAS 忠实度/正确性）、领域指标（故障码答对率/引用页码准确率）；指标按桶 + 按 BM25-rank 词面泄漏分层报告，人工集与自动集分别出数
- [x] 7.3 接入 CI，设基线与容差，指标下降则失败拦截

## 8. 鉴权与多租户（tenant-access-control）

- [x] 8.1 实现 JWT/OAuth2 认证与受保护接口
- [x] 8.2 实现租户级资源隔离：tenant_id 作 Milvus partition key + Postgres 各表带 tenant_id；过滤下推、检索在租户内排序取 top-k；arq 任务携带租户上下文；加一条跨租户隔离负例测试

## 9. 可观测（platform-observability）

- [x] 9.1 接入 Langfuse，记录查询端到端链路（检索/重排/生成/溯源/拒答）与模型成本
- [x] 9.2 暴露 Prometheus 指标（请求量/延迟/错误率/队列深度），配 Grafana 看板

## 10. API 与薄前端

- [x] 10.1 完成 FastAPI 接口（上传、入库状态、查询）与 OpenAPI 文档
- [x] 10.2 实现 Gradio 薄前端：问答 + 展示引用来源/拒答

## 11. 端到端联调与交付

- [x] 11.1 Docker Compose 一键拉起全套服务并打通（全栈 healthy，TEI 自托管 BGE int8 本地挂载在 compose 下工作——见 §15）
- [x] 11.2 用一小批公开手册跑通完整闭环（入库→检索→带溯源作答），核对故障码精确路径与溯源（live 实证：真实 PDF 入库出 E.OL1/F1/F005 精确单元，三码均精确作答且溯源页码正确——见 §15）
- [x] 11.3 整理基线评测指标，确认 CI 护栏生效

## 12. 对话式交互（conversational-interaction）

- [x] 12.1 实现上下文感知的查询改写：便宜前置门（独立查询直通）+ LLM 改写器（保守消解指代、话题转移原样返回、不注入上文、保留故障码字面）；置于路由（L2）之前
- [x] 12.2 实现会话存储（Postgres，按 租户+用户+会话），复用多租户隔离
- [x] 12.3 实现历史管理：滑动窗口最近 N 轮逐字 + 滚动实体账本摘要（仅滑出时增量折入、可异步）；只喂改写
- [x] 12.4 落地安全防火墙：历史只喂改写、生成仅见检索上下文、事实论断仍走校验/拒答
- [x] 12.5 Langfuse 记录改写步（原查询→改写后→检索）；多轮评测桶（指代消解准确率 + 话题转移负例）留口

## 13. 装配与返工（2026-06 review 阻断归档；按序完成，并重勾上方对应 task）

> 上方 4.2–4.9 / 5.3–5.5 / 6.1–6.4 / 9.1 / 11.1–11.3 已退回 [ ]。各能力的【组件模块】已实现且单测通过、关键安全心法（filter-before-rank、对话防火墙、后验定轨、superseded 不硬删、parse_cache VLM 幂等、表双信号+网兜、人工金标不从行生成+泄漏分层）组件层均已正确落地——**返工是"装配 + 接线 + 修兜底 + 补端到端测试"，非推倒重来**。须遵守 §0 与 `openspec/project.md` 全部约束（Qwen 非 Claude、uv、每 task 中文 commit、查文档不臆断、改完实测）。

- [x] 13.1 [Blocker] 入库管道编排：`ingest_document` 串起 解析→升级路由→表处理(跨页/网兜)→切块→diff→parse_cache→写 Milvus，消费 payload.tenant_id；含参数表查表单元展开、解析路径/升级原因落库(ingestion_jobs.result)；补真实端到端入库测试（现 queue.py:95 ingest_document 为空壳桩）
- [x] 13.2 [Blocker] 查询管道编排：service.py 非直出路改为 双路召回→RRF→bge-rerank→small→big→召回门槛→生成(JSON+引用)→引用校验→后验定轨（现仅单路 BM25 取 top-1、绕过 answering/retrieval 全部模块）
- [x] 13.3 [Blocker] 直出未命中落完整管道兜底（service.py:90-93 现直接拒答）；改掉 test_public_manual_e2e_smoke.py 中把"E999→拒答"固化为期望的错误断言
- [x] 13.4 接入 Langfuse：查询主链路调用 record_query_trace（含改写步）
- [x] 13.5 接入对话历史：api/query 经 PostgresConversationStore 加载/落库 + 窗口/实体账本（现客户端透传 history、服务端不持久化）
- [x] 13.6 CI 护栏在岗：CI 跑真实评测产指标 → load_metric_baselines → assert_no_metric_regressions（替换 e2e 写死的 ==1.0）
- [x] 13.7 RRF 融合策略可配置（RRF/加权可切，供评测对比）
- [x] 13.8 补数据级跨租户负例测试（B 取不到 A 的检索数据，非仅断言 filter 串）
- [x] 13.9 确认 vision 模型：qwen3.7-plus 若非多模态，vision_model_id 默认改百炼 VL 模型（config.py:53）
- [x] 13.10 Minor：队列深度指标运行期更新、gold_hit_rate 与 recall 区分、人工金标 dependencies 必填、结构化字段比对收紧（不纳入整段 text）
- [x] 13.11 配置可运行性（方案 B）：单一 committed `.env.example`（仅密钥/可覆盖：EQUIPMENT_OPS_BAILIAN_API_KEY、EQUIPMENT_OPS_AUTH_JWT_SECRET）；docker-compose 的 app 服务用 `env_file: .env` + `environment:` 覆盖容器内服务主机名（postgres/redis/milvus/tei-embedder/tei-reranker）；`.gitignore` 保持忽略 `.env`、保住 `.env.example` 可提交；用户只编辑一处 `.env`，本地 `uv run` 与 `docker compose up` 均生效
- [x] 13.12 充实 README：定位/架构/前置依赖/`.env` 配置说明/本地(uv run)与 compose 两条启动流程/入库&查询示例/测试&评测怎么跑

## 14. 完成度返工（2026-06 第二轮复审；归档前必做）

> 第二轮复审：§13 三个 Blocker 已**真修**、骨架端到端串通、153 测试绿、ruff/validate 干净。剩余为"真实 PDF 解析前端 + 生产接线 + 活体闭环"。完成 14.1/14.2 后重勾 4.2–4.9，完成 14.3 后重勾 11.1–11.3。须遵守 §0 与 `openspec/project.md` 全部约束。

- [x] 14.1 [Blocker] 真实 PDF 解析前端：实现分层解析（PyMuPDF/pdfplumber/Camelot 廉价层 → Qwen-VL 兜底难页），把上传 PDF 抽成 文本+表格+页结构信号/产物体检信号，替换 queue.py 的 passthrough `PayloadDocumentParser` 真正喂给 IngestionPipeline；据此落地 4.2 分层解析与升级路由、4.3 表抽取（现全仓无 PDF 解析、解析器是 bytes→utf-8 passthrough）。PDF 解析依赖走 uv、藏端口/适配器后
- [x] 14.2 生产接线（"建好没接线"3 处）：① `get_query_service` 注入 LangfuseTraceRecorder 使生产查询真正产 trace（现 trace 构造了但 recorder=None）；② `_pipeline_from_context` 注入 history_provider（从 Milvus/Postgres 取手册当前版本单元）使增量 diff/"重复入库不重复"在生产生效（现 history_provider=None、diff 全当 add）；③ 持久 parse_cache（FileSystemParseCache 或落库）替换 InMemoryParseCache，保 VLM 跨进程幂等
- [x] 14.3 活体端到端闭环（**已达成**，2026-06-25 live）：① docker compose 一键拉起全套 healthy；② 真实公开手册 PDF 跑通 入库→检索→带溯源作答，E.OL1/F1/F005 三故障码精确单元入库、三码均精确作答且溯源页码正确；③ CI 护栏在岗（e2e baseline + assert_no_metric_regressions）。已重勾 11.1/11.2
- [x] 14.4 提交已修好的 requirements.txt（`uv export --no-emit-project --no-hashes --no-dev`，已实测 pip 可装），并在部署文档固化该导出命令

## 15. 归档前剩余（2026-06 第三轮复审 + live smoke + 自托管 BGE 选型定案）

> live smoke 实证：app 镜像能 build & run、api/worker/postgres/redis/Milvus 全 healthy、compose 方案B 透传正确、**Qwen LLM(生成+judge) live 可用、qwen3.7-plus 坐实**。卡点在**自托管 BGE 服务（TEI）在本机起不来**，故 11.1/11.2/14.3 退回 [ ]，属部署/服务层 ops、非 app 代码缺口（模型层是可切换端口设计）。
>
> **第三轮定案（弃 hf-mirror 联网拉权重，改魔搭预下载 + 本地挂载 + 离线加载 + ONNX 后端 + int8 压内存）**：
> - 根因：`Header etag is missing` = hf-mirror 镜像/代理剥掉了 HF 的 ETag 头（TEI 启动发 HEAD 拿 etag 失败而崩）；reranker 走 Candle 后端不稳；bge-m3 fp32 在 16G 机器全栈下 OOM（内存账：fp32 全栈 ≈8.5–9.5G > 可用 ≈8.5G 必爆；int8 ≈6.2G 可跑）。
> - 离线挂载是 TEI 官方 air-gapped 方案（`/data` 即 HUGGINGFACE_HUB_CACHE），运行时不再联网、根治 etag 崩溃。
>
> **2026-06-25 单容器挂载实测通过**：embedder int8 dim=1024、reranker int8 rerank 排序正确、无 etag 崩溃。精简参数（`--tokenization-workers 2` + `OMP_NUM_THREADS=2` + `--max-batch-tokens 1024 --max-client-batch-size 4`）后两模型同跑仅 **2.85G**（embedder 1.43G + reranker 1.42G），全栈 ≈7.5G < 8.7G 配额——**WSL 内存不用提、Milvus 不用换 Lite、架构不动**。最终来源：embedder=HF `MahradHosseini/bge-m3-onnx-int8`（已落 `./models/bge-m3-int8/model.onnx`）、reranker=HF `onnx-community/bge-reranker-v2-m3-ONNX` 的 int8（已落 `./models/bge-reranker-int8/onnx/model.onnx`）。踩坑：onnx 文件名须为 `model.onnx`（TEI 默认名）；不降 batch 会 warmup OOM；本地手动跑须 `MSYS_NO_PATHCONV=1` 防 Git Bash 转义 `--model-id`。

- [x] 15.1 [阻断归档] 自托管 BGE 改离线本地挂载 + ONNX：
    - 权重落 `./models/`（**gitignore，绝不进 git**；2GB 量级×2，毁仓库干净度）；部署文档固化 `modelscope download` 命令做可复现部署
    - **reranker**：魔搭/onnx-community 下 `bge-reranker-v2-m3` 的 **ONNX** 子目录，TEI 走 onnxruntime（弃 Candle，更稳）
    - **embedder（内存大头，必须 int8）**：用 **dense-only 的 int8 ONNX**（我们检索= bge-m3 dense + Milvus 内置 BM25 + RRF，只需 dense，不要 sparse/colbert）——来源 HF `MahradHosseini/bge-m3-onnx-int8`（匹配 TEI feature-extraction）；国内不便则魔搭下 `BAAI/bge-m3` 原版 + `optimum` 动态量化(avx512_vnni) 自导。**排除** `gpahal` 版（输出 dense+sparse+colbert 不匹配 TEI）
    - **compose**：tei-embedder 挂 `./models/bge-m3-int8:/data`、command `--model-id /data --pooling cls` + 精简参数；tei-reranker 挂 `./models/bge-reranker-int8:/data`、command `--model-id /data` + 精简参数；两服务 env 加 `HF_HUB_OFFLINE=1`、`OMP_NUM_THREADS`，去掉 `HF_ENDPOINT` 与 `profiles:[models]`（TEI 是闭环必需、默认起）；精简参数用 `${VAR:-默认}` 形式（本地精简 tokenization-workers=2/max-batch-tokens=1024/max-client-batch-size=4/OMP=2，生产可覆盖大值）；删 volumes 里已弃用的 `tei_embedder_data`/`tei_reranker_data`
    - `embedding_model_id` 标识带 int8 标记（如 `bge-m3-onnx-int8`），纳入一致性校验轴（防与 fp32 向量混用；当前无 live 入库历史、无包袱）
- [x] 15.2 [内存] 实测两模型精简后 2.85G、全栈 ≈7.5G < 8.7G 可跑，**WSL/Milvus 均不用动**；仅把监控（prometheus/grafana）移入独立 profile（`profiles:[monitoring]`）、live 闭环不拉，留 1G+ 余量
- [x] 15.3 [阻断归档] live 跑通完整闭环：真实 PDF→解析(故障码表展开)→TEI int8 嵌入→Milvus→检索(dense+BM25+§5.2精确兜底)→Qwen 生成→溯源，E.OL1/F1/F005 三码精确作答+溯源页码1，162 测试全绿。推进中修复 7 处真 bug（见 §15.5）
- [x] 15.4 提交 compose/config/文档改动（去 hf-mirror、加本地挂载 + HF_HUB_OFFLINE、`./models/` 入 gitignore、下载命令固化进部署文档）

## 15.5 live 闭环推进中发现（健壮性改进，非阻断归档；归档前可评估是否纳入）

> 2026-06-25 live 全栈闭环推进中，连环暴露并已修复 7 处 §13/§14 真 bug（camelot 临时文件 Windows 删除崩溃、bailian 用 DashScope 不支持的 json_schema、ParsedVisualPage tables 类型过窄致 VLM 崩、坏故障码表 expand 崩整篇、故障码表头同义词缺"故障代码"等、code 码型 pattern 过严漏 F1/E.OL1、§5.2 精确码完整管道召回兜底未装配）。以下为剩余非阻断项：

- [x] 15.5a [健壮性] arq 入库状态 complete→succeeded 不区分成功/失败（`_map_arq_status`）：入库异常时仍报 succeeded、静默误导（违背"显性失败优先"心法）；应据 `result_info().success` 区分 failed
- [ ] 15.5b [小限制] `DirectAnswerQueryRouter` 对英文 query（如 "F005 ..."）未提取出 code（中文 query 可提）；带额外约束的故障码问句一律走 hybrid（设计如此），E.OL1/F1 已靠 §5.2 完整管道兜底命中、不影响作答
- [ ] 15.5c [校准] 故障码码型 pattern 现覆盖 F1/F005/E.OL1，更多厂商码型应据 §4.7 解析质量标注集系统校准，而非临时放宽
