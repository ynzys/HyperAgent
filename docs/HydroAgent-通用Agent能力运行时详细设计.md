# HydroAgent 通用 Agent 能力运行时详细设计（历史方案）

> 历史状态：本文保留了 2026-08-04 之前的长期规划，特别是自定义 `ToolRegistry`、`workspace.*` 工具和客户端 `tool_ids` 的方案。它们已经不再是当前实现方向，不能作为新功能的实现依据。
>
> 当前实现合同见 [HydroAgent-能力扩展研发指南](HydroAgent-能力扩展研发指南.md)：HydroAgent 直接复用 Deep Agents 的原生文件、搜索、编辑、执行和 `task` 工具；权限采用 `allow` / `interrupt` / `deny`，审批只由真实工具调用的 LangGraph interrupt 触发；消息接口只提交 `content`。

> 版本：v1.0-draft
>
> 日期：2026-08-03
>
> 状态：实施前设计基线。本文定义下一阶段能力运行时、SDK/App 数据边界和增量迁移方案；不代表所有目标模块已经落盘。
>
> 当前可执行顺序、范围和验收标准以 [能力扩展研发指南](HydroAgent-能力扩展研发指南.md) 为准。
>
> 适用范围：现有 `backend/` + `frontend/` + `frontend/src-tauri/` 单体工程，以及将来从其中提取的 Foundation SDK。

## 1. 摘要

HydroAgent 的产品目标不是复制一个只会编程的 Coding Agent，而是做成类似 Codex App 的**本机优先通用 Agent 工作台**。聊天是入口，编程只是按需启用的一种能力。通用能力还包括网页研究、文档处理、文件处理、外部 MCP 服务和受控子 Agent。

本设计采用增量路线：保留当前 FastAPI + Pydantic + SQLite + `RuntimeService` + `RuntimeAdapter` + React/Vite/Tauri 技术栈，在其上建立能力解析、Skill/MCP 装配、权限审批、标准事件和 Artifact 合同。不会先把工程物理拆成多个仓库，也不会为了抽象而推翻当前可用的会话、消息、Run 和恢复基础。

核心决策如下：

1. Foundation SDK 自己拥有数据库、迁移、写锁、运行事实和恢复合同；App 不直接读写 SDK 数据库。
2. HyperDesktop/App 拥有产品策略、能力目录、Skill 来源、MCP 配置、模型 Profile、个人设置和 UI 偏好；这些不是 SDK 的通用业务事实。
3. 每个 Run 在启动前解析并冻结初始 `ResolvedCapabilitySet`、权限策略和模型引用；运行中只能在受控的能力升级边界创建新的不可变 revision，不能做不可审计的热插拔。
4. DeepAgents/LangGraph 只作为可替换 RuntimeAdapter；它负责 graph、checkpoint、stream、interrupt 和工具执行映射，不负责 HydroAgent 的产品合同。
5. `BaseChat` 是同一个 HydroAgent 的最小**运行 profile**，不是第二个产品或低配 Agent；当本次任务不需要任务型能力时，它显式不挂载文件、Shell、MCP、研究或子 Agent 工具。
6. 先用一个真实的 MCP Server 管理与按需装配切片验证外部 Tool 来源；M4 Web Access 与 Web Research 已由独立内置工具 bundle（`builtin:web-access`、`builtin:web-research`）交付，同时保留官方 Tavily MCP 作为外部备用通道；编码不反过来塑造 SDK 默认模型。

## 2. 目标与非目标

### 2.1 目标

- 在本机优先、单用户、单 App 形态下提供可恢复的通用 Agent 运行时。
- 让 Skill、MCP、工具和子 Agent 可以按任务按需装配。
- 让写文件、执行命令、网络访问和发布等副作用具备可验证的权限与审批语义。
- 将底层运行转换为稳定的 `RunEvent`、`Approval`、`Artifact` 合同，支持实时 UI、历史查看和故障恢复。
- 使未来第二个 App 可以只依赖 Foundation 公共接口，而不复制会话、持久化和运行管理。
- 让模型 API URL、协议和模型供应商保持可替换，API key 和 MCP 凭证始终留在本机 SecretProvider。

### 2.2 非目标

以下内容不属于本阶段：

- 多租户、账号体系、远程共享主机或多人实时协作。
- 通用插件市场、第三方 Skill 安装信任链或完整 MCP OAuth 平台。
- 分布式任务队列、跨进程共享 Runtime Pool、云沙箱和企业运维。
- 一次性重命名所有现有表和 API；`projects`、`conversations` 等当前名称作为过渡实现保留。
- 现在迁移 `Project.canonical_path`；它仍是 HyperDesktop v0 的本机语义，完整 `WorkspaceRef/WorkspaceBackend` 迁移放到 S6。
- 现在做 Python sidecar、安装包、签名、自动更新或跨平台发布。

## 3. 当前实现基线

### 3.1 已有能力

当前工程已经具备以下可复用基础：

| 当前实现 | 位置 | 在新设计中的去向 |
| --- | --- | --- |
| Pydantic 领域模型 | `backend/app/models.py` | 逐步拆为 SDK contracts 与 App DTO |
| SQLite/WAL/事务/迁移 | `backend/app/store.py` | 作为 Foundation Store 的第一实现 |
| 会话、消息、Run、事件、审批、Artifact 表 | `backend/app/store.py` | SDK 规范事实表；增加能力和权限字段 |
| `RuntimeService` | `backend/app/service.py` | Foundation RunService 的过渡宿主 |
| DeepAgents adapter | `backend/app/runtime.py` | 可插拔 `RuntimeAdapter` 的首个实现 |
| SSE 事件流 | `backend/app/main.py`、`frontend/src/api.ts` | Foundation event transport 的 HTTP 映射 |
| React 应用协调层 | `frontend/src/App.tsx`、`app-state.ts`、hooks | HyperDesktop 产品层 |
| Tauri 开发壳 | `frontend/src-tauri/` | UI 部署壳，不进入 SDK |
| 本机 `.env` | `backend/app/env_store.py` | 过渡期 App SecretProvider；后续可替换系统凭证库 |

### 3.2 当前差距

> 本节是 2026-08-03 设计起点的差距记录，不是当前实现清单。M1 权限/审批、M2 Skill、M3 MCP、M4 Web Access 和当前 UI 基线的现状，以本文件末尾状态说明及 [能力扩展研发指南](HydroAgent-能力扩展研发指南.md) 为准。

- `Run.capability_snapshot` 目前只承载模型能力快照，没有通用 Capability 合同。
- `events` 已持久化，但事件名称仍是 adapter 直接产生的内部风格，例如 `assistant_delta`、`completed`。
- `approvals` 有存储方法，但没有完整的 runtime interrupt、决策、resume/reject/cancel API 与 UI。
- `artifacts` 有基础元数据表，但还没有统一的受控文件存储和打开/导出合同。
- 前端 `Detail.approvals` 与 `Detail.artifacts` 仍是 `unknown[]`，工具事件也没有独立的状态视图。
- 当前 `create_deep_agent()` 通过显式 BaseChat policy 排除工具，尚未有 CapabilityResolver、SkillRegistry 或 MCP Gateway。
- 当前模型 Profile、模型目录和应用设置仍与业务记录共处 `foundation.sqlite3`；这属于已知过渡状态。

## 4. 目标架构与依赖方向

### 4.1 运行时拓扑

