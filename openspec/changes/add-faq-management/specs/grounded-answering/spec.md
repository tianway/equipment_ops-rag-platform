## ADDED Requirements

### Requirement: FAQ 确定性答案溯源
FAQ 直出答案 SHALL 来自已发布主 FAQ的审核内容，并携带该 FAQ绑定的当前手册单元与页码引用。系统 SHALL 在查询追踪中记录实际命中问法、主 FAQ、主答案 revision、路由结果和回退原因；FAQ 直出 MUST NOT 调用 LLM 改写答案内容。

#### Scenario: FAQ 直出携带手册引用
- **WHEN** 唯一有效 FAQ通过精确匹配确定性直出
- **THEN** 响应包含主 FAQ审核答案及其绑定手册单元和页码引用

#### Scenario: FAQ 路由可追踪
- **WHEN** FAQ 命中或因状态、范围、来源、冲突或存储错误而回落
- **THEN** 查询追踪记录 `matched_faq_id`、`canonical_faq_id`、答案 revision 或明确的回退原因
