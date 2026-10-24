# HydroAgent M3：MCP 能力集成详细设计

> 状态：M3 MCP 基础版已闭环；首版随 `v0.1.7` 交付，当前以 `v0.2.29`（2026-09-02）为验证基线。后续 UI 统一提交为 `1ba6c0db`，不改变 MCP API、持久化或信任边界；`v0.2.29` 新增 Agent Profile（M5）内置 `research-analyst` agent 与 macOS dmg 发布流。自动升级第一阶段已在该版本完成，不改变 MCP API、持久化或信任边界。
>
> 验证：用户已完成配置、安装、选择和真实 stdio MCP 工具调用手测；自动化覆盖真实 stdio 与 Streamable HTTP loopback 的握手、枚举、调用、取消、stdio 子进程退出，以及 MCP Tool 的批准/拒绝恢复。
>
> 已接受边界：Run 按动态 `capability_refs` 在启动时解析配置，不承诺旧 MCP 配置的可重放执行；完整脱敏审计快照列为 MCP-P1-02 后续项。Prompt/Resource 当前只枚举和展示，不提供读取或注入桥。
>
> 当前路线：M3 已完成 MCP 的管理、发现、枚举、信任和按需装配；M4 以独立内置能力（`builtin:web-access`、`builtin:web-research`）提供受控 Web 搜索和深度研究。官方 Tavily MCP 也可通过本通用 MCP 能力作为外部备用通道，但不与内置合同合并，也不由 HydroAgent 自动编排。

## 1. 设计结论与当前基线

MCP 是 HydroAgent 的一种外部工具来源，不是另一套 Agent Runtime。

```text
MCP Server
  -> tools/list、prompts/list、resources/list
  -> HydroAgent 校验、作用域解析、信任和 allow-list
  -> langchain-mcp-adapters 转换 MCP Tools
  -> create_deep_agent(tools=[...])
  -> DeepAgents Agent loop 调用工具
```

HydroAgent 不实现 MCP 协议、JSON-RPC、stdio/SSE/Streamable HTTP 传输或工具调用循环。实现应优先使用官方 `mcp` Python SDK 与 `langchain-mcp-adapters`。

`deepagents-code` 是 Deep Agents 的独立终端产品，不作为 HydroAgent 的运行时依赖。我们参考它在 `mcp_tools.py`、`mcp_config.py` 和 MCP provider 中验证过的配置发现、会话管理、传输规范化、工具枚举和信任策略；只实现适配 HydroAgent 产品合同所需的薄 Adapter。

## 2. 目标与非目标

### 2.1 M3 目标

- 在 Settings 中管理全局和项目级 MCP Server。
- 支持标准 `mcpServers` 配置的添加、编辑、删除、启用/禁用、导入和外部复制识别。
- 规范化枚举 `stdio`、`sse`、`streamable_http`，兼容常见别名。
- 在不启动连接的情况下发现和展示服务器元数据。
- 在 Run 边界按用户选择加载 MCP Server，枚举工具并转换为 DeepAgents Tools。
- 记录实际加载的服务器、传输、工具名/数量和工具调用事件。
- 复用现有 Run、Permission、Approval、SSE 和 RunTimeline 合同。
- 失败、取消、拒绝和 Run 终态时正确关闭 MCP session。

### 2.2 M3 不做

- 不实现 Web Research 产品流程、搜索排序、引用报告或浏览器自动化；这些放在 M4。
- 不引入 `deepagents-code` 整包，不复制其 TUI、命令系统、OAuth UI 或产品配置状态。
- 不做 MCP 市场、远程 Server 安装器、自动依赖安装或代码沙箱。
- 不做通用 OAuth 平台。远程鉴权先支持环境变量引用和受控 headers；OAuth 作为独立后续切片。
- 不把 MCP Prompts/Resources 自动注入每个 Run，也不在 M3 提供 `prompts/get` 或 Resource 读取桥；首版只完成目录枚举和 Settings 展示。
- 不增加全局网络总开关；服务器信任和本次 Run 的能力快照是当前约束。

