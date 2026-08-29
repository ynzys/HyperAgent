# HyperAgent M4 Web Research 设计

状态：M4-2 已实现并冻结；本文记录已落地的内置 Tavily Research 边界、官方 Tavily MCP 备用通道与后续非目标。

本文在 `docs/HyperAgent-M4-内置工具扩展设计.md` 的 Web Access 基础上，定义 Tavily Research 的接入边界。目标是提供一次可控的深度研究任务；官方 Tavily MCP 作为外部备用通道保留，但不被复制为内置工具合同，也不参与自动回退编排。

## 1. 决策

内置主路径采用进程内的 first-party capability：

```text
builtin:web-research
  -> web_research
  -> Tavily Research API adapter
```

`builtin:web-access` 保持现有合同，只提供 `web_search` 和 `web_open`。Research 是独立 capability，拥有独立的 Run 快照、预算、外发提示和失败边界。

官方 Tavily MCP 作为备用路径：

- Tavily MCP：通过 M3 的通用 MCP 设置、信任和按 Run 选择加载。它提供 Tavily 原生的搜索、打开、研究和爬取工具，适合需要完整供应商工具集的场景；它不复用 `builtin:web-research` 的单任务合同，也不与内置路径自动切换。
- Tavily Skill：Skill 负责研究方法和提示，不负责 API key、任务状态和 HTTP 生命周期。
- 额外 HyperAgent Agent：Tavily Research 本身已经是远程研究 Agent，第一阶段再包一层会重复规划、增加成本和取消复杂度。

## 2. 运行合同

能力引用：`builtin:web-research`。

工具合同：

```text
web_research(
  input,
  model?,
  output_length?,
  include_domains?,
  exclude_domains?
)
```

首期只接受非空 `input`、`model`（`mini`、`pro`、`auto`）、`output_length`，以及 `include_domains`、`exclude_domains` 两组各最多 20 个域名。两个域名参数的模型可见 Schema 都是字符串数组，并明确要求传入实际 JSON 数组、无筛选时省略字段；Adapter 额外兼容可解析为数组的 JSON 字符串，普通字符串仍按类型错误拒绝。`output_schema`、`citation_format`、`files` 和用户可控的完整 Tavily payload 暂不暴露，避免把供应商合同泄漏到 HyperAgent 的稳定工具合同中。

稳定输出：

```json
{
  "ok": true,
  "status": "completed",
  "request_id": "...",
  "model": "mini",
  "report": "...",
  "provider": "tavily"
}
```

Tavily 返回的来源元数据不进入模型可见的稳定输出，避免 URL 列表引导后续的重复访问。Adapter 只校验其为列表，并将数量保留在服务端审计事件中；不会将来源 URL、标题、`favicon`、`snippet` 或供应商未知字段写入稳定输出。

可恢复错误统一返回 `ok: false`、`status: failed` 或 `status: cancelled`、稳定 `error.code` 和必要的 `request_id`。API key 不进入工具输入、输出、Run snapshot、事件、Timeline 或日志。

## 3. Tavily adapter

Adapter 只负责 Tavily HTTP 合同，不负责 Agent 规划：

1. `POST /research` 创建任务并取得 `request_id`。
2. 第一阶段使用非流式轮询：按有限退避调用 `GET /research/{request_id}`，直到 `completed`、`failed` 或本地取消/超时。
3. 从 Tavily 响应中读取报告，验证 sources 为列表仅用于审计其数量，并丢弃来源详情和未知字段。
4. 所有请求使用 Runtime 已管理的 `TAVILY_API_KEY`；不接受来自模型或用户消息的 key。

SSE streaming 保留为后续优化。它可以降低等待期间的空白感，但需要新增研究进度事件、重连和前端展示合同，不作为第一阶段完成条件。

## 4. 预算、超时与取消

