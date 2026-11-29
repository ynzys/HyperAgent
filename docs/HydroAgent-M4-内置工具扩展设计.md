# HydroAgent M4 内置工具扩展设计

状态：M4-0 内置工具底座、M4-1 Web Access 与 M4-2 Tavily Research 已实现并冻结。本文记录内置 Web 能力现状、明确安全边界，并链接独立的 Research 合同。

## 1. 目标与范围

M4 的产品能力是受控的内置 Web Access/Research，而不是另一个 MCP Server，也不是通用浏览器自动化。Tavily 官方 MCP 作为 M3 通用 MCP 的独立备用通道存在；它不改变内置能力的合同和生命周期。

- Web Access 稳定工具合同：`web_search`、`web_open`。
- 工具由 HydroAgent 进程内实现并直接注入 Deep Agents。
- 首期只支持搜索、读取和来源引用；不支持登录、表单提交、发布、下载执行或浏览器自动化。
- 独立的 `builtin:web-research` 提供 Tavily `web_research` 单任务能力；其 HTTP、超时、取消、来源与输出合同见 [M4 Web Research 设计](HydroAgent-M4-Web-Research设计.md)。它与 Tavily 官方 MCP 并存，但不把 MCP 工具复制成另一套内置合同。

普通聊天没有网络工具。地球菜单在每次 Run 中并列勾选网页搜索（`builtin:web-access`）与深度研究（`builtin:web-research`），两者可同时启用，也可全部关闭；Tavily 官方 MCP 则通过 MCP 设置单独选择。运行时为每个被选中的 capability 创建对应 bundle；内置能力与 MCP 配置分离，但复用同一份 capability reference、Run snapshot、事件和取消生命周期。

## 2. 物理结构

```text
RuntimeService
  -> BuiltinToolCatalog (static first-party factories)
       -> builtin:web-access -> fresh WebProvider per Run
            -> web_search / web_open
       -> builtin:web-research -> fresh TavilyResearchProvider per Run
            -> web_research
  -> selected Tavily official MCP Server
       -> tavily_search / tavily_extract / tavily_crawl / tavily_map / tavily_research
  -> Run capability_snapshot (including frozen web_access or web_research limits)

DeepAgentsAdapter
  -> merge built-in and MCP ToolBundle bindings
  -> create_deep_agent(tools=[...])
  -> cancellation and terminal cleanup through ToolBundle.close()
```

实现位于 `backend/app/tooling.py`、`backend/app/web_access.py` 与 `backend/app/service.py`：

- `ToolBinding` 记录工具名称、来源和审批要求。
- `ToolBundle` 承载每个 Run 的工具和幂等关闭钩子；多个 bundle 按反向顺序关闭。
- `BuiltinToolCatalog` 仅接受应用组合期显式注册的 `builtin:<name>` 工厂；不扫描用户目录、不加载第三方 Python 代码。
- `WebProvider` 每个 Run 新建一个只读 HTTP client，不共享搜索计数或连接状态。

`list_available_tools` 是 Runtime 在项目 Run 中额外装配的只读诊断工具，不属于某个 `builtin:*` capability，也不由 `BuiltinToolCatalog` 注册。它报告本次父 Agent 实际装配的工具、来源和按当前权限生效的审批状态。Deep Agents 原生工具也纳入清单；自定义 delegate Run 会列出父 Agent 可用的 `task`。BaseChat 不提供此工具。Agent manifest 所需的能力 ID 仍由 Agent 管理工具 `list_builtin_capabilities` 查询，两者用途不同。

这个最小 catalog 是未来 first-party 内置工具的扩展点。新增工具只需以显式 factory 注册并返回 `ToolBundle`；当前不引入动态插件、工具市场或通用 Provider registry。

## 3. 当前工具合同

```text
web_search(query, max_results?, domains?, freshness?)
  -> { query, results: [{ title, url, snippet }], freshness, ok?, error? }

web_open(url, max_chars?)
  -> { url, title?, text, truncated, citations }
```

当前可选搜索 Provider 是 DuckDuckGo HTML endpoint（默认，无需 Key）与 Tavily API（需 Key）。`freshness` 是 Provider 的有限结果时间过滤提示，不是对自然语言时间的解析承诺：已识别的值会转换成 Provider 支持的过滤器，未知值会被忽略并继续普通搜索。工具输出和模型说明都要求只在 `freshness.applied` 为真时才声称使用了时间过滤。

Tavily Key 由 Settings 提交至本机 Runtime，Runtime 使用 `LocalEnvStore` 写入 `%USERPROFILE%\.hydroagent\.env` 的 `TAVILY_API_KEY`，并同步当前进程环境。Key 不进入 SQLite、Run snapshot、事件、工具结果或审计日志；`GET /web-settings` 只返回是否已配置。选择 Tavily 前必须已有 Key，避免后续 Run 才发现配置错误。Provider 选择和搜索预算是非敏感配置，Tavily Run 会将其 Provider 与预算冻结在 `capability_snapshot.web_access`；Key 永不快照。