## 3. 与 DeepAgents 的分工

| 层 | HydroAgent | DeepAgents / 官方适配器 |
| --- | --- | --- |
| 配置 | 全局/项目文件、CRUD、作用域、来源和指纹 | 不负责产品配置目录 |
| 发现 | 扫描配置文件、校验 schema、展示候选 | `deepagents-code` 的发现逻辑只作为参考 |
| 连接 | 决定何时连接、何时关闭、信任和生命周期 | `mcp` SDK + adapter 创建 ClientSession 和 transport |
| 工具 | 服务器/工具 allow-list、命名空间、权限映射、事件包装 | `langchain-mcp-adapters` 把 MCP Tool 转成 LangChain Tool |
| Agent | 在 Run 边界决定实际暴露哪些工具 | `create_deep_agent(tools=[...])` 运行模型和工具循环 |
| Prompt | 仅持久化与展示目录元数据；读取/注入后置 | MCP `prompts/list`；后续才使用 `prompts/get` |
| Resource | 仅持久化与展示目录元数据；读取能力后置 | MCP `resources/list`；后续才使用读取 API |
| 审计 | `mcp_loaded`、通用 Tool 事件、Approval 和脱敏目录；完整审计快照后置 | 只返回协议结果，不拥有 HydroAgent 产品数据库 |

## 4. 物理目录与配置来源

MCP 配置独立于 Skill 存储，但沿用全局/项目作用域：

```text
%USERPROFILE%\\.hydroagent\\mcp\\
├─ servers.json                 # HydroAgent 管理的全局配置
├─ discovery.json               # 持久化的 Tools/Prompts/Resources 目录
└─ imports\\                     # 外部复制/导入的只读来源

<project>\\.hydroagent\\mcp\\
├─ servers.json                 # HydroAgent 管理的项目配置
├─ discovery.json               # 该项目作用域的发现目录
└─ imports\\                     # 项目外部复制/导入的只读来源
```

### 4.1 配置格式

管理文件采用 MCP 生态通用的 wrapper：

```json
{
  "mcpServers": {
    "filesystem": {
      "type": "stdio",
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "C:/workspace/demo"],
      "env": {
        "API_KEY": "${HYDROAGENT_FILESYSTEM_API_KEY}"
      },
      "enabled": true,
      "toolAllowlist": ["list_directory", "read_file"]
    },
    "filesystem-global": {
      "type": "stdio",
      "command": "mcp-server-filesystem",
      "args": ["C:/workspace/demo"],
      "env": {
        "API_KEY": "${HYDROAGENT_FILESYSTEM_API_KEY}"
      },
      "launchMode": "npm_global",
      "npmPackage": "@modelcontextprotocol/server-filesystem",
      "npmGlobalBin": "C:/Users/example/AppData/Roaming/npm",
      "enabled": true
    },
    "remote-docs": {
      "type": "streamable_http",
      "url": "https://mcp.example.test/mcp",
      "headers": {
        "Authorization": "Bearer example-token"
      },
      "enabled": false
    }
  }
}
```

约束：

- `type`、`command`、`args`、`url`、`env`、`headers` 遵循 MCP/Deep Agents Code 的输入习惯。
- `stdio` 启动方式支持三种产品入口：`npx`（按需下载/缓存）、`npm_global`（保存时执行一次 `npm install --global`）和 `custom`（用户提供命令）。npm 全局方式会从已安装包的 `package.json` 解析 executable；包暴露多个 executable 时由用户指定。
- npm 全局方式只负责安装和解析 command，仍支持用户填写 `args` 与 `env`；运行时将记录的 npm 全局 bin 目录优先加入宿主 `PATH`。
- `enabled`、`toolAllowlist`、`toolDenylist` 以及 `launchMode`、`npmPackage`、`npmGlobalBin` 是 HydroAgent 管理元数据，传给 MCP Client 前必须移除；前三个字段用于产品状态和工具筛选，后三个字段只用于复现 npm global 启动方式。
- 密钥不写入 SQLite、Run snapshot 或 SSE；当前本机受管 MCP 配置允许直接保存 Header 值，Settings 默认遮罩。`${ENV_VAR}` 引用继续受支持，后续可迁移到 `secret_ref`。
- URL 禁止 userinfo；包含长期 token 的 Header 属于本机敏感配置，不应提交、导出或共享。
- 写入采用临时文件 + 原子替换，并保留配置 schema version。

