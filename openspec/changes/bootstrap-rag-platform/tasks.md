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
- [ ] 5.5 实现 small→big 上下文展开

## 6. 生成与溯源（grounded-answering）

- [ ] 6.1 实现召回门槛判定与拒答
- [ ] 6.2 实现 Qwen-Plus 结构化 JSON 生成（答案片段 + 引用 chunk_id），含 schema 校验与重试兜底
- [ ] 6.3 实现引用校验（引用必须在召回集内）
- [ ] 6.4 实现双轨溯源（后验定轨、按引用单元类型选校验）：精确码命中直接组装记录、不过 LLM；生成答案中引用结构化单元的论断走确定性字段比对、引用散文的走 groundedness judge；标注/剔除/全不通过则拒答

## 7. 评测体系（retrieval-evaluation）

- [ ] 7.1 实现评测集构建（分桶）：码键自动集（gold=故障码行）、人工金标集 50~100 条（手写真实问法、不从行生成）、负例/近形码集；改写工厂（症状改写+忠实度/泄漏双闸门+距离梯度）留口、v1 不做；评测对钉生成版本，依赖单元被改/废止时失效或重生成
- [ ] 7.2 实现检索指标（召回率/命中 gold 行/MRR）、生成指标（RAGAS 忠实度/正确性）、领域指标（故障码答对率/引用页码准确率）；指标按桶 + 按 BM25-rank 词面泄漏分层报告，人工集与自动集分别出数
- [ ] 7.3 接入 CI，设基线与容差，指标下降则失败拦截

## 8. 鉴权与多租户（tenant-access-control）

- [ ] 8.1 实现 JWT/OAuth2 认证与受保护接口
- [ ] 8.2 实现租户级资源隔离：tenant_id 作 Milvus partition key + Postgres 各表带 tenant_id；过滤下推、检索在租户内排序取 top-k；arq 任务携带租户上下文；加一条跨租户隔离负例测试

## 9. 可观测（platform-observability）

- [ ] 9.1 接入 Langfuse，记录查询端到端链路（检索/重排/生成/溯源/拒答）与模型成本
- [ ] 9.2 暴露 Prometheus 指标（请求量/延迟/错误率/队列深度），配 Grafana 看板

## 10. API 与薄前端

- [ ] 10.1 完成 FastAPI 接口（上传、入库状态、查询）与 OpenAPI 文档
- [ ] 10.2 实现 Gradio 薄前端：问答 + 展示引用来源/拒答

## 11. 端到端联调与交付

- [ ] 11.1 Docker Compose 一键拉起全套服务并打通
- [ ] 11.2 用一小批公开手册跑通完整闭环（入库→检索→带溯源作答→评测），核对故障码精确路径与溯源
- [ ] 11.3 整理基线评测指标，确认 CI 护栏生效

## 12. 对话式交互（conversational-interaction）

- [ ] 12.1 实现上下文感知的查询改写：便宜前置门（独立查询直通）+ LLM 改写器（保守消解指代、话题转移原样返回、不注入上文、保留故障码字面）；置于路由（L2）之前
- [ ] 12.2 实现会话存储（Postgres，按 租户+用户+会话），复用多租户隔离
- [ ] 12.3 实现历史管理：滑动窗口最近 N 轮逐字 + 滚动实体账本摘要（仅滑出时增量折入、可异步）；只喂改写
- [ ] 12.4 落地安全防火墙：历史只喂改写、生成仅见检索上下文、事实论断仍走校验/拒答
- [ ] 12.5 Langfuse 记录改写步（原查询→改写后→检索）；多轮评测桶（指代消解准确率 + 话题转移负例）留口