- 每个 Run 默认最多 1 次 Research 任务；Research 任务不消耗 `web_search` 计数。
- Run 创建时将 Research 配置写入 `capability_snapshot.web_research`，至少包含合同版本、模型、任务上限和总超时。运行中修改 Settings 不影响已创建或已排队 Run。
- 创建任务和轮询共享一个有限总超时；单次 HTTP 请求使用更短的 connect/read timeout。
- Runtime 的取消事件传入 provider。取消会停止本地轮询并关闭 HTTP client；不能保证远程 Tavily 任务已被服务端删除，因此报告为 `cancelled`，不自动重试。
- 只有连接失败、HTTP 429/5xx 等明确暂态错误可进行一次短延迟重试；参数错误、无 key、余额不足、权限错误和 Tavily `failed` 状态不重试。
- Tavily 官方 Research 创建限制和 credits 属于外部服务约束；HyperAgent 只做本地任务数和总超时保护，不假装精确预测 credits。

## 5. 安全与外发知情

Research 输入会发送到 Tavily，并由 Tavily 继续访问公开网络。启用 capability 的设置/聊天入口必须明确提示外发边界：不要放入密钥、凭据、个人敏感信息或未授权资料。

报告及其中可能出现的引用都视为不可信外部数据。启用 `builtin:web-research` 的 Run 会额外注入外部研究边界：公开网络信息只能通过本次 Run 启用的网络工具获取（`web_research`，以及并列启用时的 `web_search`/`web_open`）；Run 的任何阶段都不得通过 `execute`、Shell、HTTP 客户端或其他工具访问、核验、补充或跟进网站。原始来源元数据不会交给模型。

该边界只限制外部网络访问，不是“禁止工具”：用户明确要求的本地任务（例如写 Markdown、检查用户提供的工作区文件）仍可使用本地工具，但不得借此获取或核验公开网络信息。只有用户在当前消息中明确要求外部二次核验，才允许解除边界。这是模型行为约束，不替代未来对 Shell 外连进行的硬隔离。

Research 不提供任意 URL 抓取或附件上传；域名过滤只作为 Tavily 请求约束，不能替代 HyperAgent 的 URL 安全校验。

## 6. 事件与持久化

第一阶段只把最终报告作为一次可见工具结果交给模型，并保留 `tool.called`、`tool.completed`、`tool.failed`/`tool.cancelled` 审计事件。事件只包含 capability、工具名、状态、耗时、request_id 摘要和来源数量，不包含输入全文或报告全文。

最终报告由模型决定是否写入聊天正文；Runtime 不额外复制一份隐藏 assistant 消息。Run snapshot 保存可恢复所需的非敏感配置，不保存 Tavily key。

## 7. 非目标

当前冻结范围不实现：

- 内置工具与 Tavily MCP 之间的自动 fallback、动态 MCP 注册或结果合并。
- Tavily Skill 作为执行层。
- 自建 Research Agent、子 Agent 或并行研究编排。
- SSE 进度流、断线重连、服务端任务删除。
- `output_schema`、`citation_format`、`files` 和附件上传。
- 精确 credits 预估、组织级配额和跨 Run 缓存。

## 8. 验收标准

- 普通聊天和仅启用 `builtin:web-access` 的 Run 看不到 `web_research`。
- 显式启用 `builtin:web-research` 时，每 Run 获得一个新建、可关闭的 Research bundle。
- Tavily key 缺失、无效输入、超时、取消、429/5xx、供应商失败和成功报告都有稳定结构化结果。
- 成功结果不包含 Tavily 来源 URL；服务端审计仍记录来源数量。
- Run snapshot、恢复、取消和 ToolBundle 关闭不泄露 key，且不会改变已有 `web_search`/`web_open` 行为。
- 官方 Tavily MCP 可作为独立备用通道配置、选择和调用，不改变内置 `web_research` 的合同。
- 后端回归、前端测试/构建、`git diff --check` 和浏览器 smoke verification 全部通过。

## 9. 参考

- <https://docs.tavily.com/documentation/api-reference/endpoint/research.md>
- <https://docs.tavily.com/documentation/api-reference/endpoint/research-get.md>
- <https://docs.tavily.com/documentation/api-reference/endpoint/research-streaming.md>
- <https://docs.tavily.com/documentation/api-credits.md>
- <https://docs.tavily.com/documentation/rate-limits.md>