### 4.2 来源与合并

来源按低到高优先级解析：全局受管配置、全局 imports、项目受管配置、项目 imports。项目配置不覆盖全局同名项，而是形成两个作用域限定的 `McpServerRef`：

```text
global/filesystem
project/filesystem
```

工具也使用作用域命名空间，例如：

```text
mcp__global__filesystem__read_file
mcp__project__filesystem__read_file
```

扫描只解析 JSON 和元数据，不执行 `command`，不发起 HTTP 请求，不解析 env 的最终秘密值。外部复制的文件标记为 `external`，用户可在 Settings 中“纳入管理”生成受管副本。

## 5. 传输模型

对外只暴露以下规范化值：

| 规范化值 | 输入别名 | MCP Client 连接 |
| --- | --- | --- |
| `stdio` | 缺失 `type` 且存在 `command` | `StdioConnection` |
| `sse` | `sse` | `SSEConnection` |
| `streamable_http` | `http`、`streamable-http`、`streamhttp` | `StreamableHttpConnection(transport="streamable_http")` |

`streamhttp` 是用户输入兼容项，不是持久化枚举。远程连接必须显式给出 `url`，不能根据 URL 后缀猜测传输；stdio 必须显式或通过标准 `command` 结构推断。

### 5.1 连接测试与工具刷新

- “测试连接”只建立临时 session，执行 initialize 和 `tools/list`，展示工具数和错误；结束后关闭 session。
- “刷新工具”重新建立临时 session，更新当前服务器的工具、Prompt、Resource 元数据和 fingerprint；不等于重新安装 Server，也不修改 Run 中已有工具。
- M3 首版中，Run 内的 session 在加载时创建一次，后续工具调用复用；Run 终态、取消、失败或恢复边界关闭。这是有意选择的资源与隔离边界，不是 MCP 协议要求：HydroAgent 仍以同一个 LangGraph `thread_id` 跨 Run 延续对话状态。Conversation 级热 session 复用作为研发指南中的 R1 条件性演进项，须在 M3/M4 真实使用验证后再引入。

### 5.2 本机与局域网 MCP 的代理策略（2026-10-25）

本节记录当前 HTTP 连接行为，适用于 `sse` 和 `streamable_http` 的连接测试、工具刷新与 Run 会话。用于解决开启系统或环境代理后，本机、局域网 MCP 请求被代理转发，出现 502、连接超时等问题；这些症状也可能由服务器或网络故障引起，不能仅凭错误消息判断原因。

| 端点地址 | 连接策略 |
| --- | --- |
| 原有本机地址（包括 `localhost`、`0.0.0.0`）和回环 IP | 直接连接 |
| IPv4 私网 `10.0.0.0/8`、`172.16.0.0/12`、`192.168.0.0/16`，链路本地 `169.254.0.0/16` | 直接连接 |
| IPv6 唯一本地 `fc00::/7`、链路本地 `fe80::/10`，映射到上述 IPv4 范围的 IPv6 地址 | 直接连接 |
| 单标签主机名（如 `ontology-server`）、`*.local`、`*.localhost` | 直接连接；忽略大小写和域名末尾的点 |
| 公网 IP、其他域名 | 使用依赖默认客户端，继续遵循环境/系统代理及 `NO_PROXY` 配置 |

