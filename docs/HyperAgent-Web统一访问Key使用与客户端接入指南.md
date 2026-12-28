# HyperAgent Web 统一访问 Key 使用与客户端接入指南

> 本指南对应当前 Web 多用户实现。它描述普通用户、管理员和外部客户端实际可以使用的 Key 合同；平台管理 API、模型 Provider Key 和 MCP 服务凭据不属于统一访问 Key。

发行版内置 Agent 目前只有 `industry-intelligence`。本指南中的
`specialized-geotech-assistant` 是 Geotech 外部客户端同步到自己项目的 Profile 示例，不是 HyperAgent
内置 Agent，也不会因创建账号、Key 或会话而自动出现。外部客户端应先完成项目级集成同步，再使用该 Profile。

## 1. 先理解三个对象

```text
账号（Account）
  ├─ Web 登录会话：浏览器登录、设置和管理页面
  └─ 统一访问 Key：脚本、CLI、业务系统和客户端调用同一个 Web API
       └─ 可进一步限制 scope、Agent 和项目
```

Key 是账号的调用凭据，不是新的用户、租户或项目。客户端通过 Key 创建的会话、项目内对话、Run 和附件仍归 Key 所属账号；撤销 Key 不会删除已经创建的业务数据。一个账号可以创建多把 Key，用名称区分“本机脚本”“Geotech 客户端”“业务系统”等用途，但名称不会改变权限。

网页使用 Cookie session，程序调用使用 `Authorization: Bearer`。两者进入同一套账号授权、项目归属、Agent/模型授权、额度和并发检查；管理员的 Key 也不能调用管理员控制台 API。

## 2. 创建和管理 Key

1. 管理员先给账号开启 API 使用资格和服务权限，并授权至少一个可用 Agent/模型或其他有效服务范围。
2. 用户登录 Web，在“设置 → API Key”独立页面中创建 Key，填写显示名称、scope、可选 Agent/项目限制和有效期。Agent 选项来自账号可用的共享目录及可见项目目录，无需手填名称；不勾选“限制到指定 Agent”表示继承账号当前授权。
3. 创建时需要再次输入当前账号密码。明文 Key 只在创建成功响应中返回一次，页面刷新后不能再次查看。
4. 将明文 Key 保存到客户端服务端的密钥存储中；不要提交到 Git、写入浏览器代码、URL、SSE 查询参数或日志。
5. 在同一页面可以查看脱敏 Key、scope、Agent/项目限制、状态和到期时间，也可以撤销 Key。撤销立即阻止后续认证，已撤销的 Key 不会因恢复数据库副本而重新生效。

创建接口（通常由 Web 页面调用）是：

```text
POST /api/web/v1/me/access-keys
```

该接口需要登录 session、CSRF 校验和当前密码，不接受另一把 Key 代办。请求示例：

```json
{
  "name": "geotech-client",
  "password": "当前账号密码",
  "scopes": ["catalog:read", "sessions:create", "sessions:read", "runs:create", "runs:read"],
  "allowed_agents": ["specialized-geotech-assistant"],
  "project_ids": ["project-id"],
  "expires_in_days": 90
}
```

此处的 `allowed_agents` 仅为示例：该名称必须对应账号可见并已获授权的 Agent Profile；Key 限制不能创建或安装 Agent。

`allowed_agents` 和 `project_ids` 省略或设为 `null` 表示不在 Key 层进一步收窄；实际请求仍受账号当前授权和项目归属限制。有效期必须为 1–90 天；省略表示按平台允许的永久 Key 策略处理。每个账号最多保留 10 把有效 Key。

新签发格式为：

```text
ha.<key-id>.<random-secret>
```

服务端只保存 secret 摘要。新客户端只使用 `ha.`；旧 `ha2` 凭据仅在兼容期内接受，不再签发。

## 3. Scope 对照表

| Scope | 用途 |
|---|---|
| `catalog:read` | 查看账号可见项目、Agent、模型、Skills、MCP 使用目录、项目树和资源读取 |
| `sessions:read` | 读取项目/会话、Agent Service 会话和会话相关状态 |
| `sessions:create` | 创建项目内会话，或创建 Agent Service 会话 |
| `sessions:update` | 修改会话标题、模型、归档/恢复、压缩等 |
| `sessions:delete` | 删除会话或 Agent Service 会话 |
| `runs:create` | 在已有会话中发送消息、创建 Run |
| `runs:read` | 读取 Run、事件日志或 SSE 事件流 |
| `runs:cancel` | 取消自己的 Run |
| `approvals:decide` | 对自己有权访问的审批作出决定 |
| `attachments:read` | 读取自己会话中的附件 |
| `attachments:write` | 上传、删除或从项目图片创建会话附件 |
| `workspace:write` | 上传文件到项目目录，或将所属会话的附件复制到项目目录 |
| `agent-service:sync` | 将客户端自己的 Agent Profile 和 MCP 配置同步到指定项目 |