```mermaid
flowchart TB
    UI["HyperDesktop React / Tauri UI"]
    APP["HyperDesktop App Server\n产品路由、模型设置、能力策略"]
    SDK["Foundation SDK\ncontracts、事务、Run、审批、Artifact"]
    STORE["Foundation Store\nSDK-owned SQLite + artifacts"]
    RESOLVER["CapabilityResolver\nApp policy + user intent"]
    PROVIDERS["Capability Providers\nSkills / MCP / tools / subagents"]
    ADAPTER["RuntimeAdapter\nDeepAgents implementation"]
    GRAPH["DeepAgents / LangGraph"]
    SECRETS["SecretProvider\n.env / OS credential store"]
    APPDB["App-owned SQLite\nprofiles、registry、UI data"]

    UI --> APP
    APP --> SDK
    APP --> RESOLVER
    RESOLVER --> PROVIDERS
    APP --> APPDB
    APP --> SECRETS
    SDK --> STORE
    SDK --> ADAPTER
    ADAPTER --> PROVIDERS
    ADAPTER --> GRAPH
```

依赖方向必须保持：

```text
HyperDesktop App -> Foundation public API -> RuntimeAdapter -> DeepAgents/LangGraph
```

其中 `CapabilityResolver` 属于 App 的产品策略实现；`CapabilityDescriptor`、`ResolvedCapabilitySet`、`CapabilitySnapshot` 和权限通用合同属于 SDK。SDK 不导入 HyperDesktop，不读取 App 数据库，也不加载产品命名的 Skill。

### 4.2 嵌入式 SDK 形态

第一阶段不把 Foundation 做成独立常驻服务。FastAPI 进程内嵌 SDK：

```python
foundation = Foundation.open(
    storage_dir=hyperdesktop_data_root / "hydroagent",
    runtime_adapter=deepagents_adapter,
    secret_provider=local_env,
)
```

HTTP/SSE 只是 HyperDesktop 对 Foundation service 的 transport adapter。浏览器和 Tauri WebView 永远不直接打开任何 SQLite。

### 4.3 当前代码到目标层的映射

| 目标层 | 当前实现 | 迁移方式 |
| --- | --- | --- |
| Foundation contracts | `backend/app/models.py` 中混合的模型 | 先按模块拆文件，不改变 JSON 形状；稳定后导出公开 DTO |
| Foundation Store | `backend/app/store.py` | 先包一层 `FoundationStore` facade，逐步将内部 SQL 移入 SDK 包 |
| Foundation RunService | `backend/app/service.py` | 保留现有锁和队列语义，增加 `RunContext` 与 adapter port |
| DeepAgents adapter | `backend/app/runtime.py` | 让 `DeepAgentsAdapter` 实现新的 `RuntimeAdapter` protocol |
| HyperDesktop resolver | 当前不存在 | 新增于 App 层，不放进 Store 或 DeepAgents adapter |
| Skill/MCP providers | 当前不存在 | 新增 provider port；先做 MCP Server 管理、信任和按需装配。Web Access 由独立内置工具 bundle 提供，不经 MCP provider。 |
| App API | `backend/app/main.py` | 保留现有路由兼容，新增 typed capability/approval/run routes |
| App UI | `frontend/src/` | 沿用 `app-state`、`useWorkspaceNavigation`、`useRunLifecycle` 分工 |

## 5. SDK/App 数据库所有权设计

### 5.1 物理目录边界

目标目录如下：

```text
<HyperDesktop data root>/
├─ app/                                  # HyperDesktop owned
│  ├─ app.sqlite3                        # 产品策略和个人领域数据
│  ├─ skills/                            # 本地 Skill source/manifest
│  └─ settings/                          # 非秘密 UI/app 设置
│
└─ hydroagent/                            # Foundation owned
   ├─ foundation.sqlite3                 # 规范业务事实
   ├─ runtime/
   │  └─ langgraph.sqlite3               # adapter/checkpoint private state
   ├─ artifacts/                          # SDK 管理的产物文件
   ├─ backups/
   ├─ tmp/
   └─ locks/
      └─ writer.lock
```

当前 `%USERPROFILE%\.hydroagent\foundation.sqlite3` 已经承担了两类责任；迁移期间允许继续使用它，但新增代码必须通过 ownership facade 访问，不能继续扩大混合边界。

### 5.2 SDK 数据库原则

1. `Foundation.open(storage_dir)` 是 SDK 数据库的唯一创建、迁移和锁入口。
2. 同一个 `storage_dir` 同时只能有一个读写宿主进程；由 `locks/writer.lock` 提供 OS 级写锁。
3. SQLite 启用 WAL、foreign keys 和 busy timeout；这些是可靠性配置，不是多 Agent 并发模型。
4. SDK 迁移只修改 SDK-owned schema；App 迁移只修改 App-owned schema。
5. SDK 不允许静默接管目标目录中的未知数据库或文件。
6. SDK 备份必须取得写锁，使用 SQLite backup API，同时复制 artifacts 并写 manifest。
7. 任何跨 SQLite/文件系统的删除都先进入可恢复清理状态；不得把已提交的业务记录与未清理的产物状态伪装成成功。

### 5.3 SDK-owned 数据

这些数据属于跨 App 的运行正确性和恢复不变量，必须由 SDK 负责迁移与事务：

| 表/实体 | 所有权 | 说明 |
| --- | --- | --- |
| `projects` / 目标 `Project` | SDK（当前含本机扩展） | 目标模型不包含本地路径；`canonical_path` 暂时作为 App v0 兼容字段冻结 |
| `conversations` / 目标 `Thread` | SDK | 当前表名保留，S6 再考虑公开命名收口 |
| `messages` | SDK | 用户可见的规范消息，不从 checkpoint 反推 |
| `runs` | SDK | Run 状态、输入关联、快照、错误和时间 |
| `events` / 目标 `run_events` | SDK | 有序、可回放、脱敏的标准事件 |
| `approvals` | SDK | 等待、决策、过期和恢复状态 |
| `artifacts` | SDK | 产物元数据与受控 locator；文件由 SDK artifacts root 管理 |
| `runtime_bindings` / 目标 `runtime_sessions` | SDK 私有 | Thread 到 checkpoint 的内部绑定，不出现在 App DTO |
| `run_capability_snapshots` | SDK | 每个 Run 的初始能力与后续受控 revision 的脱敏不可变快照 |

### 5.4 App-owned 数据

这些数据表达产品策略或本机产品体验，不应成为 SDK 的通用表合同：

| 表/实体 | 所有权 | 说明 |
| --- | --- | --- |
| `model_profiles` | HyperDesktop | API URL、模型名、协议、凭证引用和个人模型选择 |
| `model_catalog` | HyperDesktop | Profile 下模型能力目录；Run 只保存快照 |
| `context_settings` | HyperDesktop | 产品默认压缩策略；入 Run 时转为快照 |
| `application_settings` | HyperDesktop | Web 首页、主题和产品偏好 |
| `capability_registry` | HyperDesktop | Skill/MCP/tool/subagent 描述、启用状态和产品策略 |
| `mcp_connections` | HyperDesktop | MCP endpoint、连接方式、secret reference 和 allow-list |
| `skill_sources` | HyperDesktop | Skill 目录、版本、来源和信任状态 |
| UI layout / filters | HyperDesktop | 前端工作台偏好，不进入 SDK |

当前这些 App-owned 表仍在 `foundation.sqlite3`，但从本设计生效起不得被新的 Foundation API 当作公共表读取。迁移到 `app/app.sqlite3` 是后续 additive migration，不是本阶段的前置条件。

### 5.5 凭证和快照边界

