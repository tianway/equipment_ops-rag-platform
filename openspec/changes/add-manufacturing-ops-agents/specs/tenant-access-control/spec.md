## ADDED Requirements

### Requirement: Agent 领域资源的租户隔离
资产、手册绑定、点检模板与运行、异常、工单、证据引用和 Agent checkpoint SHALL 归属于一个工厂租户。所有同步请求、后台任务、工具调用和恢复操作 MUST 在数据访问层应用租户过滤，跨租户标识不得用于读取、关联、恢复或产生副作用。

#### Scenario: 跨租户资产关联被拒绝
- **WHEN** 当前租户的点检或异常请求引用其他租户的资产、模板或手册
- **THEN** 系统拒绝请求且不泄露目标资源是否存在

#### Scenario: 跨租户运行不能恢复
- **WHEN** 用户使用其他租户的 Agent 运行标识尝试恢复 checkpoint
- **THEN** 系统拒绝恢复且不返回运行状态或业务数据

### Requirement: 场景操作权限
系统 SHALL 对 Agent 业务操作执行最小权限校验，至少提供 `inspection:run`、`incident:manage`、`work-order:create`、`work-order:dispatch` 和 `incident:verify` 权限。拥有上一步权限 MUST NOT 自动获得下一步权限，尤其工单创建、工单分发和异常关闭 SHALL 分别校验。

#### Scenario: 可创建但不可分发工单
- **WHEN** 用户具备 `work-order:create` 但不具备 `work-order:dispatch`
- **THEN** 系统允许保存工单草稿但拒绝执行部门分发

#### Scenario: 无验证权限不能关闭异常
- **WHEN** 用户提交恢复结果但不具备 `incident:verify`
- **THEN** 系统保存允许保存的输入或拒绝请求，但不得将异常标记为已关闭