Scope 只能缩小账号能力，不能扩大账号授权。账号停用、API 资格关闭、Agent/模型授权撤回、项目转移或 Key 过期都会立即影响旧 Key。未授权资源统一按不可见处理，客户端不要依赖错误响应判断其他账号是否存在。

### 把文件保存到项目

使用 Bearer Key 写入工作区时，需要单独授予 `workspace:write`。只有 `attachments:write` 的旧 Key 需要补充授权。浏览器登录用户沿用账号授权和 CSRF 校验。

| 操作 | 请求 | 参数 |
| --- | --- | --- |
| 上传本地文件 | `POST /api/web/v1/projects/{project_id}/resources/upload` | multipart 表单，`file` 为单个文件，最大 500 MiB，可选 `directory` |
| 保存会话附件 | `POST /api/web/v1/projects/{project_id}/resources/from-attachment` | JSON，必填 `conversation_id`、`attachment_id`，可选 `directory`。附件必须属于该项目下的指定会话。 |

`directory` 指向已有的项目相对目录，省略时写入项目根目录。成功返回 `path` 和 `revision`。重名返回 HTTP 409，可更换目标目录，上传本地文件时也可先改名。删除会话附件不会删除项目副本。

## 4. 普通客户端调用流程

以下示例假设服务地址为 `http://127.0.0.1:8768`，生产环境应使用 HTTPS。把 Key 放在客户端服务端环境变量或密钥管理系统中：

```powershell
$base = "http://127.0.0.1:8768/api/web/v1"
$headers = @{ Authorization = "Bearer $env:HYPERAGENT_ACCESS_KEY" }
```

### 4.1 查找可用项目

```powershell
$projects = Invoke-RestMethod "$base/projects" -Headers $headers
$projects.items
```

需要 `catalog:read`。返回的项目只包含当前账号可见且未被 Key 的 `project_ids` 限制排除的项目。

### 4.2 创建会话

```powershell
$body = @{ model_id = "授权的模型 ID" } | ConvertTo-Json
$conversation = Invoke-RestMethod "$base/projects/$projectId/conversations" `
  -Method Post -Headers $headers -ContentType "application/json" -Body $body
$conversation
```

需要 `sessions:create`。普通用户必须选择账号已获准的模型；管理员 Key 可以使用管理员当前可用目录，但仍受 Key scope 和项目限制影响。

### 4.3 发送消息并读取结果

```powershell
$body = @{ content = "请处理这份工程数据" } | ConvertTo-Json
$submitted = Invoke-RestMethod "$base/conversations/$conversationId/messages" `
  -Method Post -Headers $headers -ContentType "application/json" -Body $body
$runId = $submitted.run.id

# 轮询持久事件，适合脚本和服务端程序
$events = Invoke-RestMethod "$base/runs/$runId/event-log" -Headers $headers
$events.events
```

发送消息需要 `runs:create`，读取事件需要 `runs:read`。需要实时显示时，客户端可以使用：

```text
GET /api/web/v1/runs/{run_id}/events
Authorization: Bearer ha....
```

SSE 断线重连时使用 `Last-Event-ID` 或 `after`，不要把 Key 放在 URL 中。Run 结束后仍可用 `event-log` 获取持久结果。

### 4.4 取消 Run

```powershell
Invoke-RestMethod "$base/runs/$runId/cancel" -Method Post -Headers $headers
```

需要 `runs:cancel`。只能取消当前账号可见且 Key 有权访问的 Run。

## 5. Geotech 等外部 Agent Service 客户端

外部客户端可以把自己的 Agent Profile 和 MCP 配置自动同步到一个账号项目。同步调用必须由客户端后端发送，不能把 MCP Bearer 凭据放到浏览器。
同步的 Profile 属于指定项目，需通过这一步创建后才可在该项目的 Agent Service 会话中使用；它不是发行版内置 Profile。

### 5.1 同步配置

```text
PUT /api/web/v1/projects/{project_id}/agent-service/integration
Authorization: Bearer ha....
Content-Type: application/json
```

请求体：