IP 使用标准库按地址及网段识别。`10.example.com`、`192.168.example.com` 等域名不会因名称前缀被误判为私网。代码不主动解析 DNS 来决定是否直连，因此解析到私网 IP 的普通域名（如 `mcp.company.internal`）仍按域名规则处理。

如需让普通内网域名直连，可在启动 HydroAgent 后端的进程环境中设置 `NO_PROXY=mcp.company.internal`；已有值时追加主机名，并重启后端、重新建立 MCP 连接。此配置应设置在后端进程环境中，不能依赖单个远程 MCP 的 `env` 字段改变代理行为。当前没有单服务器“自动／直连／代理”选项，上表自动直连范围也不能通过设置代理环境变量强制改走代理。

直连客户端禁用代理发现，但保留 `SSL_CERT_FILE`、`SSL_CERT_DIR` 指定的 CA 配置；HTTPS 仍执行证书验证。证书路径必须对后端进程可读。该策略只作用于 HydroAgent 自身的 MCP HTTP 客户端：stdio 子进程及其自行发出的网络请求、模型提供商和内置 Web 工具沿用各自的网络配置。

合入时保留了 `release_run()` 的条件变量通知和重连唤醒回归测试，避免 Run 已释放后重连仍等满超时时间。自动化覆盖地址边界及误判、代理不可用时的本地 TCP 请求、请求 Header、环境 CA 设置，以及真实 stdio/Streamable HTTP 的调用、取消和退出。局域网请求测试通过测试端点映射至本机服务器验证客户端行为，不能替代部署环境中的实际网络、企业证书和真实 SW 模型验证。

## 6. MCP 能力模型

### 6.1 Server、Tool、Prompt、Resource

```text
McpServer
  ├─ Tools       -> 可转换为 DeepAgents tools=[...]
  ├─ Prompts     -> 可枚举、持久化并在 Settings 展示；读取/注入后置
  └─ Resources   -> 可枚举、持久化并在 Settings 展示；受控读取桥后置
```

工具由模型自主匹配，但只限于当前 Run 已装配的工具。模型不能自行发现未启用 Server，也不能请求 HydroAgent 直接暴露整个 MCP 目录。

MCP Prompt 不自动成为 system prompt：M3 只保存 `prompts/list` 的目录元数据，未实现用户选择、`prompts/get` 或 Run 注入。将来增加该桥接时，必须把结果转换为明确的用户任务上下文并写入 Run 审计，避免恶意 Server 借 Prompt 隐藏修改系统指令。

### 6.2 Resolver 输入与输出

用户请求只表达高层意图，不传原始 tool ID：

```json
{
  "content": "读取我的文档并生成摘要",
  "capability_refs": ["mcp:global:remote-docs"]
}
```

`capability_refs` 是 M3 的高层引用；前端普通聊天固定发送空数组，后端将空数组或缺失字段都视为不加载 MCP。Run 入队时只持久化这些 refs；Run 真正开始时才再次校验作用域、启用状态、信任和项目归属，建立 session 并枚举工具。

当前 Run 的事实通过 `runtime:mcp_loaded` 事件写入：实际加载的 Server、传输、工具名和工具数量；后续 `tool.*` 事件以 `source=mcp` 标识 MCP 调用。这样能解释实际执行，不会把旧配置误写成可回放快照。

下列完整 Resolver 输出是 MCP-P1-02 的后续审计目标，尚未写入当前 Run snapshot：

```json
{
  "servers": [
    {
      "id": "global/remote-docs",
      "transport": "streamable_http",
      "config_fingerprint": "sha256:...",
      "tool_allowlist": ["read_document"]
    }
  ],
  "tools": ["mcp__global__remote-docs__read_document"],
  "prompts": [],
  "permissions": ["mcp.connect", "mcp.tool_call"],
  "resolver_version": "mcp-resolver.v1"
}
```

## 7. 运行时装配

