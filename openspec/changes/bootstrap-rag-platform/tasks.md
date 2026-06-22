## 1. 项目骨架与基础设施

- [ ] 1.1 初始化 Python 3.11+ 项目（conda 虚拟环境、ruff 配置、目录结构）；用 environment.yml 描述 conda 环境，pip 部分以 pip-compile 生成带哈希锁的 requirements.txt 供部署
- [ ] 1.2 引入 FastAPI、arq、pydantic-settings，建立配置驱动的 settings（含各能力 provider 选择项）
- [ ] 1.3 编写 Docker Compose，拉起 Milvus standalone、PostgreSQL、Redis
- [ ] 1.4 配置结构化日志与基础健康检查接口

## 2. 可切换模型层（model-serving）

- [ ] 2.1 定义按能力抽象接口：Embedder / Reranker / ChatLLM / VisionParser（上层不见 provider）
- [ ] 2.2 用 TEI/Infinity 自托管 BGE-M3 与 bge-reranker-v2-m3，纳入 Compose，实现 Embedder/Reranker 客户端
- [ ] 2.3 实现 ChatLLM（Qwen-Plus 百炼）与 VisionParser（Qwen-VL 百炼）客户端，核实并固定模型 ID/版本
- [ ] 2.4 实现 provider 配置驱动切换；ChatLLM 支持"生成"与"judge"两种调用
- [ ] 2.5 实现 embedding 模型标识写入索引元数据 + 启动/检索前一致性校验（不一致即阻断）

## 3. 数据模型与存储

- [ ] 3.1 设计 Postgres schema：租户、文档、入库任务状态、故障码结构表、评测结果
- [ ] 3.2 设计 Milvus collection：dense 向量 + BM25/sparse + scalar 字段（code 等）+ metadata（来源/类型/embedding 模型）
- [ ] 3.3 定义统一单元数据模型（散文块/故障码行/参数行）与不可变来源元数据、small→big 父子关系

## 4. 异步入库管道（document-ingestion）

- [ ] 4.1 实现上传接口与 arq 任务派发，返回任务标识、可查状态
- [ ] 4.2 实现分层解析与按页置信度路由（廉价解析 → ML 解析 → Qwen-VL 兜底，视觉层可插拔降级）
- [ ] 4.3 实现表格类型感知：故障码表行级展开为结构化记录、参数表作查表单元
- [ ] 4.4 实现 small→big 切块与来源元数据钉死
- [ ] 4.5 实现向量化 + 双索引写入（向量索引 + 故障码 scalar 精确表）
- [ ] 4.6 实现幂等与增量更新（重复入库不重复、改版仅处理变更部分）

## 5. 混合检索（hybrid-retrieval）

- [ ] 5.1 实现查询路由：正则识别故障码 → 精确路径；否则语义路径
- [ ] 5.2 实现故障码精确查找（按 code 命中行及邻近行）
- [ ] 5.3 实现 dense + BM25 双路召回与 RRF 融合（融合策略可配置）
- [ ] 5.4 接入 bge-reranker 重排，输出 top-k；支持异构单元与类型透传
- [ ] 5.5 实现 small→big 上下文展开

## 6. 生成与溯源（grounded-answering）

- [ ] 6.1 实现召回门槛判定与拒答
- [ ] 6.2 实现 Qwen-Plus 结构化 JSON 生成（答案片段 + 引用 chunk_id），含 schema 校验与重试兜底
- [ ] 6.3 实现引用校验（引用必须在召回集内）
- [ ] 6.4 实现双轨溯源：结构化轨确定性溯源；非结构化轨 groundedness judge + 标注/剔除/全不通过则拒答

## 7. 评测体系（retrieval-evaluation）

- [ ] 7.1 实现评测集构建：从故障码行自动生成带 gold 行的问答对、从散文块生成问答对
- [ ] 7.2 实现检索指标（召回率/命中 gold 行/MRR）、生成指标（RAGAS 忠实度/正确性）、领域指标（故障码答对率/引用页码准确率）
- [ ] 7.3 接入 CI，设基线与容差，指标下降则失败拦截

## 8. 鉴权与多租户（tenant-access-control）

- [ ] 8.1 实现 JWT/OAuth2 认证与受保护接口
- [ ] 8.2 实现租户级资源隔离（手册/索引单元/任务/评测数据按租户隔离与过滤）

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