```json
{
  "agent_name": "specialized-geotech-assistant",
  "agent_content": "完整的 AGENT.md，schema_version: 2",
  "server_id": "geotech-workbench",
  "mcp_url": "https://geotech.example.com/mcp",
  "mcp_bearer": "仅由 HyperAgent 服务端连接 MCP 使用的凭据",
  "model_ids": ["授权模型 ID"]
}
```

需要 `agent-service:sync`。Profile 必须只声明本次提供的项目级 MCP，拒绝原生工具、Skill、脚本和内置工具；服务端会先在临时目录解析 Profile、连接 MCP 并发现工具，验证通过后才替换项目配置。失败不会覆盖上一份成功配置。

同步成功返回 `status`、`project_id`、`agent_name`、`content_hash`、`server_id`、工具名和模型 ID，不返回 MCP 凭据。重复同步是幂等更新；`agent_name` 和 `server_id` 一旦建立不能换成另一个名称。

查询最近一次同步回执：

```text
GET /api/web/v1/projects/{project_id}/agent-service/integration
Authorization: Bearer ha....
```

需要 `catalog:read`，不会发起实时 MCP 健康检查。

### 5.2 创建和复用外部会话

```text
POST /api/web/v1/projects/{project_id}/agent-service/sessions
Authorization: Bearer ha....
Content-Type: application/json
```

请求体：

```json
{
  "external_key": "geotech-user-123-session-1",
  "title": "边坡分析",
  "context": "工程上下文，可为空",
  "agent_name": "specialized-geotech-assistant",
  "model_id": "授权模型 ID"
}
```

需要 `sessions:create`。同一账号、项目、Agent 下再次使用相同 `external_key` 会复用原会话；如果指定了不同模型，服务端返回冲突，客户端应创建新的外部 session key。返回值包含 `session_id` 和对应 `conversation_id`，后续消息、事件和取消仍使用通用 `/conversations`、`/runs` 路由。

外部会话查询需要 `sessions:read`；删除需要 `sessions:delete`。Agent 必须同时满足账号授权和 Key 的 `allowed_agents` 限制，模型必须属于同步配置且在账号当前授权内。

## 6. 错误处理和撤销语义

| 状态码 | 含义 | 客户端动作 |
|---|---|---|
| `401` | Key 不存在、格式错误、过期、撤销或账号不可用 | 停止重试，提示重新配置 Key |
| `403` | scope 不足、账号权限不足、Agent/模型不在授权范围 | 不要盲目重试，检查管理员授权和 Key 限制 |
| `404` | 项目、会话、Run 不属于当前账号或 Key 项目范围 | 按资源不存在处理，不枚举其他账号资源 |
| `409` | 会话状态冲突、模型切换冲突或同步前置状态不满足 | 读取当前状态后决定复用、创建新会话或重新同步 |
| `422` | Agent/MCP 配置验证或同步失败 | 保留旧配置，修正请求后再同步 |
| `429` | 账号额度、并发或限速达到上限 | 按响应提示退避，不通过多 Key 绕过账号限制 |

撤销 Key 只影响该 Key 后续请求，不删除账号资源。账号权限收紧、账号停用和全局安全处置可能同时影响网页 session、所有 Key 和正在运行的任务；外部客户端应监听失败并重新查询权限，不缓存长期有效的授权结论。

## 7. 与历史 App Key 的关系

旧客户端使用的 `X-HyperAgent-App-Key`、`/agent/v1/*` 和旧 App 归属只在保留旧协议的历史部署中作为兼容合同单独保留；当前 Web profile 对这些入口 fail-closed。它们不是新 Key 的别名，也不会自动迁移到新账号空间。新客户端应直接升级为本指南的 Bearer Key；如果必须继续运行旧客户端，请按[历史 Agent 集成协议](agent-service-integration.md)处理，并明确记录其兼容范围、归属和撤销方式。

## 8. 安全和部署清单

- 生产环境只通过 HTTPS 传输 Key，开发环境也不要把 Key 提交到仓库。
- Key 只放在客户端服务端，不放在 React/Vite 前端包、浏览器 localStorage、URL 或 SSE URL。
- 为不同系统创建不同名称和最小 scope 的 Key；发生泄露时只撤销受影响的 Key。
- 用 `project_ids` 和 `allowed_agents` 收窄 Key，而不是依赖客户端自己隐藏菜单。
- 保留 Key 创建、同步、撤销和失败审计记录；不要记录完整 Key、MCP Bearer 或模型 Provider Key。
- 部署时保证 Web 服务使用固定数据根，并让 Key 数据库、Runtime 数据库和项目根由同一个 Web 实例管理；不要让第二个实例复用同一数据目录。