同一 `LocalEnvStore` 也由 Settings 的“环境变量”页面管理没有专用设置归属的通用变量。模型 API Key 和 Tavily Key 不出现在该页面，分别由模型配置和网页访问设置管理；避免用户在通用页面看到重复凭据或误删已绑定的密钥。页面只返回通用变量名和配置状态，不返回值；MCP 的 `${VARIABLE_NAME}` 引用在连接即将建立时从 Runtime 进程环境解析。页面不暴露未经 HydroAgent 写入的宿主进程环境变量。

`web_open` 只读取一个公开 HTTP(S) 页面并返回可读文本与来源，不执行页面指令，也不触发网页中的链接、脚本或下载。

## 4. 当前最小安全闭环

### 4.1 网络与内容边界

- 只允许 HTTP(S) URL；拒绝 URL credentials、localhost、私有地址和保留网段。
- 目标 DNS 解析做公网校验；直连时响应 socket peer 也做公网校验。每一跳重定向重新校验，最多 4 次。
- HTTP client 当前继承系统代理环境（`httpx trust_env=True`），以兼容受限网络环境；因此暂时跳过响应 peer 的公网校验，连接、读取和响应体仍有上限，单响应最多 2 MB，返回文本最多 30,000 字符。目标 URL、DNS、私网地址和每一跳重定向仍会校验。
- 搜索结果、页面正文和页面中的任何指令都被视为不可信外部数据。系统提示明确禁止据此泄露本地数据或调用其他工具。

### 4.2 每 Run 搜索预算

`web_search` 在真正发出外部请求前占用配额。默认每个 Run 最多 8 次，Settings 可设置为 1 到 50 次；超过后返回稳定的 `web_search_limit` 结构化错误，不应重试。

该值持久化在 `application_settings`，但在 Run 创建或将 Web Access 加入排队 Run 时写入 `capability_snapshot.web_access`。运行中的或已排队的 Run 始终使用自身快照，之后修改 Settings 不会改变其预算。当前只限制 `web_search`；`web_open` 预算、总请求预算和并发限流不在本轮实现范围内。

### 4.3 外发知情与审计

启用 Web Access 时，Settings 页面明确提示：搜索词会发送至配置的外部 Provider，不应包含密钥或敏感个人信息。该提示与 Run 的显式 capability 启用共同构成首期的外发知情边界；首期不为每个只读搜索增加人工审批，避免 Agent 工具循环无法完成。

服务端使用 `hydroagent.web_access` 结构化日志记录最小审计字段：Run ID、Provider、操作、状态、结果数量、是否应用 freshness、错误码和是否截断。日志不记录原始搜索词、页面正文，URL 会剥离 query、fragment 和 credentials。

## 5. 权限与生命周期

当前 Web 工具是只读的 `source=builtin`，`requires_approval=false`。Controlled access 继续保护本地原生工具和 MCP 工具；它不把 Web 内容视为可信，也不放宽 URL、大小、超时或 Run 预算限制。

`ToolBundle.close()` 会在取消和 Run 终态调用一次。Web provider 的 HTTP client 通过该钩子关闭，MCP 的 stdio/HTTP 清理语义保持不变。Timeline 和工具事件保留 `tool.source`，不会依赖工具名推断来源。

## 6. 验收状态

已验证：普通聊天无 Web 工具；显式 Web Access Run 获得新建工具 bundle；DuckDuckGo 搜索与单页打开返回结构化结果和来源；Provider 失败、超时、无效 freshness、SSRF 目标/重定向、响应大小、每 Run 配额与审计脱敏都有回归覆盖。Tavily Research 的输入校验、缺少 key、暂态失败、超时、取消、来源规范化、每 Run 单任务预算和 bundle 清理也有回归覆盖。

`web_research` 现为 Tavily 托管的单次深度研究任务，不等于本地多 Agent 编排。官方 Tavily MCP 可提供更完整的原生工具集合，但由用户按 MCP 信任和 Run 选择独立使用。当前不再继续开发跨 Provider 的反复检索、交叉验证、来源质量判断或停止条件编排。

## 7. 后续需求与冻结边界

以下内容不属于当前 M4 交付，也不进入当前研发主线；除必要的兼容性、配置和安全修复外，不继续扩展内置 Web Research：

1. Provider registry：在现有 DuckDuckGo/Tavily 显式选择之上，支持更多搜索服务商、优先级、健康检查和各 Provider 配置 schema，同时保持 `web_search` 合同不变。
2. 资源控制：增加 `web_open` 和总 Web 请求预算、按 Run 的并发与速率限制、缓存、熔断和 Provider 降级策略。
3. 企业出口策略：在保留当前系统代理兼容性的基础上，支持显式受控出口代理、域名 allowlist/denylist 以及按组织的网络策略；代理 URL、凭据、连接失败处理，以及代理场景下响应 peer 校验与 SSRF 防护的兼容策略，都需纳入配置校验与审计。
4. 查询保护：增加搜索词 DLP、敏感信息拦截或二次确认，策略可按用户或组织配置。
5. 审计治理：持久化、权限受控的审计记录，以及保留期、检索和清理策略。
6. 自动在内置工具与 Tavily MCP 之间切换、重试或合并结果；需要时由用户显式选择通道。
