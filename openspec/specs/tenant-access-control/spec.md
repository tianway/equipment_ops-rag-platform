# tenant-access-control Specification

## Purpose
TBD - created by archiving change bootstrap-rag-platform. Update Purpose after archive.
## Requirements
### Requirement: 鉴权
平台 API SHALL 要求认证（JWT/OAuth2）；未携带有效凭证的请求 MUST 被拒绝。

#### Scenario: 无凭证请求被拒
- **WHEN** 请求未携带有效凭证访问受保护接口
- **THEN** 系统返回未授权错误，不处理请求

### Requirement: 多租户隔离
平台 SHALL 按租户隔离资源（手册、手册版本、索引单元、入库任务、FAQ、引用和评测数据）；一个租户 MUST NOT 访问、覆盖或影响另一租户的数据。认证边界 SHALL 生成规范化非空 `tenant_id`，同一次业务操作写入 PostgreSQL、Milvus、Redis 和追踪数据时 MUST 使用相同值。租户过滤 SHALL 下推到数据层并在召回、排序和取 top-k 之前生效；手册检索的物理主键 MUST 包含租户范围，避免跨租户同名手册或相同逻辑单元在 Milvus 中发生主键覆盖。入库、版本切换、证据回读和评测等后台任务 SHALL 在其所属租户上下文内执行；范围缺失时 MUST 显式失败，MUST NOT 以全库查询作为降级。

#### Scenario: 跨租户访问被隔离
- **WHEN** 某租户用户请求另一租户的手册、版本、FAQ、引用或检索数据
- **THEN** 系统不返回他租户数据，也不泄露其资源是否存在

#### Scenario: 检索在租户范围内排序
- **WHEN** 某租户发起检索
- **THEN** 候选召回、融合、重排和 top-k 仅在该租户的已解析手册版本内进行，他租户单元不参与任何排名阶段

#### Scenario: 跨租户同名单元不发生覆盖
- **WHEN** 两个租户入库同名手册并产生相同 `logical_unit_id`
- **THEN** Milvus 使用不同物理主键保存两份实体，后一次写入不会替换先前租户数据

#### Scenario: 后台任务携带租户上下文
- **WHEN** 入库、版本切换、引用复核或评测任务在后台执行
- **THEN** 任务在其所属租户上下文内运行，所有读取、写入和产出物均归属该租户

#### Scenario: 缺少租户范围时失败关闭
- **WHEN** repository 或后台任务未取得规范化 `tenant_id`
- **THEN** 系统拒绝执行并记录明确错误，MUST NOT 删除租户过滤后继续
