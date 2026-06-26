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
平台 SHALL 按租户隔离资源（手册、索引单元、入库任务、评测数据）；一个租户 MUST NOT 访问到另一租户的数据。租户过滤 SHALL 下推到数据层并在排序/取 top-k 之前生效（检索仅在请求租户范围内召回与排序）。入库、评测等后台任务 SHALL 在其所属租户上下文内执行。

#### Scenario: 跨租户访问被隔离
- **WHEN** 某租户用户请求另一租户的手册或检索其数据
- **THEN** 系统不返回他租户数据

#### Scenario: 检索在租户范围内排序
- **WHEN** 某租户发起检索
- **THEN** 候选召回与 top-k 排序仅在该租户的单元内进行，他租户单元不参与排序

#### Scenario: 后台任务携带租户上下文
- **WHEN** 入库或评测任务在后台执行
- **THEN** 任务在其所属租户上下文内运行，产出物归属该租户

