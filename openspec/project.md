# 项目约定与约束（equipment_ops-rag-platform）

本文件是**项目级约定，跨 change 持久，所有执行者（含 Codex 等自动化实现方）实现时必须遵守**。各 change 的设计意图与决策依据见对应 `design.md`；本文件只列"怎么做"的硬约束与工作流。

## 选型硬约束（不得擅自更换）

- **生成 / 视觉 LLM 一律走阿里云百炼 Qwen**：生成用 Qwen-Plus，视觉解析用 Qwen-VL。
- **embedding / rerank 用自托管 BGE-M3 / bge-reranker-v2-m3**（TEI 或 Infinity 起独立服务）。
- **禁止引入 Claude / Anthropic API 或 `anthropic` SDK**，也不得擅自把 OpenAI 等其他 provider 作为默认生成实现——这是项目既定选型，不因"执行器本身是某 LLM"而改变。所有模型一律藏在能力接口（Embedder / Reranker / ChatLLM / VisionParser）之后，上层不见 provider。
- **向量 / 关键词 / 故障码精确查找 / metadata 与多租户隔离统一用 Milvus standalone**（dense + 内置 BM25 + scalar 过滤 + partition key），不另引 Elasticsearch；关系数据用 **PostgreSQL**，仅作应用层 system-of-record，**不存检索数据**（故障码等检索数据归 Milvus）。
- **编排不依赖 LangChain 全家桶**。按 design「借用 vs 自写」判据：差异化 / 业务强相关 / 安全关键核心**自写**；商品化、已解决、边缘、低锁定的**借成熟库**，且**一律藏在薄适配器 / 端口之后**，core 只依赖端口。

## 环境与依赖

- 用 **uv** 管理虚拟环境与依赖（**不用 conda**）；`uv.lock` 锁定，`uv export --format requirements-txt` 导出 **requirements.txt** 供部署。Python 3.11+。
- **不擅自引入新依赖**；确需新增时走 uv、说明理由、遵循项目既有版本管理方式。

## 分支与提交

- **分支**：在 **dev 分支开发**，**main 仅用于大版本展示**。
- **提交节奏**：**每完成一个 task 即 commit**，提交信息**中文、简洁清晰、说清"做了什么"**；**每完成一个阶段 push 到远端 GitHub**；**v1 大版本开发完成且确认无误后，从 dev 向 main 提 PR**。

## 编码与文档约定

- **代码注释用中文**，简洁清晰易读，讲"为什么"而非复述代码。
- 中文文件用 **UTF-8** 编码（避免 GBK 乱码）。
- Windows 上需要 PowerShell 时用 **pwsh（PowerShell 7）**，不用 `powershell.exe`；简单操作用 bash 原生工具。
- **不主动生成 README / 总结类 .md 文档**，除非明确要求。
- 涉及依赖版本、API、框架行为、报错等事实性内容，**优先查官方文档 / 项目内资料核实，不凭记忆臆断**。

## 实现必须贯彻的安全 / 设计原则（详见 change 的 design.md）

- **安全心法：拿不准 → 倒向"最不容易静默误导"的路**——解析故障码表拿不准就升级 VLM、召回不足就拒答、查询改写拿不准就直通不注入、直出拿不准就落完整管道。**静默错 > 显性失败。**
- **溯源后验定轨**：按论断引用的单元类型选校验——结构化（故障码/参数）走确定性字段比对、散文走 LLM-judge；**零 LLM 只给精确码命中**。
- **会话历史防火墙**：历史只用于查询改写，**绝不作答案事实来源**，每轮重新检索、重新溯源。
- **多租户**：tenant 过滤**下推到数据层、filter-before-rank**；入库/评测等后台任务必须携带租户上下文。
- **版本**：每个单元钉版本三元组（源手册/解析器/embedding 版本）；改版移除即标 **superseded、永不硬删**；复用向量以 embedding 版本一致为前提。
- **故障码行级校验网兜**：每条展开记录须 code 匹配可配置模式 + ≥1 内容字段非空，不合格隔离、不静默入库。

## 验证

- 改完代码在合理范围内**实际运行 / 测试 / 验证**；无法运行要说明原因与已做的替代检查。
- 每个 OpenSpec change 实现后须通过 `openspec validate <change> --strict`。
- 端到端闭环（入库 → 检索 → 带溯源作答 → 评测）须实测，重点核**故障码精确路径**与**溯源页码准确性**；**CI 评测护栏不得绕过**。

## 角色分工

- **需求分析 / 架构设计 / 约束 / 规划，以及实现完成后的 review 与归档判断由设计方负责；开发实现由 Codex 执行。** 实现遇到与本文件 / design 冲突或语焉不详处，停下来回报，不擅自扩大改动范围。