```text
RuntimeService.start
  -> 读取 Project PermissionPolicy
  -> Resolver 解析 capability_refs
  -> McpAdapter 校验配置和信任
  -> 官方 adapter 建立 session
  -> tools/list 分页枚举
  -> 工具 schema 加作用域命名并过滤
  -> create_deep_agent(tools=[原生工具 + MCP LangChain Tools])
  -> DeepAgents 模型自主匹配工具
  -> MCP Tool wrapper 调用 ClientSession.call_tool
  -> HydroAgent 持久化 runtime:mcp_loaded 与 source=mcp 的 tool.* 事件
```

MCP 工具的异常必须映射为普通 Tool failure；不能让 Server 自己改变 Run 权限、插入隐藏工具或跳过 Approval。连接失败时 Run 明确失败或进入可恢复的 `waiting_configuration`，不能静默退回到更宽的工具集合。

## 8. 信任与权限

M3 将“服务器信任”和“工具调用权限”分开：

| 决策 | 发生时机 | 作用 |
| --- | --- | --- |
| 配置确认 | 添加/导入服务器 | 用户确认 command/URL、作用域和来源 |
| Server trust | 首次启用或项目配置被发现 | 允许建立 stdio/远程连接 |
| Tool allow-list | Resolver 装配前 | 限制本次 Run 可见的 MCP 工具 |
| Tool Approval | 实际调用前 | 处理写入、发送、删除、发布等副作用 |

stdio Server 等同于允许启动一个本地外部进程，必须显式信任；项目目录中的配置不能自我批准。远程 Server 的访问属于网络副作用，M3 通过显式 Server trust 和本次动态解析的能力引用约束，不新增全局网络总开关。

MCP Server 返回的工具没有可靠的统一副作用标记时，默认按未知高风险处理：未列入 allow-list 的工具不装配；已装配但未分类的副作用调用进入 Approval 或 deny。

## 9. 持久化与事件

### 9.1 配置持久化

M3 使用文件作为配置和发现目录的唯一事实来源，不在 Foundation SQLite 新增 MCP Record 表：

- `servers.json` 保存受管 Server 配置和 HydroAgent 管理字段。
- `imports/` 保存或识别外部复制/导入的来源。
- `discovery.json` 保存最近一次 Refresh 成功取得的 Tools、Prompts、Resources 目录；Server 配置变更或删除时清理相应条目。

配置写入使用临时文件和原子替换。公开 catalog 只暴露脱敏 descriptor；Settings 按需读取配置值或完整 JSON，并默认遮罩敏感值。

### 9.2 Run 快照

当前 Run 在入队时只保存所选 `capability_refs`，并在启动后以 `mcp_loaded` 事件记录实际 Server、transport、工具名和数量。它不承诺旧 Server 配置、工具 schema 或连接结果可重放。

MCP-P1-02 后续再增加脱敏的 Server ID/scope/transport/config fingerprint、工具名/schema hash、resolver version 和权限摘要；无论何时都禁止保存 API key、完整 headers、MCP Prompt 正文和大工具结果。

### 9.3 事件

当前事件合同：

```text
runtime:mcp_loaded                 # 实际 Server、transport、工具名/数量
tool.started/completed/failed      # payload.source = mcp
approval.requested/resolved        # 非 Full access MCP Tool 的既有审批链路
completed/failed/cancelled         # Run 终态触发 MCP session 关闭
```

这一选择复用既有 RunTimeline 和 SSE 合同，不额外制造平行的 `mcp.*` 事件族。若未来需要合规级连接审计，再在 MCP-P1-02 的快照演进中补充连接耗时、配置指纹和 schema hash。

## 10. API 与 UI 合同

### 10.1 API 草案

```text
GET    /mcp/servers?project_id=&scope=global|project
POST   /mcp/servers
PUT    /mcp/servers/{scope}/{server_id}
DELETE /mcp/servers/{scope}/{server_id}
POST   /mcp/servers/import
POST   /mcp/servers/import-document
POST   /mcp/servers/{scope}/{server_id}/test
POST   /mcp/servers/{scope}/{server_id}/refresh
GET    /mcp/servers/{scope}/{server_id}/discovery
GET/PUT /mcp/servers/{scope}/{server_id}/config
```