- API key、MCP token、OAuth refresh token、代理凭证不进入 SDK SQLite。
- `SecretProvider` 只向 adapter/provider 提供短生命周期的解析值。
- `ModelSnapshot` 只保存 provider、base URL、model、protocol、transport 和 secret reference，不保存明文 key。
- `CapabilitySnapshot` 只保存 capability ID、版本、工具名、Skill/MCP 标识、权限摘要和配置 fingerprint。
- 事件 payload 必须经过 provider 级脱敏；不得把 Authorization header、完整 token 或大段敏感工具输出写入数据库。

## 6. SDK 规范数据模型

### 6.1 逻辑实体

```mermaid
erDiagram
    PROJECT ||--o{ CONVERSATION : contains
    CONVERSATION ||--o{ MESSAGE : has
    CONVERSATION ||--o{ RUN : executes
    RUN ||--o{ RUN_EVENT : records
    RUN ||--o{ APPROVAL : waits_for
    RUN ||--o{ ARTIFACT : produces
    RUN ||--o{ CAPABILITY_SNAPSHOT : freezes_revisions
    CONVERSATION ||--o{ RUNTIME_SESSION : binds
    RUN ||--o{ RUN : parent_child

    PROJECT { string id PK }
    CONVERSATION { string id PK string project_id FK }
    MESSAGE { string id PK string conversation_id FK string run_id FK }
    RUN { string id PK string conversation_id FK string parent_run_id FK string status }
    RUN_EVENT { string id PK string run_id FK int sequence string kind }
    APPROVAL { string id PK string run_id FK string status }
    ARTIFACT { string id PK string run_id FK string locator }
    CAPABILITY_SNAPSHOT { string run_id FK int revision string snapshot_hash }
    RUNTIME_SESSION { string id PK string conversation_id FK string checkpoint_key }
```

### 6.2 ID 与时间

- 新增 SDK 实体使用 UUIDv7；当前 UUIDv4 数据继续兼容，不做全量重写。
- 所有时间使用 UTC ISO 8601 或 SQLite 可排序的 UTC 字符串；API 输出带 timezone。
- 消息显示顺序使用 `(conversation_id, sequence)` 或当前 `created_at/list_order` 过渡字段，不能依赖 Python 返回顺序。
- 事件顺序由 `(run_id, sequence)` 唯一约束保证；sequence 从 1 开始且单调递增。

## 7. 能力合同

### 7.1 CapabilityRef

```python
class CapabilityRef(BaseModel):
    id: str                         # e.g. "web_research"
    version: str | None = None      # exact or compatible version
    source: str | None = None       # builtin / skill / mcp / app
    requested_by: str = "resolver"  # user / resolver / subagent
```

`CapabilityRef` 是引用，不包含工具实现、Skill 正文或凭证。

### 7.2 CapabilityDescriptor

```python
class CapabilityDescriptor(BaseModel):
    id: str
    version: str
    display_name: str
    summary: str
    activation_kind: Literal["builtin", "skill", "composite"]
    required_permissions: list[str]
    tool_ids: list[str]
    skill_ids: list[str]
    mcp_provider_ids: list[str]
    agent_profile_ids: list[str]
    trusted: bool = False
```

Descriptor 只用于候选发现和解析，不代表本次 Run 已经启用。

#### 四类能力组件：Tool、Skill、MCP、Agent

产品能力目录面向用户展示的是 `Capability`，例如“网页研究”或“编码工作区”。一个 Capability 可以组合四类组件；四者不是互相替代的四个 Agent 版本：

| 组件 | 定义 | 是否直接执行副作用 | 典型所有权 |
| --- | --- | --- | --- |
| **Tool** | 最小原子动作，如读文件、写文件、执行命令、搜索网页 | 是；每次调用都经 PermissionEngine | builtin provider 或 MCP wrapper |
| **Skill** | 任务知识、步骤约束和依赖声明，通常来自 `SKILL.md` | 否；它指导模型如何使用 Tool | App skill registry |
| **MCP** | 外部工具的连接/发现/传输 provider，将 MCP tool 转换为本地 ToolDescriptor | 连接本身不等于授权；调用后的 Tool 才可能有副作用 | App MCP Gateway/config |
| **Agent** | 主 Agent 或受限 Subagent 的执行 profile：模型、提示词、可用 Capability 子集、预算和并发限制 | 可通过其获准的 Tool 执行 | App agent profile + RuntimeAdapter |

关系如下：

```text
Capability "mcp.server:global/docs"
  -> Trusted MCP provider "global/docs"
  -> Tools discovered from the Server allow-list
  -> Builtin capability "web_research" or selected Tavily MCP tools

Capability "coding-workspace"
  -> Skill "coding-workspace"
  -> Builtin tools "workspace.read", "workspace.write", "shell.execute"
  -> Optional Agent profile "review-subagent"
```

因此 MCP 不是与 Skill 并列的提示词层，也不是直接授予模型的“万能能力”；它是 Tool 的外部来源。Agent 也不是一组 Tool 的别名，而是消费受限 CapabilitySet 的执行主体。PermissionPolicy 横切四类组件：Skill 不能绕过权限，MCP 不能绕过权限，子 Agent 只能继承权限子集。

Tool 必须同时支持内部和外部来源，并在编译为 `ToolDescriptor` 后走同一权限、事件和审计通道：

| Tool 来源 | 例子 | 接入规则 |
| --- | --- | --- |
| **内建 Tool** | 工作区读写、Shell、Git、Artifact writer | 由 HydroAgent/SDK adapter 实现；仍需要 PermissionEngine |
| **第一方 provider** | 内部网页检索、文档转换服务 | 由 App 注册 provider；记录版本和配置 fingerprint |
| **外部 MCP Tool** | 用户配置的数据库、日历、知识库 MCP | MCP Gateway 转为 ToolDescriptor；server/tool allow-list 与权限校验必需 |
| **外部 adapter Tool** | 专有 HTTP API、客户本机 CLI 的安全 wrapper | 必须实现 ToolProvider contract；不能把任意代码对象直接塞给模型 |

Skill 也可以是第一方、用户本地或受信任第三方来源，但所有来源都要经过 App 的来源/版本/信任登记。第一阶段不做开放 marketplace；“可挂载”不等于“默认信任”。

### 7.3 ResolvedCapabilitySet

```python
class ResolvedCapabilitySet(BaseModel):
    resolver_version: str
    capabilities: list[CapabilityRef]
    tools: list[str]
    mcp_groups: list[str]
    subagent_profiles: list[str]
    permission_policy_id: str
    resolution_reason: str
    resolved_at: datetime
```

初始解析结果在 Run 创建前生成，写入 revision `1` 的不可变 `CapabilitySnapshot`。工具实际编译失败时，Run 必须失败并记录原因，不能悄悄退回到权限更宽或能力更多的配置。

### 7.4 CapabilitySnapshot

快照至少包含：

```json
{
  "schema_version": 1,
  "revision": 1,
  "resolver_version": "hyperdesktop-capabilities@1",
  "capabilities": [
    {"id": "mcp.server:global/docs", "version": "1.0.0", "kind": "mcp"}
  ],
  "tools": ["mcp__global__docs__read_document"],
  "providers": [
    {"id": "mcp.global.docs", "kind": "mcp", "transport": "streamable_http"}
  ],
  "subagents": [],
  "permissions": {
    "mcp_connect": "approval",
    "workspace_read": "deny",
    "workspace_write": "deny"
  },
  "config_fingerprints": {
    "skill_source": "sha256:...",
    "provider_config": "sha256:..."
  }
}
```

快照记录“实际允许并编译的集合”，不记录大工具输出，也不代表未来重试必须使用同一外部服务。Retry 创建新 Run，并保存 `retry_of_run_id`。

