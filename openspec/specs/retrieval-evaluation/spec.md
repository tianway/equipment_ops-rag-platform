# retrieval-evaluation Specification

## Purpose
TBD - created by archiving change bootstrap-rag-platform. Update Purpose after archive.
## Requirements
### Requirement: 评测集构建（分桶）
系统 SHALL 构建分桶评测集，v1 至少含三桶：码键自动集（从故障码行按 code 生成问答对，gold = 该行，验证精确/直出路径）、人工金标集（人工手写、贴近真实工人问法的问答对，作为可信锚，MUST NOT 由故障码行自动生成）、负例/拒答集（答案不在手册中的问题与近形故障码）。每个评测对 SHALL 标注其 gold 单元；负例标注为"应拒答"。

#### Scenario: 码键自动集生成
- **WHEN** 故障码行级记录入库后运行评测集构建
- **THEN** 系统按 code 为这些行生成带已知 gold 行的问答对

#### Scenario: 人工金标集作为可信锚
- **WHEN** 运行评测
- **THEN** 人工金标集与自动集分别产出指标，二者背离可被观测以暴露生成偏置

### Requirement: 检索与生成指标
系统 SHALL 计算检索层指标（召回率/命中 gold 行比例/MRR）、生成层指标（忠实度/答案正确性）与领域指标（故障码答对率、引用页码准确率）。指标 SHALL 可按桶分别报告。

#### Scenario: 运行评测产出指标
- **WHEN** 在评测集上运行一次端到端评测
- **THEN** 系统产出检索、生成、领域三层指标，并按桶分别呈现

### Requirement: 泄漏可见与分辨力
自动生成的评测对 SHALL 标注其与源行的词面泄漏程度（以 BM25-only 检索 gold 行的排名度量）；检索指标 SHALL 能按泄漏程度分层报告，使"靠词面白捡"与"真语义召回"可区分，避免分数虚高而丧失分辨力。

#### Scenario: 泄漏分层报告
- **WHEN** 在自动集上运行检索评测
- **THEN** 指标按高/低词面泄漏分层呈现，低泄漏层用于裁定 dense/重排的真实增益

### Requirement: CI 回归护栏
评测 SHALL 可在 CI 中运行；当关键指标相对基线下降超过设定容差时，CI SHALL 失败以拦住合并。

#### Scenario: 指标下降拦截合并
- **WHEN** 一次改动使关键评测指标低于基线容差
- **THEN** CI 评测失败，阻止该改动合并

