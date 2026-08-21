# HyperAgent M3 后主要实现 - 第 04 轮：API、领域模型与数据契约审查

> 日期：2026-08-19
> 审查范围：当前版本的前后端 DTO、Pydantic schema、Run capability snapshot、Foundation SQLite v9-v12 迁移、Web/MCP/附件接口。
> 本轮未发现新的已确认契约破坏。

## 实际检查范围

- `ApplicationSettings`、`WebSettingsRequest`、`EnvironmentVariableRequest`、`MessageAttachment`、`ModelCapability`、`RunSummary` 与 capability snapshot 的字段边界。
- `/application-settings`、`/web-settings`、`/environment-settings`、发送消息、图片附件、MCP 配置/目录等 API 的后端 schema 与前端 `api.ts` 调用。
- `Store.migrate()` 的 vision、Web 搜索预算、Provider 和图片附件 schema 增量；排队 Run 的 model/Web snapshot 固化。
- Context usage 的 provider usage 与估算退化条件。

## 已确认问题

本轮没有新的已确认问题。

## 已确认正常项

- Web 设置有意与旧 `/application-settings` 分离：后者保持既有 UI/权限设置合同，`web_search_provider` 从该响应排除；`/web-settings` 独立返回 provider、预算和 Tavily 配置状态，不返回 key。
- `WebSettingsRequest` 对 provider、每 Run 搜索次数和 Tavily key 更新采用 `extra=forbid` 与范围校验；选择 Tavily 前必须已有本机托管 key。
- Run 创建和“合并到尚未启动的排队 Run”都会把 `web_access` provider/搜索预算写进 capability snapshot；已排队或运行中的 Run 不会受 Settings 后续变化影响。
- 消息附件公开 DTO 只含二进制外的描述符；图片原始路径和 storage key 未进入前端消息、Run summary 或事件合同。
- MCP remote `env` 在配置中可定义局部覆盖值，连接时展开到 URL/header；remote 连接 DTO 不伪造 `env` 字段。`stdio` 的显式 env 合并是传输本身所需的不同合同。
- v9、v11、v12 的迁移分别补充视觉能力、搜索预算和 Provider；新库建表、旧库列补齐以及 schema 基线校验相互一致。
- Context usage 把 provider 的 `total_tokens` 作为“下一轮历史基线”（上一请求输入加已经进入历史的输出），并在该 usage 早于 compaction 时退回估算，语义与现有测试一致。

## 验证缺口或测试建议

- 应增加真实旧版本数据库样本的连续迁移测试：至少覆盖 v9 到 v12，验证既有 `application_settings` 行、模型 catalog 行与新增附件表在同一升级过程中可读、默认值正确、重复启动幂等。
- 前端对附件上传响应有运行时 shape 校验，但 Web settings、通用环境变量和 MCP config/settings 主要依赖 TypeScript 静态类型；建议为这些新增读取接口补最小 response validator 或 API 合同测试，特别是 Provider enum、整数预算和 `value_length`。
- 修复第 2 轮 MCP reveal token 边界时，前端 `mcpServerSettings` 与 `mcpServerConfig` 必须同步改为使用 Runtime token；该变更是跨轮合同交接，不在本轮重复列为新缺陷。

## 处理建议

- **无需立即修改领域模型或公开 DTO。** 保持“旧应用设置稳定、Web 设置专属”的分层，不把 Tavily key 或 provider 反向塞入通用 Settings 响应。
- **当前补测**：在一次后端 migration 集成测试和一次前端 API 合同测试中固定上述字段语义；以后新增 Web Provider 时仍以 `web.search` 结果合同为边界，Provider 私有字段不得泄露到 Run summary。