### 7.5 自动解析、显式意图与能力 revision

产品不要求用户每次任务都先选择“我是要研究还是编码”。Composer 提供可选的高层意图：`auto`、`research`、`workspace`、`coding`；它不是工具列表，也不能直接越权授予能力。

1. 用户显式选择的高层意图优先于自动判断。
2. 未选择时，Resolver 只根据 Capability metadata、任务文本、Project trust 和 App policy 生成初始 CapabilityPlan；此阶段不读取完整 Skill 正文、不连接 MCP、不执行工具。
3. 纯 BaseChat 或已被策略允许的只读计划可直接开始；需要确认的网络、文件写入、Shell、发布或新 MCP scope 在调用前请求 Approval。
4. Run 启动后，模型可以在当前 revision 已授权的工具集合内自由组合调用。
5. 若模型或 provider 发现需要未包含的能力，不能直接添加工具。它必须发出 `capability.escalation_requested`，暂停在安全边界，由 Resolver 生成新的 CapabilityPlan。
6. 策略允许且不需人工确认时，系统记录原因并创建下一 revision；需要确认时 Run 进入 `waiting_approval`，用户批准后才创建下一 revision 并 resume。

一条 Run 可有多个不可变 CapabilitySnapshot revision：revision `1` 是初始计划，revision `n + 1` 是一次经过策略和可选审批的能力升级。每个工具调用、Approval、Artifact 和 RunEvent 都带 `capability_revision`，因此历史查看可以回答“这次调用当时为什么有这个权限”。这不是任意热插拔：adapter 必须在工具调用之间或 DeepAgents interrupt 等安全边界重新编译/恢复图，不能在一个正在执行的 tool call 中改变权限。

### 7.6 一个 HydroAgent，不是两种产品

HydroAgent 始终是同一个个人通用 Agent：同一 App、同一 Conversation、同一模型设置、同一消息历史和同一 Run/审计体系。`BaseChat` 只是内部名称，表示某次 Run 的能力集合为空；它不是用户需要另外启动、安装或切换到的“基础版”。

每次 Run 由 CapabilityResolver 决定实际 profile。用户显式选择的模式优先；未显式选择时，resolver 依据任务和安全策略给出候选。产品 UI 应显示本次实际启用的能力，例如“研究”“工作区读取”或“编码”，而不是暴露“基础 Agent / 升级 Agent”的产品分裂。

| 用户任务 | 同一 HydroAgent 的本次 Run profile | 典型实际能力 |
| --- | --- | --- |
| 解释、写作、日常讨论 | `BaseChat` | 无外部工具 |
| “使用已配置的文档 MCP” | `mcp.server:global/docs` | 该 Server allow-list 内的工具；连接与副作用按策略审批 |
| “看看这个项目里的配置” | `workspace-read` | 已选工作区内的只读文件工具 |
| “修改代码并跑测试” | `coding-workspace` | 文件写入、Shell、Git；副作用逐项审批 |
| “让一个子任务并行整理” | `subagent-enabled` | 已声明 profile 的子 Agent，权限只能继承子集 |

因此，“默认不挂工具”只是**拒绝把所有能力常驻绑定给每一次请求**，不是拒绝通用 Agent 在需要时获得这些能力。这样做有三个必要原因：DeepAgents 默认可能携带内建文件工具、MCP/Skill schema 会消耗大量上下文、且文件/Shell/网络等能力不能因为用户发送普通聊天消息而静默获得授权。

## 8. 权限模型与审批

### 8.1 权限维度

权限由三部分组成：**动作、资源范围、决策策略**。

| 动作 | 典型资源 | 默认策略 |
| --- | --- | --- |
| `workspace.read` | 已选择 Project 的相对路径 | allow（受路径范围约束） |
| `workspace.write` | 工作区文件 | approval |
| `shell.execute` | 命令与工作目录 | approval |
| `network.request` | URL/域名 | approval 或 allow-list |
| `mcp.invoke` | MCP server/tool | approval 或 provider policy |
| `publish.external` | 外部发布目标 | approval |
| `subagent.spawn` | 子 Agent profile | allow（仅已声明 profile） |
| `secret.read` | secret reference | deny to model；仅 provider/backend 可读 |

权限策略必须在后端判定，前端只能显示和发起决策，不能自行授予权限。

### 8.2 PermissionPolicy

```python
class PermissionPolicy(BaseModel):
    id: str
    version: str
    rules: list[PermissionRule]
    workspace_roots: list[str]
    network_allowlist: list[str]
    require_approval_for: list[str]
    deny_unknown_actions: bool = True
```

规则匹配顺序：显式 deny > scope 不匹配 > approval > allow。任何未知动作默认 deny。子 Agent 只能获得父 Run 权限的子集，不能自行升级；父 Run 被取消时，子 Agent 必须一并取消。

### 8.3 Approval 状态机

```text
pending -> approved -> consumed
pending -> rejected
pending -> expired
pending -> cancelled
```

`approved` 只允许对应的单次动作消费；重复提交必须幂等。拒绝不调用工具，不产生副作用。Approval 决策事件和调用结果必须持久化。

当前 `ApprovalStatus` 只有 pending/approved/rejected；新增 `expired/consumed/cancelled` 前先做 additive migration，并保持旧值兼容。

## 9. Run 生命周期与 RuntimeAdapter

### 9.1 Run 状态机

```text
queued
  -> resolving
  -> running
  -> waiting_approval
  -> resuming
  -> running
  -> succeeded | failed | cancelled

running / waiting_approval -- process crash --> interrupted
interrupted -- resume --> resuming
interrupted -- retry --> new queued Run
```

规则：

- 同一顶层 Conversation 同时最多一个活动 Run；当前 `RuntimeService` 的 per-conversation lock 保留。
- 子 Agent 可以产生 child Run，但只能挂在父 Run 下，不能被用户当成独立输入 Run 直接提交。
- Run 在当前 capability revision 内可以自由组合已授权工具；发现新能力时通过 `capability.escalation_requested` 进入安全边界，必要时等待 Approval，再创建新的 revision。
- `resume` 继续同一 Run 和同一 checkpoint（若 adapter 能证明兼容）；`retry` 创建新 Run，不能覆盖旧 Run。
- 进程启动时，未完成 Run 变为 `interrupted`，保留原始消息、事件和 checkpoint 状态，不伪装成成功。

### 9.2 RunContext

```python
class RunContext(BaseModel):
    run_id: str
    conversation_id: str
    parent_run_id: str | None = None
    input_message_ids: list[str]
    model_ref: ModelRef
    capability_snapshot_id: str
    capability_revision: int = 1
    permission_policy: PermissionPolicy
    runtime_session_id: str
    cancel_token: str
```

`RunContext` 不向模型暴露 SDK 数据库路径、内部 checkpoint key 或 secret 内容。当前 `project_path` 仍可在 HyperDesktop -> DeepAgents adapter 的过渡适配层内部使用；不把它加入新的 Foundation 公共合同。

### 9.3 RuntimeAdapter 端口

```python
class RuntimeAdapter(Protocol):
    async def start(self, context: RunContext) -> AsyncIterator[AdapterEvent]: ...
    async def resume(self, context: RunContext, approval: ApprovalDecision) -> AsyncIterator[AdapterEvent]: ...
    async def reconfigure(self, context: RunContext) -> AsyncIterator[AdapterEvent]: ...
    async def cancel(self, context: RunContext) -> None: ...
    async def delete_session(self, runtime_session_id: str) -> None: ...
```

