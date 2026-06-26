# platform-observability Specification

## Purpose
TBD - created by archiving change bootstrap-rag-platform. Update Purpose after archive.
## Requirements
### Requirement: RAG 链路与成本可观测
平台 SHALL 记录每次查询的端到端链路（检索候选、重排、生成、引用与拒答决策）与模型调用成本，供事后排查与分析（Langfuse）。

#### Scenario: 查询链路可追踪
- **WHEN** 一次查询完成
- **THEN** 其检索/重排/生成/溯源各阶段与模型成本被记录，可在追踪系统中查看

### Requirement: 系统指标
平台 SHALL 暴露系统级指标（请求量、延迟、错误率、入库任务队列深度等）供采集与看板（Prometheus/Grafana）。

#### Scenario: 指标可采集
- **WHEN** 监控系统抓取平台指标端点
- **THEN** 返回请求量、延迟、错误率、队列深度等指标

