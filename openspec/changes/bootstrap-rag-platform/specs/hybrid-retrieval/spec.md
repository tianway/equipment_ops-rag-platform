# hybrid-retrieval

## ADDED Requirements

### Requirement: 双路混合检索与 RRF 融合
检索 SHALL 同时执行 dense 向量召回与 BM25 关键词召回，并以 RRF 融合两路排名产生候选集。融合策略 SHALL 可配置，便于后续以评测对比 RRF 与加权融合。

#### Scenario: 语义查询双路召回融合
- **WHEN** 用户提交一条自然语言查询
- **THEN** 系统执行 dense 与 BM25 两路召回并用 RRF 融合为统一候选集

#### Scenario: 标识符精确命中靠 BM25
- **WHEN** 查询包含型号/备件号等字母数字标识符
- **THEN** BM25 路精确召回含该标识符的单元并参与融合

### Requirement: 重排
系统 SHALL 用 cross-encoder 重排器（bge-reranker-v2-m3）对融合候选集逐对打分，取最终 top-k 供生成。重排 SHALL 可对异构单元（散文块与故障码行）统一打分。

#### Scenario: 候选集重排取 top-k
- **WHEN** 融合候选集形成后
- **THEN** 重排器对候选逐对打分并返回精度更高的 top-k

### Requirement: 故障码精确路径
查询路由 SHALL 用正则识别故障码模式；命中时走结构化精确查找（按 code 精确命中对应行及邻近行），不依赖语义召回；未命中故障码模式时走语义混合路径。

#### Scenario: 故障码查询走精确路径
- **WHEN** 查询包含故障码（如 E021）
- **THEN** 系统按 code 精确命中对应故障码行（及邻近行）返回

#### Scenario: 症状描述走语义路径
- **WHEN** 查询为自然语言症状描述、不含故障码
- **THEN** 系统走 dense+BM25 混合语义路径

### Requirement: 异构单元共存与类型透传
索引 SHALL 同时容纳散文块、故障码行、参数行等异构单元；故障码行 SHALL 既可被语义召回也可被精确命中。每个返回单元 SHALL 透传其类型，供生成与溯源按轨别处理。

#### Scenario: 故障码行双通道可达
- **WHEN** 系统建立索引
- **THEN** 同一故障码行既存在于向量索引（可语义召回）又可按 code 精确查找