DeepAgents adapter 负责：

1. 根据 `ResolvedCapabilitySet` 创建 graph 与 middleware；
2. 绑定私有 checkpoint key；
3. 将 stream/tool call/interrupt 转为标准事件；
4. 将 Approval 决策映射为 graph resume；
5. 在 capability revision 边界重新编译或恢复 graph，不在正在执行的工具中切换权限；
6. 将实际工具、Skill、MCP、subagent 清单报告给 Foundation。

Foundation 不调用 `create_deep_agent()`，也不依赖 LangGraph 原始 event 结构。

## 10. 标准事件合同

### 10.1 Event envelope

```json
{
  "id": "uuidv7",
  "run_id": "uuid",
  "sequence": 12,
  "kind": "tool.completed",
  "schema_version": 1,
  "occurred_at": "2026-08-03T10:00:00Z",
  "payload": {}
}
```

### 10.2 事件类型

| 事件 | 持久化 | 作用 |
| --- | --- | --- |
| `run.started` | 是 | Run 进入执行 |
| `run.status_changed` | 是 | 状态转换 |
| `assistant.delta` | 可选/短期 | 实时文本增量；不要求永久保留每个 token |
| `assistant.finalized` | 是 | 最终 Assistant Message 已提交 |
| `tool.started` | 是 | 工具名、调用 ID、脱敏参数摘要 |
| `tool.completed` | 是 | 成功摘要、耗时、Artifact 引用 |
| `tool.failed` | 是 | 脱敏错误和可恢复性 |
| `approval.requested` | 是 | 权限动作和 scope |
| `approval.resolved` | 是 | 决策和决策原因 |
| `capability.resolved` | 是 | 本次 Run 激活的 capability revision |
| `capability.escalation_requested` | 是 | 当前集合之外的能力请求 |
| `artifact.created` | 是 | Artifact 元数据 |
| `run.completed` | 是 | 终态成功 |
| `run.failed` | 是 | 终态失败 |
| `run.cancelled` | 是 | 终态取消 |
| `runtime.warning` | 是 | 非终止警告 |

兼容当前事件名的映射表：

| 当前事件 | 标准事件 |
| --- | --- |
| `assistant_delta` | `assistant.delta` |
| `context_compacted` | `runtime.warning` 或专用 `context.compacted` |
| `context_summary` | `context.summary` |
| `completed` | `run.completed` |
| `error` | `run.failed` / `tool.failed`（按来源区分） |
| `cancelled` | `run.cancelled` |

### 10.3 回放与实时流

- 实时订阅读取持久化事件的独立 cursor；当前 `events_after()` 的模式保留。
- 重新打开历史 Run 时只读取标准持久化事件和最终消息，不重新调用模型或工具。
- Event payload 版本化；UI 遇到未知事件只显示通用事件，不阻塞整条时间线。
- token delta 可以短期保留或按策略裁剪；最终消息和关键工具/审批/Artifact 事件必须保留。

## 11. Skill、MCP、工具和子 Agent 装配

### 11.1 CapabilityResolver

Resolver 是 HyperDesktop 的应用策略组件，输入：

- 用户当前任务和显式模式选择
- 当前 Project/Conversation 状态
- App capability registry 中的候选 descriptors
- Project trust state
- 用户权限设置
- 当前模型支持的工具调用能力

输出 `ResolvedCapabilitySet`。Resolver 不能直接执行工具，也不能把 secret 放进输出。

### 11.2 Skill Loader

Skill registry 只保留：ID、版本、简述、tags、manifest 路径、信任状态、所需 MCP 组和权限声明。完整 `SKILL.md` 只有在能力匹配且策略允许后才读取。

Skill 不等于工具集合：它提供任务知识、操作约束和能力依赖声明；实际工具由 provider/adapter 编译。

### 11.3 MCP Gateway

MCP Gateway 的职责：

1. 根据已解析的 MCP group 读取 App 配置；
2. 通过 SecretProvider 建立连接，并按传输类型管理 session 生命周期；
3. 对 server/tool 做 allow-list 和权限校验；
4. 只暴露当前 Run 需要的工具 schema；
5. 将调用事件和脱敏结果交给 Foundation。

第一阶段不做万能 MCP marketplace 或 OAuth 平台；配置和信任由 HyperDesktop 管理，SDK 只保存 Run 的脱敏 snapshot。

所有内建、MCP 和外部 Tool 来源实现同一 provider port：

```python
class ToolProvider(Protocol):
    async def describe(self, provider_config: ProviderConfig) -> list[ToolDescriptor]: ...
    async def activate(self, run_context: RunContext) -> ActivatedToolSet: ...
    async def invoke(self, invocation: ToolInvocation) -> ToolResult: ...
    async def close(self, run_id: str) -> None: ...
```

`PermissionEngine` 位于 `invoke()` 之前；provider 不接收浏览器传来的原始 secret，也不能自行跳过 Host 的事件写入。

#### stdio MCP session 生命周期（已落地）

stdio MCP server 的本地进程由 MCP session 持有。对同一项目、作用域、refs 和配置指纹，Runtime 会在多个 Run 之间复用 session，避免每次 Run 重新拉起 stdio 进程。session 默认单并发；多个 stdio server 组合时取配置中的最小 `maxConcurrency`，缺失或非法值按 `1` 处理。

每个 Run 获得一个临时 lease。Run 结束或取消时，只取消该 Run 的 pending 调用并释放 lease，不关闭仍被其他 Run 使用的 session。配置或 refs 变化时，旧 session 不再接受新 Run，进入 `draining`；已有 Run 和调用完成后关闭，再由下一次 Run 建立新 session。等待旧 session 空闲最多 30 秒，超时会记录 warning 并强制关闭。异常 session 会在下一次 Run 重新建立，空闲超过 30 分钟的 session 会被回收，应用退出时统一关闭全部持久化 session。

因此，stdio MCP 配置更新后通常直接发起下一次 Run 即可生效，不需要重启 HydroAgent。删除后以不同配置重新添加也会在下一次 Run 替换旧 session；如果删除后用完全相同的配置立即重新添加，配置指纹无法区分这次删除/重建，若需要强制拉起新进程，应先执行应用级 MCP 连接清理或重启应用。SSE/Streamable HTTP 等远程 MCP 仍保持每个 Run 新建和释放连接的行为。

### 11.4 Agent Provider 与 Subagent

Agent 挂载分为三类，统一由 `AgentProfileDescriptor` / `AgentProvider` 管理：

| 类型 | 例子 | 本阶段支持方式 |
| --- | --- | --- |
| **内建 Agent profile** | BaseChat、研究助手、代码审阅子 Agent | HydroAgent 随产品提供；由 DeepAgents adapter 编译 |
| **用户定义 profile** | 用户自定义的“论文整理助手”或“项目审阅助手” | 声明式配置模型、系统指令引用、Skill/Tool/Agent 引用、预算和权限上限；运行在 HydroAgent runtime 内 |
| **外部 Agent provider** | 客户自己的本机 Agent、远程 Agent 服务、未来 A2A adapter | 通过受限 adapter contract 接入；不直接注入宿主 graph 或数据库 |

第一阶段先支持前两类。用户定义 profile 是配置，不允许上传任意 Python/Node 代码到 HydroAgent 进程。它复用 HydroAgent 的权限、审批、事件和 Artifact 合同，因此最容易审计和恢复。