API 返回 descriptor、持久化的发现目录和诊断状态；不返回 resolved secret。Settings 的 config endpoint 默认遮罩 env/header 中的敏感值，用户显式显隐后才返回原值。

### 10.2 Settings MCP 页签

沿用 Skill 页签的布局：

- 左区：Global / Project 作用域、MCP Server 列表、顶部 `+ MCP Server`。
- 右区：名称、传输分段控件、command/args 或 URL/headers、启用/信任、工具 allow-list、连接状态。
- 操作：Save、Test connection、Refresh capability catalog、查看/编辑已安装 JSON、Delete。
- 工具、Prompt、Resource 使用三个子视图，读取 `discovery.json` 的持久化枚举结果；默认不直接展示秘密。
- 不提供 Open config directory：直接编辑受管 JSON 已覆盖配置管理场景，避免为低价值的外部目录跳转扩展 M3。

### 10.3 Composer

Composer 只显示已配置且可用的 MCP Server/能力引用，不显示每个底层工具作为用户必须理解的选项。选择服务器后提交 `capability_refs`；后端 Resolver 决定实际工具集合。

## 11. 实现状态

### M3-A：合同与配置（已完成）

- `McpServerDescriptor`、`McpToolDescriptor`、`McpPromptDescriptor`、`McpResourceDescriptor`。
- 规范化 transport、配置校验、env/secret 引用、fingerprint。
- 全局/项目 `servers.json`、imports 扫描和 CRUD API。

### M3-B：官方 Client/Adapter 接入（已完成）

- 在 backend optional dependency 中加入兼容版本的 `mcp` 与 `langchain-mcp-adapters`。
- 实现临时测试连接、tools/prompts/resources 枚举和错误分类。
- 实现 Run 生命周期内的 session manager；不重复启动、不泄漏进程。

### M3-C：DeepAgents 装配与事件（已完成，采用兼容事件合同）

- Resolver 根据 `capability_refs` 选择信任 Server。
- 将 MCP Tools 转为 LangChain Tools 后传入 `create_deep_agent(tools=[...])`。
- Run 入队时保存 capability refs；启动时写入 `mcp_loaded`，MCP 工具复用标注 `source=mcp` 的现有 `tool.*` 事件。
- 普通聊天保持零 MCP tools。

### M3-D：Settings/Composer 闭环与真实 smoke（已完成）

- Settings MCP 页签完成 CRUD、测试连接、刷新枚举、状态展示。
- Composer 完成高层 Server 选择。
- 已通过真实 stdio 与 Streamable HTTP loopback 自动化验证连接、枚举、调用、失败/取消与关闭；用户已手测配置、安装、选择和真实 stdio MCP 工具调用。

## 12. 退出条件与后续

M3 基础版已完成：HydroAgent 能像管理 Skill 一样管理 MCP Server，但不会把 MCP Server 当作 Skill，也不会把所有已启用服务器自动注入普通聊天。

M3 后续审计增强为 MCP-P1-02：记录可脱敏的配置指纹、工具 schema hash、resolver version 和权限摘要；它不改变当前动态引用与启动时解析最新可信配置的语义。Prompt/Resource 执行桥、MCP OAuth、市场、远程安装和沙箱同样不属于 M3 基础版。

M4 已以受控的内置 Web Access/Research（`builtin:web-access`、`builtin:web-research`）提供搜索、单页阅读、来源引用和单次深度研究闭环；它们不经过 MCP resolver 或 Server 信任链路。官方 Tavily MCP 可作为独立外部备用通道，沿用本章的 MCP 配置、信任和 Run 生命周期。HydroAgent 不在 M3/M4 之间增加自动 fallback 或跨 Provider Research 编排。MCP OAuth、市场、远程安装和沙箱仍需单独增加里程碑，不扩大 M3 的闭环范围。
