# HyperAgent M4 内置工具扩展设计

状态：M4-0 基础已实现。本文定义后续 Web Access 的接入边界，不等同于已经提供联网搜索。

## 1. 目标与范围

M4 的产品能力是受控的 Web Access，而不是另一个 MCP Server，也不是通用浏览器自动化。

- 稳定工具合同：`web.search`、`web.open`。
- 工具由 HyperAgent 进程内实现并直接注入 Deep Agents。
- 首期只支持搜索、读取和来源引用；不支持登录、表单提交、发布、下载执行或浏览器自动化。
- `web.research` 是后续基于这两个工具编排的 Agent/Workflow，不属于 M4 的工具层或首个 Provider 实现。

M4-0 只建设工具扩展底座：不会修改 MCP 配置、`capability_refs` API、Run 数据库 schema 或 Composer UI。Web Provider、用户选择入口和引用呈现留给紧随其后的 M4-1。

## 2. 设计约束

1. 不在 `runtime.py` 为每种内置工具增加专用分支。
2. 不做动态 Python 插件、用户目录扫描、工具市场或万能 `ToolRegistry`。
3. 复用现有 Deep Agents 工具循环、权限 interrupt/resume、Run 事件和取消机制。
4. MCP 仍按其现有生命周期加载；内置工具只是第二种工具来源。
5. 每个 Run 都只使用新建的工具 bundle，不能跨 Run 共享带连接状态的 Provider。

## 3. 物理结构

```text
BuiltinToolCatalog (static first-party factories)
  -> ToolBundle
       ToolBinding(web.search, source=builtin, requires_approval=...)
       ToolBinding(web.open,   source=builtin, requires_approval=...)
       optional close callback

McpRunToolSet
  -> ToolBundle bindings (source=mcp, requires_approval=true)

DeepAgentsAdapter
  -> merge bindings -> create_deep_agent(tools=[...])
  -> ToolRunEventCallback(name -> source)
  -> cancel / terminal close through ToolBundle.close()
```

实现位于 `backend/app/tooling.py`：

- `ToolBinding`：单个 LangChain/Deep Agents 可接收工具的名称、来源及审批要求。
- `ToolBundle`：工具列表、名称到来源映射、需审批的工具名称以及幂等关闭钩子。多个 bundle 关闭时按反向顺序释放资源。
- `BuiltinToolCatalog`：只接受应用组合阶段显式注册的 `builtin:<name>` 工厂，并为一个 Run 解析出新 bundle。它不发现或执行第三方代码。

`RunRequest.builtin_tool_bundle` 是内部注入点，默认 `None`，所以旧的 MCP-only 和普通聊天路径不变。Runtime 将 MCP 加载出的工具追加为 `source=mcp` binding，再把全部工具一次性传给 `create_deep_agent()`。

## 4. 权限、审计与生命周期

`ToolBinding.requires_approval` 表示在非 Full access Run 中是否应触发 Deep Agents 原生 interrupt：

- MCP 的 schema 不足以可靠判断副作用，因此延续现有规则：所有 MCP 工具均需审批。
- 未来 Web Access 的 `web.search` / `web.open` 将在 M4-1 根据网络访问策略显式设定该值，不能默认绕过 Controlled access。
- Full access 保持当前行为，不为这些 external tool 强加 interrupt。

工具回调和 Approval 使用同一个 `name -> source` 映射。`tool.started`、`tool.completed`、`tool.failed`、`approval_required` 与 `approval_resolved` 都会保留 `tool.source = "builtin"` 或 `"mcp"`，无需从工具名猜测。映射仅包含工具名和来源，不含 Web 查询、API key、headers 或工具输出。

`ToolBundle.close()` 在取消和 Run 终态都会调用，且只执行一次。MCP 现有的 `McpRunToolSet.close()` 被作为 bundle 的关闭钩子，因此已有的 stdio/HTTP 会话清理与阻塞调用取消语义不变。后续 Web Provider 如有 HTTP client、限流器或临时资源，也必须通过同一钩子关闭。

## 5. M4-1 Web Access 接入

M4-1 将在应用组合处静态注册 `builtin:web-access`，工厂为每个 Run 创建 `WebProvider` 和如下工具：

```text
web.search(query, max_results?, domains?, freshness?)
  -> normalized result list: title, url, snippet, published_at?

web.open(url, cursor?, max_chars?)
  -> normalized readable document: url, title?, text, next_cursor?, citations
```

Provider 可以是直接 HTTP 搜索 API 加 URL 内容提取，也可以是单一受信任服务适配器；选择由成本、地域和可用性决定。无论具体 Provider 如何变化，模型和后续 `web.research` 只依赖上述工具名和结构化结果。

首次接入还必须完成：

- 将 `builtin:web-access` 作为内部能力解析到每个 Run 的 fresh bundle；不在 Settings 中伪装成 MCP Server。
- 设置网络超时、响应大小上限、允许的 URL scheme、重定向和私有地址拦截策略。
- 持久化最小化引用信息，避免保存完整页面正文或 Provider 密钥。
- 在 Controlled access 下验证批准、拒绝、恢复、取消和 Provider 失败。

## 6. 验收边界

M4-0 已验证：静态 catalog 解析、重名防护、来源映射、审批事件来源、MCP 与内置工具的统一关闭，以及现有 MCP 阻塞调用取消。

M4-1 完成条件：普通聊天仍无网络工具；只在明确启用 Web Access 的 Run 中可见 `web.search` / `web.open`；两者在权限、取消、失败和 Timeline 中可解释；真实搜索和页面打开结果可回归测试。`web.research` 只在此后以独立 Agent/Workflow 立项。