外部 Agent provider 是后续扩展点，不应做成“把客户 Agent 的全部工具和密钥挂到主 Agent”。外部 provider 只接收脱敏的 `DelegatedRunContext`、已缩小的 CapabilitySet、预算和可选一次性工具授权；它返回标准 `RunEvent`、Approval 请求和 Artifact 描述。任何 A2A 或厂商协议都只实现这个 adapter port，不能成为 Foundation 的公开依赖。

```python
class AgentProvider(Protocol):
    async def start(self, context: DelegatedRunContext) -> AsyncIterator[AdapterEvent]: ...
    async def resume(self, context: DelegatedRunContext, approval: ApprovalDecision) -> AsyncIterator[AdapterEvent]: ...
    async def cancel(self, delegated_run_id: str) -> None: ...
```

父 Agent 创建子 Agent 前必须通过 `subagent.spawn` 权限检查。子 Agent 的实际执行作为 child Run 记录，使用独立 runtime session 和 checkpoint key；其事件通过 `parent_run_id` 和 `capability_revision` 关联。子 Agent 不能获得父 Run 未声明的工具，也不能访问浏览器端 secret。父 Run 取消、权限收窄或数据范围失效时，所有 child Run 必须一并取消或停止。

## 12. HTTP/SSE 公共 API 设计

第一阶段保持现有路由兼容，在其上增加 typed contract；不让前端直接提交任意 Python import、MCP command 或工具函数。

### 12.1 Run

```text
POST /conversations/{id}/messages
  body: { content, mode?, capability_refs? }
  -> { message, run, queued }

GET /runs/{id}
GET /runs/{id}/events?after={sequence}
POST /runs/{id}/cancel
POST /runs/{id}/resume
POST /runs/{id}/retry
```

`mode` 和 `capability_refs` 只是用户意图；最终能力由 App Resolver 解析，不能由浏览器直接越权授予。

### 12.2 Approval

```text
GET  /runs/{id}/approvals
POST /approvals/{id}/resolve
  body: { decision: "approve" | "reject", reason? }
```

决策 API 必须检查：Approval 所属 Run、当前状态、过期时间、请求 token 和幂等键。审批结果返回后由 RuntimeService 调用 adapter `resume()`。

### 12.3 Capability 状态

```text
GET  /capabilities/available
GET  /runs/{id}/capabilities
GET  /runs/{id}/artifacts
```

这些接口只返回 descriptor、snapshot 和产物元数据，不返回 Skill 正文、MCP secret 或内部 checkpoint 信息。

## 13. 前端设计

保持现有前端协调边界：

| 责任 | 模块 |
| --- | --- |
| 页面装配与跨域 wiring | `App.tsx` |
| 纯状态、Run/Approval/Capability snapshot | `app-state.ts` |
| 项目/Conversation 导航 | `useWorkspaceNavigation.ts` |
| SSE、Run 订阅、取消、resume/retry | `useRunLifecycle.ts` |
| API DTO 与 transport | `api.ts` |
| 能力选择与状态展示 | 新增 `CapabilityPicker` / `CapabilityStatus` |
| 审批交互 | 新增 `ApprovalCard` |
| 事件时间线 | 新增 `RunTimeline` |

UI 规则：

- 普通聊天默认显示 BaseChat，不显示所有工具目录。
- 当前 Run 显示实际启用的能力和权限状态，不显示未启用的 MCP/Skill schema。
- ApprovalCard 显示动作、资源 scope、风险提示和 approve/reject 控件。
- 工具事件显示名称、状态、耗时和脱敏摘要；不把完整 secret 或大输出塞进聊天正文。
- RunTimeline 支持历史 Run 只读查看；resume/retry 是独立显式动作。

## 14. 增量实施计划

### Phase A：合同与 Store facade

目标：不改变当前用户行为，先建立边界。

- 新增 contracts、capabilities、permissions、events 的 Python 模块。
- 为现有 `Store` 增加 `FoundationStore` facade；新的 Run 代码只依赖 facade/ports。
- 给 `runs` 增加 `runtime_session_id`、`parent_run_id`、初始 `capability_snapshot_id`、`permission_policy_json` 等 additive 字段；新增 `run_capability_snapshots` 表支持 revision。
- 给 `events` 增加 `schema_version`、`dedupe_key`、`persisted` 或等价 metadata。
- 保留现有表名、旧事件名和 API DTO，新增兼容映射。
- 增加迁移、幂等和回滚测试。

退出条件：普通 BaseChat 的 139 后端测试和现有前端测试保持通过；数据库升级后旧数据可读取。

### Phase B：标准事件、Recovery 和最小回放

- 统一 `RuntimeEvent` envelope 和事件映射。
- 将 restart/cancel/failure 状态纳入可验证状态机。
- 增加 `GET /runs/{id}/events?after=` 和 typed frontend event parser。
- 增加 `auto`/高层意图输入和 CapabilityPlan 的解析边界；暂不连接 provider。
- 先实现基础 RunTimeline，不接入复杂工具 UI。

退出条件：刷新、后端重启后可查看历史 Run，且不会重新执行任何模型/工具。

### Phase C：Approval Core

- 扩展 Approval 状态机、过期和幂等决策。
- 实现 adapter interrupt -> `waiting_approval` -> resume/reject/cancel。
- 实现能力升级请求：审批通过后生成新的 capability revision，再通过 adapter 安全边界 reconfigure/resume。
- 完成 ApprovalCard、决策事件和拒绝无副作用测试。

退出条件：刷新后 pending Approval 可恢复；拒绝不产生工具调用。

### Phase D：MCP Server 管理与按需装配

- App MCP catalog、作用域 resolver 和 Settings 管理；支持 stdio、SSE、Streamable HTTP。
- 复用官方 `mcp` SDK 与 `langchain-mcp-adapters` 做连接、工具转换和 session；不引入 `deepagents-code` 整包。
- 只加载用户选择且已信任 Server 的 allow-list 内工具，并持久化 CapabilitySnapshot、tool events、Approval 和 Artifact。

退出条件：普通聊天不连接 MCP；MCP Run 的实际 Server、传输、工具、调用和审批可追溯。

### Phase D.5：内置 Web Access / Web Research 切片（已取代原 MCP 消费方案）

- 用户显式选择 `builtin:web-access`，由内部 Provider 提供稳定 `web_search` / `web_open` 产品合同。
- 用户可显式选择 `builtin:web-research`，由内部 Tavily adapter 提供一次 `web_research` 报告任务；官方 Tavily MCP 作为独立备用通道通过 M3 MCP 选择。
- 来源、引用、失败与网络边界写入 Run snapshot 和工具事件；不经 MCP Server、MCP session 或 MCP approval 链路。

退出条件：普通聊天不联网；启用 Web Access 的 Run 能解释实际 Provider、来源和工具。

### Phase E：文件/文档与编码 Capability

- 先做受控 `workspace.read`、文档处理和 Artifact 生成。
- 再做 `coding-workspace`，引入文件写入、Shell、Git 和 diff 审批。
- 编码能力只作为独立 Skill，不改变 BaseChat 默认 profile。

### Phase F：SDK/App 物理提取与 S6

- 将 Foundation contracts/store/run service 提取到 `sdk/`。
- 将 HyperDesktop resolver、model profiles、capability registry、MCP config 提取到 `apps/hyperdesktop/`。
- 将 App-owned 表迁移到 `app/app.sqlite3`。
- 引入 `WorkspaceRef`、`LocalWorkspace(canonical_path)` 和 `WorkspaceBackend`，完成第二消费者检查。

### Phase G：分发

只有在 Phase F 后再做 Python sidecar、Tauri installer、签名、更新和跨平台发布。

### 14.1 可执行的最小垂直切片顺序

