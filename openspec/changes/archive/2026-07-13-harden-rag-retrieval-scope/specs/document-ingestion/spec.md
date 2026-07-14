## ADDED Requirements

### Requirement: 权威手册与版本身份
系统 SHALL 在 PostgreSQL 中持久化租户内稳定的 `manual_id`、独立的 `manual_version_id`、版本状态和当前版本指针。上传命令 MUST 显式声明新手册或既有手册修订版；文件名和内容哈希 MUST NOT 被直接用作手册业务身份。Milvus 中的版本状态 MUST NOT 取代 PostgreSQL 的权威版本状态。

#### Scenario: 声明新手册
- **WHEN** 当前租户以 `new` 模式上传文件并提供租户内未占用的 `manual_key`
- **THEN** 系统创建新的 `manual_id` 和首个 `manual_version_id`，并将文件名仅保存为来源信息

#### Scenario: 声明既有手册修订版
- **WHEN** 当前租户以 `revision` 模式上传文件并提供属于该租户的有效 `manual_id`
- **THEN** 系统在同一手册谱系下创建新的 `manual_version_id`，不创建并列手册

#### Scenario: 拒绝越权或不明确的修订声明
- **WHEN** 修订声明缺少 `manual_id`、引用不存在手册或引用其他租户手册
- **THEN** 系统拒绝创建版本和入库任务，MUST NOT 按文件名猜测目标手册

### Requirement: 版本化检索单元身份
每个检索单元 SHALL 同时具有版本内唯一的物理主键 `unit_pk` 和手册谱系内稳定的 `logical_unit_id`。`unit_pk` MUST 包含租户、手册、手册版本和逻辑单元范围；同一逻辑单元的不同版本以及不同租户的同名手册 MUST 能在索引中并存而不覆盖。

#### Scenario: 同一逻辑单元跨版本并存
- **WHEN** 同一手册的新版本继续包含某个未变逻辑单元
- **THEN** 新旧版本分别保存不同 `unit_pk` 的实体，并通过相同 `logical_unit_id` 建立谱系

#### Scenario: 跨租户同名手册不冲突
- **WHEN** 两个租户上传同名手册并生成相同结构的逻辑单元
- **THEN** 两个单元的物理主键不同，任一入库操作都不会覆盖另一租户实体

## MODIFIED Requirements

### Requirement: 知识库版本管理
每个可检索单元 SHALL 携带版本标识三元组（手册版本、解析器版本、embedding 模型版本）以及明确的 `tenant_id`、`manual_id`、`manual_version_id`、`document_id`、`unit_pk` 和 `logical_unit_id`。PostgreSQL SHALL 维护手册版本谱系和唯一当前版本；检索默认仅命中解析出的当前版本单元。被改版移除的单元 MUST NOT 被硬删除，而是保留历史实体并记录废止谱系，可按指定历史版本显式查询。新版本只有在解析、索引写入、完整性校验和受影响 FAQ 失效处理全部成功后才能切换为当前版本；失败 MUST 保留原当前版本继续服务。答案溯源与评测运行 SHALL 记录其依据的完整版本身份。

#### Scenario: 检索默认命中当前版本
- **WHEN** 用户在某手册上检索且未显式请求历史版本
- **THEN** 系统从 PostgreSQL 解析该手册当前 `manual_version_id`，只返回该版本单元

#### Scenario: 改版移除的单元被保留而非删除
- **WHEN** 手册改版后某逻辑单元不再出现于新版本
- **THEN** 旧版本实体被保留并记录废止谱系，默认检索不返回、但可按旧版本显式查询

#### Scenario: 新设备手册与既有手册共存
- **WHEN** 上传声明为新手册而非既有手册修订版
- **THEN** 系统创建独立 `manual_id`，与既有手册并列且互不切换版本或废止单元

#### Scenario: 新版本失败不影响当前版本
- **WHEN** 修订版在解析、索引写入、校验或 FAQ 失效处理任一阶段失败
- **THEN** 新版本标记失败，原 `current_version_id` 保持不变且查询继续使用原版本

### Requirement: 幂等与增量更新
入库管道 SHALL 幂等可重跑：同一 `manual_id` 和相同内容哈希的重复提交不产生重复版本或单元，其中非确定性视觉解析页 SHALL 按输入指纹与版本缓存解析产物。手册修订时，管道 SHALL 按逻辑身份与完整规范化内容指纹做增量 diff，并输出新增、复用向量、重新嵌入和移除动作。未变单元在 embedding 模型版本一致时 SHALL 复用向量，但 MUST 以新的 `unit_pk` 写入新版本实体并刷新来源页码与父子结构；内容变化或 embedding 模型版本变化 MUST 重新嵌入。故障码行 SHALL 以 code 关联谱系，同时比较现象、原因、处理等完整字段的内容指纹，MUST NOT 仅因 code 相同而判为复用。移除单元 SHALL 保留历史实体和废止状态。

#### Scenario: 重复提交保持幂等
- **WHEN** 同一手册相同内容被再次提交入库
- **THEN** 系统返回已有版本或幂等任务结果，索引中不新增重复版本实体，视觉解析页复用缓存产物

#### Scenario: 未变单元复用向量但写入新版本
- **WHEN** 修订版中的逻辑单元内容未变且 embedding 模型版本一致，但页码或父子结构变化
- **THEN** 系统复用旧向量并创建属于新 `manual_version_id` 的实体，来源与父子关系使用新版本值

#### Scenario: 故障码内容变化触发重嵌入
- **WHEN** 修订版保留同一故障码 code 但修改现象、原因或处理字段
- **THEN** 系统将该行判为内容变化并重新嵌入，其他真正未变的故障码行可以复用向量

#### Scenario: 移除单元保留历史谱系
- **WHEN** 修订版不再包含旧版本某个逻辑单元
- **THEN** 系统保留旧版本实体并记录移除或废止关系，新版本默认检索不返回该单元
