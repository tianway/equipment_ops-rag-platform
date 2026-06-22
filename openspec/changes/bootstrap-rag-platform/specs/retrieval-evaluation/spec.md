# retrieval-evaluation

## ADDED Requirements

### Requirement: 评测集构建
系统 SHALL 提供评测集构建能力，至少包含：从故障码行自动生成带 gold 行的问答对、从散文块生成问答对供人工抽检。每个故障码评测对 SHALL 标注其应命中的 gold 单元。

#### Scenario: 故障码评测对自动生成
- **WHEN** 故障码行级记录入库后运行评测集构建
- **THEN** 系统为这些行生成带已知 gold 行的问答对

### Requirement: 检索与生成指标
系统 SHALL 计算检索层指标（召回率/命中 gold 行比例/MRR）、生成层指标（忠实度/答案正确性）与领域指标（故障码答对率、引用页码准确率）。

#### Scenario: 运行评测产出指标
- **WHEN** 在评测集上运行一次端到端评测
- **THEN** 系统产出检索、生成、领域三层指标

### Requirement: CI 回归护栏
评测 SHALL 可在 CI 中运行；当关键指标相对基线下降超过设定容差时，CI SHALL 失败以拦住合并。

#### Scenario: 指标下降拦截合并
- **WHEN** 一次改动使关键评测指标低于基线容差
- **THEN** CI 评测失败，阻止该改动合并