Phase A-F 是架构阶段；实际开发应按下面的“每片都能运行和验收”的顺序推进。每个切片都必须同时包含 SDK/Runtime 合同、HyperDesktop 消费代码、Fake/集成测试和必要的本机 smoke，不先堆空接口。

#### Step 0：冻结兼容基线

- 保留当前 BaseChat 行为、HTTP/SSE 路由、`Store` 表名和 Tauri dev shell。
- 建立 schema version、迁移备份、事件 envelope 兼容映射。
- 记录当前基线：后端 139 tests、前端 74 tests、frontend build、Tauri native smoke。

退出条件：后续每个切片都能证明普通聊天和历史恢复没有回归。

#### Step 1：Tool Kernel（建议的第一刀）

先不接 MCP、Skill、Shell 或子 Agent，只完成最小 Tool 控制内核：

- `ToolDescriptor`：名称、版本、参数 schema、权限动作、是否有副作用。
- `ToolProvider` / `ToolInvocation` / `ToolResult` 合同。
- `ToolRegistry`：按 Run 的 resolved tool IDs 生成工具集合。
- `PermissionEngine`：先实现 allow/deny/approval 三种决策。
- `tool.started`、`tool.completed`、`tool.failed` 事件。
- `FakeToolProvider` 和 FakeRuntimeAdapter 测试。

退出条件：一个 Run 能在不改变现有 BaseChat 的情况下，显式解析一个 Tool、执行一次、记录事件并在拒绝时不执行。

#### Step 2：内建只读 Tool：`workspace.read`

选择当前已打开 Project 内的单个文件读取作为第一个真实 Tool。它复用现有资源路径校验，但通过 ToolProvider/PermissionEngine 进入 Runtime，不让模型直接调用 App 文件 API。

- 只允许已选择 Project 的工作区相对路径。
- 拒绝 traversal、符号链接越界、目录读取和超大文件。
- 工具结果限制大小，超出部分转 Artifact/摘要。
- UI 显示本次 Run 使用了 `workspace.read` 及其路径 scope。

退出条件：用户明确要求读取项目文件时才装配；普通聊天的实际 tools 仍为空；刷新/重启后调用事件可回放。

#### Step 3：副作用 Tool：`workspace.write` + Approval

- 先生成 diff/临时内容，再请求 Approval。
- Approval 通过后原子写入；拒绝或过期不落盘。
- 记录目标相对路径、旧 revision、新 revision、diff 摘要和结果 Artifact。
- 支持取消、重复决策幂等和写入失败回滚。

退出条件：审批、拒绝、取消、重启恢复和无副作用测试全部通过。

#### Step 4：`shell.execute` 与受控命令

- 增加工作目录、环境变量 allow-list、超时、输出上限和退出码。
- 高风险命令在 PermissionEngine 中 deny 或强制 Approval；规则不放在前端。
- 进程树、取消和清理必须可验证，不能把已取消任务直接放回未来 Runtime Pool。

退出条件：在临时 workspace 中完成一条安全命令；超时、取消、失败和重启都留下准确 Run/Event 状态。

#### Step 5：第一个本地 Skill

实现一个 `workspace-assistant` Skill，验证“知识与工具分离”：

- registry 只读取 manifest metadata。
- 命中后才读取 `SKILL.md`。
- Skill 只声明 `workspace.read/write` 和权限需求，不直接执行 Python 代码。
- UI 显示本次激活的 Skill 和 Capability revision。

退出条件：普通聊天不会加载完整 Skill；Skill 依赖缺失时 Run 明确失败，不静默扩大工具集合。

#### Step 6：MCP Server 管理与加载

- Settings 管理全局/项目 Server，支持 stdio、SSE、Streamable HTTP、导入和外部配置发现。
- Resolver 仅在用户明确选择且 Server 已信任时建立 session，获取 allow-list 内工具并交给 DeepAgents。
- 连接、模型不可用、鉴权失败、工具调用失败和关闭都进入标准事件语义。
- 用一个真实 stdio Server 与一个真实远程 Server 做本机 smoke，不能只验证配置存在。

退出条件：普通聊天不连接 MCP；已选择 Server 的 Run 可恢复并解释实际使用的传输、MCP provider 和工具。

#### Step 7：内置 Web Access / Web Research 切片（已取代原 MCP 消费方案）

- 用户选择 `builtin:web-access` 后装配内部 Provider，暴露 `web_search` / `web_open`、来源、引用和 Artifact。
- 用户选择 `builtin:web-research` 后装配内部 Tavily adapter，暴露单次 `web_research` 报告；官方 Tavily MCP 可作为独立备用通道选择。
- 复用通用 Run snapshot、权限与事件合同，但不建立 MCP 连接或映射外部 MCP 工具。

退出条件：启用 Web Access 的 Run 可追溯来源与工具；普通聊天不联网。

#### Step 8：内建 Subagent profile

- 先支持 HydroAgent 自己提供的受限 profile，例如 `research-summarizer`。
- child Run 使用独立 RuntimeSession、预算和 CapabilitySet 子集。
- 父 Run 取消、权限收窄或 scope 失效时，子 Run 一并停止。

退出条件：子 Agent 的输入、工具、事件、Artifact 和权限继承可审计，且不能访问父 Run 未授予的资源。

#### Step 8：用户定义与外部 Agent Provider

- 先支持声明式用户 Agent profile，不允许任意代码注入宿主进程。
- 再实现外部 AgentProvider adapter，接收 `DelegatedRunContext`，返回标准 RunEvent/Approval/Artifact。
- 外部 Agent 不直接访问 SDK 数据库、secret、宿主 Tool 对象或未授权 workspace。

退出条件：外部 Agent 与内建 Agent 使用同一 Run/Permission/Event 合同，协议差异只停留在 adapter 层。

#### Step 9：SDK/App 物理提取

在至少一个真实 Capability 和一个真实外部 provider 通过验证后，再进入 S6：提取 `sdk/` 与 `apps/hyperdesktop/`，迁移 App-owned 数据库，最后处理 `WorkspaceRef/WorkspaceBackend`。

### 14.2 每个切片的统一 Definition of Done

每个 Step 都必须满足：

1. SDK public contract 和迁移已定义，App 不直接读 SDK 表。
2. Resolver/Provider/RuntimeAdapter/UI 至少有一条真实用户路径。
3. FakeRuntimeAdapter 覆盖成功、失败、取消、拒绝或恢复中与本切片相关的状态。
4. 标准事件、CapabilitySnapshot、权限决策和 Artifact（如适用）可查询/回放。
5. secret、内部 checkpoint key 和未授权工具 schema 不出现在浏览器。
6. 基线后端、前端、build 和 Tauri smoke 不回归。

## 15. 数据迁移方案

### 15.1 Additive migration 原则

1. 先加列/表，再双写或兼容读取。
2. 新代码优先读新字段，旧字段缺失时使用旧快照兼容路径。
3. 验证旧数据和新数据一致后，再停止旧写入。
4. 任何迁移失败都保留原数据库备份，不删除未知列或未知表。
5. 每个 schema version 提供 forward migration 和诊断信息；不依赖手工 SQL。

### 15.2 当前表到目标表

