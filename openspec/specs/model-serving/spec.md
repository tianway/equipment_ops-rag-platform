# model-serving Specification

## Purpose
TBD - created by archiving change bootstrap-rag-platform. Update Purpose after archive.
## Requirements
### Requirement: 按能力划分的可切换模型层
系统 SHALL 通过按能力划分的抽象接口（Embedder、Reranker、ChatLLM、VisionParser）访问模型；上层逻辑 MUST NOT 出现具体 provider 细节。每种能力 SHALL 可独立配置为自托管或云 API，互不影响。

#### Scenario: 上层不感知 provider
- **WHEN** 上层逻辑需要向量化或生成
- **THEN** 它仅调用能力接口，不依赖具体 provider（BGE/百炼）实现

#### Scenario: 独立切换某能力
- **WHEN** 将某能力实现从云 API 切换为自托管（或反之）
- **THEN** 仅该能力实现变更，其余能力与上层逻辑不受影响

### Requirement: 自托管 embedding/rerank 服务
Embedder 与 Reranker SHALL 以独立服务形式自托管（BGE-M3 / bge-reranker-v2-m3），通过网络接口供平台调用。

#### Scenario: 通过服务接口调用模型
- **WHEN** 平台需要 embedding 或重排
- **THEN** 调用独立的自托管模型服务接口完成，而非在主进程内加载

### Requirement: embedding 版本与索引绑定
系统 SHALL 将建库所用 embedding 模型标识写入索引元数据，并在服务启动/检索前校验"当前 embedding 模型 == 建库模型"；不一致时 SHALL 拒绝服务或触发重建提示。

#### Scenario: 模型与索引不一致时阻断
- **WHEN** 当前配置的 embedding 模型与索引建库时的模型标识不一致
- **THEN** 系统拒绝以错误模型检索，并提示需重建索引

