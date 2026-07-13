# faq-management Specification

## Purpose
定义设备运维 FAQ 从创建、发布、匹配到手册换版失效的完整管理规则，统一约束单表自关联数据模型、租户隔离、手册适用范围、来源有效性、管理权限、修订审计和查询阶段的确定性直出行为。

## Requirements

### Requirement: FAQ 单表自关联模型
系统 SHALL 在 PostgreSQL 的单一 `faq_entries` 表中保存主 FAQ 与关联问法。主 FAQ SHALL 保存唯一答案、适用手册和来源；关联问法 SHALL 通过同租户 `canonical_faq_id` 直接指向主 FAQ，MUST NOT 保存独立答案、来源或继续指向另一关联问法。

#### Scenario: 关联问法复用主答案
- **WHEN** 已发布关联问法指向同租户已发布主 FAQ
- **THEN** 系统通过主 FAQ 返回唯一答案、适用范围和来源，不复制关联问法的答案内容

#### Scenario: 拒绝关联问法链
- **WHEN** 管理员尝试把关联问法指向另一条关联问法或其他租户 FAQ
- **THEN** 系统拒绝保存或发布该关系

### Requirement: FAQ 生命周期与发布约束
FAQ 记录 SHALL 支持 `draft`、`published`、`disabled` 和 `review_required` 状态。只有 `published` 且处于有效时间范围内的记录可以参与匹配；发布 SHALL 校验标准化问法在租户内唯一、主 FAQ 答案和来源完整、关联问法目标有效。

#### Scenario: 发布有效主 FAQ
- **WHEN** 草稿主 FAQ 具有非空答案、有效来源、明确适用范围且标准化问法无冲突
- **THEN** 系统将其发布并记录发布人、发布时间和 revision

#### Scenario: 阻止问法冲突
- **WHEN** 主问题或关联问法的标准化结果与同租户其他已发布记录相同
- **THEN** 系统拒绝发布，MUST NOT 在查询时任意选择答案

#### Scenario: 主 FAQ 停用使关联问法失效
- **WHEN** 已发布主 FAQ 被停用或标记为 `review_required`
- **THEN** 所有指向它的关联问法立即不再参与确定性直出

### Requirement: 租户内精确 FAQ 匹配
系统 SHALL 在查询改写后，以认证上下文中的 `tenant_id` 和确定性标准化问法查询 FAQ。只有唯一有效记录及其有效主 FAQ 可以命中；FAQ 查询 MUST 在数据层限定当前租户。

#### Scenario: 主问题精确命中
- **WHEN** 改写后问题与当前租户已发布主 FAQ 的标准化问法相等
- **THEN** 系统返回该主 FAQ 作为确定性候选

#### Scenario: 关联问法精确命中
- **WHEN** 改写后问题与当前租户已发布关联问法的标准化问法相等
- **THEN** 系统解析并返回其所指向的主 FAQ，同时保留命中记录 ID

#### Scenario: 跨租户 FAQ 不可见
- **WHEN** 另一租户存在相同标准化问法
- **THEN** 该记录不参与当前租户的匹配或冲突判断

### Requirement: FAQ 手册适用范围
主 FAQ SHALL 明确为租户通用或绑定一个 `manual_id`。绑定手册的 FAQ 只有在查询上下文包含相同 `manual_id` 时才能直出；查询没有手册上下文时，系统 MUST NOT 猜测设备或手册。

#### Scenario: 绑定手册 FAQ 命中
- **WHEN** 查询携带的 `manual_id` 与唯一命中主 FAQ 的 `manual_id` 相同
- **THEN** 系统允许该 FAQ 继续进入来源校验和直出

#### Scenario: 缺少手册上下文
- **WHEN** 唯一问法命中绑定手册的 FAQ 但查询未携带 `manual_id`
- **THEN** 系统不直出该 FAQ 并回落现有查询管道

### Requirement: FAQ 来源与失效管理
可发布的设备知识 FAQ SHALL 绑定当前租户有效手册单元及页码。手册版本切换或来源单元被替代时，系统 SHALL 在新版本生效前将受影响的已发布主 FAQ 标记为 `review_required`；失效处理失败 MUST 显式失败，不得静默保留已知过期直出答案。

#### Scenario: 发布时校验来源
- **WHEN** 管理员发布主 FAQ
- **THEN** 系统验证其来源单元属于当前租户、匹配适用手册版本且未被 supersede

#### Scenario: 手册更新触发待复核
- **WHEN** 新手册版本将 FAQ 所引用的单元替代
- **THEN** 系统在允许新版本成为当前版本前将该主 FAQ 标记为 `review_required`

### Requirement: FAQ 管理权限与审计
FAQ 创建、修改、发布和停用操作 SHALL 要求认证并校验相应管理权限，所有写操作 SHALL 限定当前租户并记录操作人、时间和 revision。

#### Scenario: 无发布权限时拒绝发布
- **WHEN** 已认证用户没有 FAQ 发布权限但尝试发布记录
- **THEN** 系统拒绝操作且不改变 FAQ 状态

#### Scenario: 记录 FAQ 修订信息
- **WHEN** 管理员修改 FAQ 问法、答案、范围、来源或状态
- **THEN** 系统递增 revision 并记录更新人和更新时间