| 当前表 | 目标逻辑实体 | 处理 |
| --- | --- | --- |
| `projects` | `Project` | 继续使用；`canonical_path` 在 S6 前冻结为 App 扩展 |
| `conversations` | `Thread` | 保留物理表名，先统一 SDK DTO 命名 |
| `messages` | `Message` | 保留并增加结构化 content 的兼容版本 |
| `runs` | `Run` | additive 增加 runtime/capability/policy/parent 字段 |
| `run_capability_snapshots` | `CapabilitySnapshot` | 新增；`(run_id, revision)` 唯一，初始 revision 为 1 |
| `events` | `RunEvent` | additive 增加标准 envelope metadata |
| `approvals` | `Approval` | additive 扩展 expiry/consumed/idempotency |
| `artifacts` | `Artifact` | additive 增加 storage metadata 和 digest |
| `runtime_bindings` | `RuntimeSession` | SDK 私有命名和字段逐步收口 |
| `model_profiles` | App `ModelProfile` | 当前保留；Phase F 迁出 SDK DB |
| `model_catalog` | App `ModelCatalog` | 当前保留；Run 只消费能力快照 |
| `context_settings` | App policy | 当前保留；入 Run 时快照化 |

## 16. 测试与验收规范

### 16.1 SDK 核心测试

- 临时 `storage_dir` 初始化、重复打开写锁和只读行为。
- 迁移前数据库升级后所有历史 Project/Conversation/Run 可读取。
- `FakeRuntimeAdapter` 覆盖成功、失败、取消、等待审批、resume、reject、crash recovery。
- 同一 Conversation 并发 Run 被拒绝或排队；子 Agent 只能继承权限子集。
- 未选择模式时自动解析；显式高层意图覆盖自动候选但不能绕过权限。
- 已运行 Run 的 capability escalation 只能在安全边界生成新 revision，不能在 tool call 中途越权热插拔。
- 事件 sequence、幂等键、schema version 和未知事件兼容。
- Artifact 写入、digest、删除失败和 backup manifest。
- secret 不出现在 DB、snapshot、event、API response 和前端状态。

### 16.2 App/API 集成测试

- 普通 BaseChat 的真实 tools 集合为空。
- 能力解析只返回启用且信任的 Capability。
- Skill 未匹配时不读取完整 `SKILL.md`。
- MCP 未激活时不连接、不暴露工具 schema。
- MCP Run 的 snapshot、tool/approval/artifact 事件可从详情和事件接口读取；内置 Web Access 另以同一 Run 事件合同记录来源和引用。
- 断线重连使用事件 cursor，不产生重复副作用。

### 16.3 前端测试

- CapabilityPicker 只提交用户意图，不提交任意工具实现。
- ApprovalCard 对 pending/approved/rejected/expired/consumed 显示一致。
- RunTimeline 能处理未知事件、断线、历史终态和中断态。
- Run 取消、resume、retry 的按钮状态不会与 Composer 或导航状态冲突。

### 16.4 真实 smoke

每个新 Capability 至少包含一次本机真实 provider smoke，记录：

- 实际连接的 MCP/provider
- 实际暴露的工具清单
- 实际权限决策
- 生成的事件和 Artifact
- 失败或取消后的清理结果

不能只验证“配置已注册”。

## 17. 安全与可靠性守门

1. 未知动作默认 deny；工具实现不能自行绕过 PermissionEngine。
2. 前端 request token 只保护本机 API 写入，不等同于能力授权；最终授权由后端策略决定。
3. 所有文件路径先解析为工作区内相对路径，拒绝 traversal、junction/symlink 越界和工作区外访问。
4. Shell 命令必须保留原始命令摘要、工作目录、审批和退出码；危险命令策略在后端执行。
5. MCP server 只允许显式配置的 endpoint 和 tool group；连接异常不得静默切换到未知 provider。
6. Run/Approval/Artifact 的状态变更必须幂等；重复 SSE 不得重复工具调用。
7. 取消 Run 时，不能提前把正在执行的资源归还到未来的 Runtime Pool；Registry/池化另行设计。
8. DeepAgents checkpoint 只作为 RuntimeSession 私有状态，不能作为 UI 事实或跨版本迁移合同。

## 18. 设计决策记录（ADR 摘要）

### ADR-001：SDK 拥有自己的数据库

决策：Foundation 使用显式 `storage_dir`，App 不直接操作 SDK SQLite。

原因：避免 App 复制迁移/恢复逻辑，也避免未来第二个 App 依赖 HyperDesktop 表结构。

### ADR-002：能力在 Run 边界装配

决策：解析结果在 Run 创建时冻结，不在同一 graph 中做不可审计的动态热插拔。

原因：权限、事件、恢复和结果必须可复现；也符合 DeepAgents adapter 的生命周期。

### ADR-003：能力目录归 App，快照归 SDK

决策：Skill/MCP/产品策略由 HyperDesktop 管理，SDK 只保存每次 Run 的脱敏实际快照。

原因：目录和信任策略具有产品语义，运行事实和恢复不变量具有跨 App 语义。

### ADR-004：BaseChat 是显式最小 profile

决策：普通聊天默认不包含工具；文件、网络、MCP、编码和子 Agent 按需启用。

原因：降低误调用、token 常驻成本和权限风险，同时保留通用 Agent 的扩展能力。

### ADR-005：当前物理拆分延后

决策：先用 facade 和 ownership 规则收口，Phase F/S6 再把 App 表物理迁出。

原因：当前 `Project.canonical_path`、Store 和运行链路已经稳定；立即拆分会触发高风险迁移，且不是能力切片的必要前置条件。

## 19. 第一阶段 Definition of Done

以下条件全部满足后，才认为“通用 Agent 能力运行时”完成第一阶段：

- Foundation SDK 可通过唯一 `storage_dir` 打开并独占管理自己的数据库和 artifacts。
- HyperDesktop 不直接读 SDK SQLite，不直接调用 DeepAgents。
- 普通 BaseChat 的实际工具清单为空，且连续对话/刷新/重启恢复不退化。
- 一个真实 MCP Run 能完成 Server 解析、工具枚举、权限审批、Artifact 和标准事件持久化；内置 Web Access 作为独立工具 bundle 验证搜索、打开和来源引用。
- MCP Run 刷新后可查看事件与决策，拒绝不会产生副作用，失败/取消可恢复为正确终态。
- `FakeRuntimeAdapter` 覆盖核心状态机；DeepAgents 只在 adapter 集成测试和真实 smoke 中出现。
- API key、MCP token、完整 Skill 正文和敏感工具输出不进入 SDK 数据库或前端响应。
- 编码能力可以作为独立 Capability 接入，不需要修改 Foundation 的默认聊天模型。

## 20. 当前下一步

> 状态（`v0.2.48`）：本文仍是目标架构与迁移设计，不是全部已实现清单。当前已实现项和后续执行顺序以 [当前实现与持久化边界](HydroAgent-当前实现与持久化边界.md)、[能力扩展研发指南](HydroAgent-能力扩展研发指南.md) 和 [后续开发计划与选项](HydroAgent-后续开发计划与选项.md) 为准。

M3 MCP 已完成；M4 已以独立内置 Web Access/Web Research 交付基础闭环，并保留官方 Tavily MCP 作为外部备用通道：

1. 定义 MCP Server 的全局/项目配置、作用域、信任、传输和脱敏快照。
2. 复用官方 MCP SDK 与 `langchain-mcp-adapters`，打通 stdio、SSE、Streamable HTTP 的枚举、连接、工具转换和 session 清理。
3. 未选择时普通聊天不连接 MCP；选择后能解释实际 Server、工具、权限和可回放事件。
4. 以 `builtin:web-access` 提供 `web_search` / `web_open`，以 `builtin:web-research` 提供单次 Tavily 报告；官方 Tavily MCP 由通用 MCP 机制独立提供。跨 Provider Research 编排、Capability Registry、版本化 Skill 运行时和复杂 subagent 继续后置。
