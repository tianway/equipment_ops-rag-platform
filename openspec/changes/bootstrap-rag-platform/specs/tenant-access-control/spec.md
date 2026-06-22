# tenant-access-control

## ADDED Requirements

### Requirement: 鉴权
平台 API SHALL 要求认证（JWT/OAuth2）；未携带有效凭证的请求 MUST 被拒绝。

#### Scenario: 无凭证请求被拒
- **WHEN** 请求未携带有效凭证访问受保护接口
- **THEN** 系统返回未授权错误，不处理请求

### Requirement: 多租户隔离
平台 SHALL 按租户隔离资源（手册、索引单元、入库任务、评测数据）；一个租户 MUST NOT 访问到另一租户的数据。

#### Scenario: 跨租户访问被隔离
- **WHEN** 某租户用户请求另一租户的手册或检索其数据
- **THEN** 系统不返回他租户数据
