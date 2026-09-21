# HydroAgent 最小核心模型与首个 App Demo 设计

> 状态（`v0.2.44`）：BaseChat 数据与会话、工具权限管理、原生工具挂载、审批链路、Skill M2、MCP M3 基础体系、M4 内置 Web Access/Web Research 基础闭环、全局 UI 统一和自动升级第一阶段均已实现；M3 已完成真实 stdio 用户手测及 stdio / Streamable HTTP 自动化验证。M4 已交付显式启用的内置 Web Access/Web Research 基础闭环（`web_search` / `web_open` / `web_research`），官方 Tavily MCP 可作为独立备用通道；自动升级已完成 Tauri updater 签名 manifest、后台下载、进度恢复、持久化待安装状态、版本匹配校验和退出自动安装。M5a Agent Profile 已交付内置 `industry-intelligence` agent、AgentSettings、直接运行、委派多选及显式 `@agent` 委派；超过保留窗口的助手正文压缩为 `assistant.segment` 保留在 Timeline 中。跨 Provider Research 编排、通用 Capability Registry、MCP OAuth、版本化 Skill 运行时和 M5b 自定义 Tool 仍属后续架构阶段。
> 范围：定义 HydroAgent SDK/Runtime v0 的最小稳定合同，以及其第一个消费者 HydroAgent Desktop Demo。
> 核心约束：每个会话必须归属于一个本地 Project（工作目录）；Deep Agents 是可替换的执行引擎，不是产品数据模型。

## 1. 本次要解决的问题

第一个 App 不从“万能个人助手”或“连接器中心”开始，而是解决一个闭环：

```text
打开一个本地工作目录
  -> 在该目录下新建/打开会话
  -> 发送任务
  -> Agent 分析、调用模型和工具
  -> 对写入/命令请求审批
  -> 保存消息、运行过程、结果和 Deep Agents 恢复点
  -> 重启后仍可查看并继续该会话
```

产品体验以 Codex 的工作台为参照：左侧始终有当前 Project 的文件树和该 Project 的会话列表；中央是当前会话和执行过程。用户不必先理解 Persona、Skill、MCP、provider 或 runtime。

## 2. 术语与边界

| 名称 | 定义 | 所属层 |
| --- | --- | --- |
| Project | 一个用户显式打开的本地工作目录及其稳定身份、信任与配置 | SDK |
| Conversation | 用户可见的一条聊天会话；必须属于一个 Project | SDK |
| Message | 用户、Agent 或系统产生的一条可展示消息 | SDK |
| Run | 一条用户消息触发的一次完整 Agent 执行，可能含多次模型调用、工具调用、暂停和恢复 | SDK |
| Event | Run 过程中的可回放事实，如 token、工具开始/结束、状态变化 | SDK |
| Approval | 对一次高风险行动的用户决策及其审计记录 | SDK |
| Artifact | Run 产生、引用或修改的可展示产物，如文件、Diff、命令日志、报告 | SDK |
| RuntimeBinding | Conversation 与某个执行引擎的恢复绑定；Deep Agents 下保存 `thread_id` | SDK 内部 |
| Capability | 可按任务激活的一组 Skill、工具、MCP 与权限声明 | App 策略层 |
| Deep Agents adapter | 把一个 Run 交给 Deep Agents/LangGraph 并将其事件转换为 SDK Event 的实现 | Runtime 适配层 |

必须区分：

```text
Conversation = 用户看到、搜索、命名、归档的会话
Run          = 一次 Agent 工作
thread_id    = LangGraph checkpoint 的键
```

`thread_id` 不包含 Project 路径，也不能由它推断工作目录。Project 归属永远由 SDK 数据库保存。

## 3. 总体架构

```mermaid
flowchart TB
    UI["HydroAgent Desktop Demo\nReact Web UI"]
    API["Local App API\nHTTP + SSE"]
    CORE["HydroAgent SDK / Runtime\n业务模型、事务、事件、审批"]
    RESOLVER["Capability Resolver\n仅在匹配任务时加载 Skill/MCP"]
    ADAPTER["Deep Agents Adapter\n图执行、stream、checkpoint、interrupt"]
    DATA["SDK storage_dir\nSQLite + checkpoint SQLite + artifacts"]
    FS["Project path\n本地文件、Git、Shell"]
    MODEL["用户配置的模型 API\n或本地模型"]

    UI --> API --> CORE
    CORE --> RESOLVER
    CORE --> ADAPTER
    CORE --> DATA
    RESOLVER --> ADAPTER
    ADAPTER --> FS
    ADAPTER --> MODEL
    ADAPTER --> DATA
```

依赖方向只能是：

```text
Desktop Demo -> SDK public API -> Runtime adapter -> Deep Agents
```

Desktop Demo 不能直接读写 SDK SQLite，也不能直接调用 `create_deep_agent()`。Deep Agents adapter 不能拥有 Project、Conversation、Message 或 Approval 的业务真相。

## 4. 最小数据模型

### 4.1 实体关系

```mermaid
erDiagram
    PROJECT ||--o{ CONVERSATION : contains
    CONVERSATION ||--|| RUNTIME_BINDING : has
    CONVERSATION ||--o{ MESSAGE : shows
    CONVERSATION ||--o{ RUN : executes
    RUN ||--o{ EVENT : emits
    RUN ||--o{ APPROVAL : requests
    RUN ||--o{ ARTIFACT : produces
    RUN ||--o{ MESSAGE : creates
    APPROVAL ||--o| EVENT : resolved_by

    PROJECT {
      string id PK
      string canonical_path UK
      string display_name
      string trust_state
      datetime created_at
      datetime last_opened_at
    }
    CONVERSATION {
      string id PK
      string project_id FK
      string title
      string lifecycle_state
      string model_profile_id
      datetime created_at
      datetime updated_at
      datetime archived_at
    }
    RUNTIME_BINDING {
      string conversation_id PK_FK
      string runtime_kind
      string thread_id UK
      string runtime_version
      string config_fingerprint
      datetime updated_at
    }
    MESSAGE {
      string id PK
      string conversation_id FK
      string run_id FK
      string role
      string content
      string state
      datetime created_at
      datetime completed_at
    }
    RUN {
      string id PK
      string conversation_id FK
      string trigger_message_id FK
      string status
      int sequence
      datetime started_at
      datetime finished_at
      string error_code
    }
    EVENT {
      string id PK
      string run_id FK
      int sequence
      string kind
      string payload_json
      datetime occurred_at
    }
    APPROVAL {
      string id PK
      string run_id FK
      string status
      string action_kind
      string action_payload_json
      string decision
      datetime requested_at
      datetime decided_at
    }
    ARTIFACT {
      string id PK
      string run_id FK
      string kind
      string display_name
      string locator
      string metadata_json
      datetime created_at
    }
```

### 4.2 表字段与不变量

#### Project

| 字段 | 含义 |
| --- | --- |
| `id` | UUID；不从路径派生 |
| `canonical_path` | 规范化后的绝对路径；v0 全局唯一 |
| `display_name` | 默认目录名，可由用户改名 |
| `trust_state` | `untrusted`、`trusted`、`missing`；不是操作权限本身 |
| `config_revision` | Project 配置变更版本，用于运行时重新解析 |

不变量：Project 路径创建时必须存在且为目录；同一路径不创建两个 Project。路径后来不存在时保留记录并标记 `missing`，绝不静默切换到其他目录。

#### Conversation 与 RuntimeBinding

| 字段 | 含义 |
| --- | --- |
| `Conversation.project_id` | 强制非空；禁止“无工作目录会话” |
| `title` | 初始为“新会话”；首轮完成后可由本地规则或模型生成 |
| `lifecycle_state` | `active`、`archived`、`deleted`；v0 UI 仅暴露 active/archive |
| `model_profile_id` | 会话创建时的默认模型配置快照引用；Run 可另存实际使用模型 |
| `RuntimeBinding.runtime_kind` | 初始为 `deepagents`，未来可为其他 adapter |
| `RuntimeBinding.thread_id` | UUID；只用于取回该会话的 LangGraph checkpoint |
| `config_fingerprint` | 记录最近一次成功运行使用的 runtime/能力配置摘要，用于诊断，不用于权限放行 |

一条 Conversation 在 v0 固定对应一条 RuntimeBinding 和一个 `thread_id`。会话 fork、切换 runtime、跨项目迁移均不在 v0 做；未来需要时新建 Conversation 和新的 binding，而不是复用旧状态。

#### Message

| 字段 | 含义 |
| --- | --- |
| `role` | `user`、`assistant`、`system` |
| `content` | 可展示的 Markdown/纯文本，附件以结构化块或 Artifact 引用表示 |
| `state` | `complete`、`streaming`、`interrupted`、`error` |
| `run_id` | 用户消息为空；由 Agent 产生的消息归属其 Run |

用户 Message 必须在启动 Run 前落库。Assistant Message 在流式开始时创建为 `streaming`，增量写入或批量短周期写入，完成后置为 `complete`。这保证崩溃后 UI 可以显示已产生的部分文本。

#### Run

| 字段 | 含义 |
| --- | --- |
| `trigger_message_id` | 触发这次 Agent 工作的用户 Message |
| `sequence` | 会话内单调递增，便于审计与显示 |
| `status` | 下方状态机中的状态 |
| `runtime_kind/version` | 实际 adapter 版本，避免升级后无法解释旧记录 |
| `model_snapshot_json` | 实际模型名、provider/base URL 标识、参数版本；不保存 API Key |
| `capability_snapshot_json` | 本 Run 已激活的 Skill/MCP/tool policy 摘要 |
| `error_code/error_message` | 结构化失败信息 |

不变量：同一 Conversation 同时最多一个活动 Run（`queued`、`resolving`、`running`、`waiting_approval`、`resuming`）。后续消息在 v0 由 UI 禁用发送或明确排队，首版采用“需等待当前 Run 结束或取消”。

#### Event、Approval 与 Artifact

| 实体 | 最小内容 | 保留目的 |
| --- | --- | --- |
| Event | `run_id`、会话内 `sequence`、`kind`、安全裁剪后的 `payload_json` | 实时 UI、重放、诊断 |
| Approval | 行动类型、行动摘要、原始请求、决策、时间、执行结果引用 | 用户可理解的审核和审计 |
| Artifact | 文件路径/受控存储引用、展示名、类型、版本或 diff 元数据 | 文件树联动、最终交付、历史查看 |

Event 是不可变追加日志。大输出不完整塞入 `payload_json`：保存截断预览、哈希和 Artifact 引用。敏感值在 adapter 写入 Event 前脱敏。

## 5. 存储布局与持久化责任

每个使用 SDK 的 App 给出独立 `storage_dir`。首个 Demo 使用：

```text
<HydroAgent data root>/
├─ app/                         # Demo 自己的窗口、主题等偏好
└─ hydroagent/                  # 仅由 SDK 管理
   ├─ foundation.sqlite3         # Project/Conversation/Run/Message/Event/Approval/Artifact
   ├─ runtime/
   │  └─ langgraph.sqlite3       # Deep Agents / LangGraph checkpointer
   ├─ artifacts/                 # SDK 生成或托管的可展示产物
   ├─ tmp/                       # 可清理临时文件
   └─ locks/
      └─ writer.lock             # 同一 storage_dir 单写进程锁
```

| 数据 | 真正所有者 | 读取方式 |
| --- | --- | --- |
| Project、会话列表、消息、Run、审批、Artifact 元数据 | HydroAgent SDK | SDK repository / public API |
| LangGraph state、interrupt、checkpoint | Deep Agents adapter + checkpointer | adapter，按 `thread_id` 恢复 |
| 项目真实文件与 Git | 用户 Project | 经受控 backend / 工具读取 |
| API Key、OAuth token | App 的 SecretProvider 或系统凭据库 | 运行时按需读取，绝不写入 SDK 表 |

SQLite 启用 WAL、foreign keys 和 busy timeout。`Foundation.open(read_write)` 获取进程级写锁；进程内还按 `conversation_id` 获取 Run 锁。浏览器和 Tauri WebView 永远不直接访问数据库。

## 6. Runtime Adapter 合同

SDK 不把 Deep Agents 类型泄漏到上层。v0 定义一个内部可替换接口：

```python
class RuntimeAdapter(Protocol):
    async def start(self, request: RunRequest) -> AsyncIterator[RuntimeEvent]: ...
    async def resume(self, request: ResumeRequest) -> AsyncIterator[RuntimeEvent]: ...
    async def cancel(self, run_id: str) -> None: ...
```

`RunRequest` 至少包含：

```text
run_id, conversation_id, project.canonical_path,
runtime_binding.thread_id, model snapshot,
resolved capability set, permission policy,
latest user message, resume/checkpoint configuration
```

Deep Agents adapter 对一次调用做如下映射：

```text
Conversation.project_id
  -> Project.canonical_path
  -> LocalShellBackend(root_dir=project path) + 强制范围策略

Conversation.runtime_binding.thread_id
  -> config.configurable.thread_id
  -> LangGraph checkpointer 读取/写入恢复状态

Run.capability_snapshot
  -> 已激活 Skill 内容、已授权工具、必要 MCP LangChain tools
  -> create_deep_agent(...)

Deep Agents stream / interrupt
  -> RuntimeEvent
  -> SDK Event / Message / Approval / Artifact
```

注意：`LocalShellBackend(root_dir=...)` 为文件工具提供工作根目录，但不等于 OS sandbox。v0 的安全承诺是“仅对显式 Project 构建工具、危险动作要求审批”；真正的进程级隔离是后续 Docker/沙箱 backend 的演进项。

## 7. Capability 与懒加载

首个 Demo 只内置一个 `coding-workspace` Capability。它不是默认常驻 prompt，也不需要向用户展示复杂设置。

```text
初始 Run
  系统提示 + 最近会话摘要 + capability catalog（名称/一句描述）
  不包含：完整 SKILL.md、文件工具 schema、shell、Git、MCP schema

任务被识别为代码/工作目录任务
  -> 激活 coding-workspace
  -> 读取完整 Skill 指令
  -> 装配项目文件/Git/终端工具和审批 policy
  -> 需要 MCP 时才连接并注入该 Skill 声明的最小工具集合
```

v0 不做自动隐式激活高风险能力：当任务首次需要 `coding-workspace` 时，UI 显示“将使用当前项目的文件和终端能力”的轻量状态；首次写入或执行命令仍由 Approval 单独确认。

## 8. Run 状态机

```mermaid
stateDiagram-v2
    [*] --> queued: 用户 Message 已持久化
    queued --> resolving: 获得 conversation 锁
    resolving --> running: Runtime 已构建并开始 stream
    resolving --> failed: 配置/目录/模型不可用
    running --> waiting_approval: 高风险 action interrupt
    waiting_approval --> resuming: 用户批准
    waiting_approval --> running: 用户拒绝，结果回传 Agent
    resuming --> running: 使用同一 thread_id 恢复
    running --> succeeded: 产生最终 assistant message
    running --> cancelled: 用户停止
    running --> failed: runtime/provider/tool 不可恢复错误
    waiting_approval --> cancelled: 用户取消或关闭该 Run
    succeeded --> [*]
    failed --> [*]
    cancelled --> [*]
```

状态含义：

| 状态 | 可以做什么 | 必须落库 |
| --- | --- | --- |
| `queued` | 请求已被接收但尚未获取执行锁 | Run、触发 Message |
| `resolving` | 校验 Project、解析模型和 Capability | Event（可选）、失败原因 |
| `running` | 允许模型调用和低风险工具调用 | 流式 Message、Event、Artifact |
| `waiting_approval` | Agent graph 已中断，等待用户决策 | Approval、checkpoint 已写入 |
| `resuming` | 将 Approval 决策送回同一 thread | Approval 决策与 Event |
| `succeeded` | Run 正常结束 | 最终 Message、结束时间、摘要 |
| `failed` | 无法安全继续 | 错误码、可展示错误消息 |
| `cancelled` | 用户主动终止 | 终止来源和时间 |

## 9. 四个核心场景

### 场景 A：打开 Project 并新建会话

```mermaid
sequenceDiagram
    actor U as 用户
    participant UI as Desktop Demo
    participant API as Local API
    participant DB as SDK SQLite

    U->>UI: 选择本地目录
    UI->>API: openProject(path)
    API->>API: 路径规范化、检查存在和目录类型
    API->>DB: 查找或创建 Project
    DB-->>API: Project
    API-->>UI: Project、目录树根、会话列表
    U->>UI: 新建聊天
    UI->>API: createConversation(project_id)
    API->>DB: 创建 Conversation 和 RuntimeBinding(thread_id)
    API-->>UI: Conversation
```

创建 Conversation 时不调用模型，不预连接 MCP，不创建 Deep Agents graph；`thread_id` 仅作为未来恢复键保存。

### 场景 B：发送任务并完成一个只读 Run

```mermaid
sequenceDiagram
    actor U as 用户
    participant UI as Desktop Demo
    participant SDK as SDK Runtime
    participant DB as SDK SQLite
    participant AD as Deep Agents Adapter
    participant LLM as Model

    U->>UI: 发送消息
    UI->>SDK: sendMessage(conversation_id, content)
    SDK->>DB: 事务写入 user Message + Run(queued)
    SDK->>SDK: 锁定 Conversation，解析 Project 和 Capability
    SDK->>AD: start(RunRequest(thread_id, project path, policy))
    AD->>LLM: 发送最小上下文
    LLM-->>AD: 文本/工具调用
    AD-->>SDK: RuntimeEvent
    SDK->>DB: 追加 Event，更新 assistant Message
    SDK-->>UI: SSE 实时事件
    AD-->>SDK: completed
    SDK->>DB: Run(succeeded)，完成 assistant Message
```

失败恢复原则：若应用在运行中崩溃，重启时扫描 `running`/`resuming` Run，将其标为 `interrupted`，保留已写入的 Message/Event。用户可查看历史，并从会话继续发起新的 Run；是否自动恢复旧的 in-flight graph 不进入 v0。

### 场景 C：写文件审批、恢复与归档

```mermaid
sequenceDiagram
    participant AD as Deep Agents Adapter
    participant SDK as SDK Runtime
    participant DB as SDK SQLite
    actor U as 用户
    participant UI as Desktop Demo

    AD-->>SDK: approval_required(write_file, diff)
    SDK->>DB: Approval(pending) + Event
    SDK-->>UI: SSE: 显示 Diff 审批卡
    U->>UI: 批准或拒绝
    UI->>SDK: decideApproval(approval_id, decision)
    SDK->>DB: 原子写入 Approval(decided)
    SDK->>AD: resume(thread_id, decision)
    AD-->>SDK: 文件结果 / 后续事件
    SDK->>DB: Artifact(diff/file) + Event + Run 更新
    SDK-->>UI: 更新目录树和会话过程
```

审批记录必须包含“请求时的 action payload”和“用户最终决策”。批准仅对该 Approval 生效，不产生默认永久白名单。

### 场景 D：重启 App 后再次打开并继续会话

```mermaid
sequenceDiagram
    actor U as 用户
    participant UI as Desktop Demo
    participant SDK as SDK Runtime
    participant DB as SDK SQLite
    participant AD as Deep Agents Adapter

    U->>UI: 打开 Project
    UI->>SDK: getProject(project_id)
    SDK->>DB: 读取 Project、Conversation 列表
    SDK-->>UI: 左侧文件树 + 会话列表
    U->>UI: 点击某 Conversation
    UI->>SDK: getConversation(conversation_id)
    SDK->>DB: 读取 Message、Run、Approval、Artifact
    SDK-->>UI: 立即展示历史，不调用模型
    U->>UI: 继续提问
    UI->>SDK: sendMessage(...)
    SDK->>DB: 读取 RuntimeBinding(thread_id) 和 Project
    SDK->>AD: 新建本轮 runtime，携带原 thread_id
    AD-->>SDK: LangGraph 从 checkpoint 恢复后继续
```

再次打开并不把旧 graph 常驻内存。每次 Run 依据当前 Project 和配置重新构建 adapter；同一个 `thread_id` 让 LangGraph 接上历史状态。若目录已移动/丢失，UI 显示 Project 缺失，禁止新 Run，允许用户重新定位路径后继续。

## 10. 首个 App Demo

### 10.1 UI 结构

```text
┌────────────────────┬─────────────────────────────────────────────────┐
│ Project             │ Conversation                                    │
│ [打开文件夹]        │ 标题                         [模型] [取消 Run] │
│ HydroAgent/         │ ─────────────────────────────────────────────── │
│ ├─ backend/         │ 用户消息                                          │
│ ├─ docs/            │ Agent 文本、工具过程、审批卡、Diff、结果          │
│ └─ ...              │                                                   │
│                     │                                                   │
│ Conversations       │ ─────────────────────────────────────────────── │
│ + 新建聊天          │ [输入任务...                              ] [发送]│
│ - 修复登录页        │                                                   │
│ - 解释架构          │                                                   │
└────────────────────┴─────────────────────────────────────────────────┘
```

必须有：

1. Project 打开器：打开目录后才展示“新建聊天”。
2. 左侧文件树：只浏览当前 Project；文件点击可预览文本，v0 不做完整 IDE。
3. 会话列表：仅当前 Project，会话标题、最近更新时间、运行状态。
4. 中央 Transcript：用户/Agent 消息、可折叠工具事件、错误、审批卡和 Artifact 链接。
5. Composer：当前 Run 运行时禁用发送；提供取消按钮。
6. 最小设置：一个模型 Profile 选择器。API key 和高级 endpoint 在单独设置页，默认不出现在会话页。

不做：多 Project 混合会话、连接器目录、Persona 选择、自动化、多人协作、Tauri 打包。这里的“全量 MCP 面板”是初始 Demo 的范围限制；当前 `v0.2.1` 已交付 Settings → MCP 的 Server 管理闭环和 Tauri 开发壳，但仍不包含可分发 Tauri 打包。Demo 先以 localhost Web UI 交付。

### 10.2 最小 API

| API | 行为 |
| --- | --- |
| `POST /projects/open` | 规范化目录，返回已有或新建 Project |
| `GET /projects/{id}` | Project 元信息、目录树根、会话摘要 |
| `GET /projects/{id}/tree` | 受范围限制的懒加载文件树 |
| `POST /projects/{id}/conversations` | 创建 Conversation + RuntimeBinding |
| `GET /conversations/{id}` | 消息、Run 摘要、审批、Artifact |
| `POST /conversations/{id}/messages` | 原子创建 user Message + Run，开始执行 |
| `GET /runs/{id}/events` | SSE；支持从事件序号重连 |
| `POST /approvals/{id}/decision` | 批准/拒绝，恢复或结束 Run |
| `POST /runs/{id}/cancel` | 请求终止当前 Run |

前端只消费这些 API 和 SSE，不读取数据库文件。

## 11. Demo 验收场景

| 编号 | 场景 | 可验收结果 |
| --- | --- | --- |
| D1 | 打开目录并新建聊天 | 会话在该 Project 下创建，数据库有 Project、Conversation、RuntimeBinding，未调用模型 |
| D2 | 发送普通问题 | UI 流式显示，Run/Message/Event 均被持久化；首轮没有文件/shell/MCP 工具 schema |
| D3 | 请求分析项目 | 激活 coding-workspace，允许读取；左侧树可浏览，工具事件可展开 |
| D4 | 请求修改文件 | 显示 Diff 审批；拒绝后磁盘无变化，批准后文件变化与 Artifact 被记录 |
| D5 | 重启本地服务 | 可打开同一 Project、立即看到旧会话与过程；继续提问使用相同 `thread_id` |
| D6 | Project 目录丢失 | 会话历史仍可读；新 Run 被拒绝并提示重新定位，不会对其他目录执行 |
| D7 | Run 中断 | 已输出文本与事件保留；Run 显示 interrupted/failed，不伪装为完成 |

## 12. 实施顺序与本轮设计决策

> 本节保留最初的 v0 分阶段设计背景。当前实现已完成阶段 1 的数据/会话闭环、阶段 2 的项目工具与审批链路、Skill M2 扩展机制、MCP M3 基础版与 M4 内置 Web Access 基础闭环；后续执行顺序以 [能力扩展研发指南](HydroAgent-能力扩展研发指南.md) 为准。

### 阶段 1：SDK 数据与只读会话闭环

- 实现 Project、Conversation、RuntimeBinding、Message、Run、Event 的 SQLite migration 与 repository。
- 实现单 Project、单 Conversation、单模型、普通问答的 Deep Agents adapter。
- 实现 create/open/send/stream/reopen API。
- 不接文件、shell、Skill、MCP、Approval。

### 阶段 2：Project coding 与审批

- 接入 `coding-workspace` Capability、文件树和受控 backend。
- 实现 Approval、Artifact、Diff 及 interrupt/resume。
- 验证目录范围、拒绝写入和恢复语义。

### 阶段 3：懒加载与 MCP

- 实现 capability registry/resolver。
- 首先用一个 MCP 验证“Skill 激活后才连接和注入 schema”。
- 记录 capability snapshot，保证旧 Run 可解释。

本设计已确定的决策：

1. v0 强制 Conversation 属于 Project；日常无目录任务以后通过“个人工作区 Project”统一处理。
2. v0 一条 Conversation 对应一个 Deep Agents `thread_id`。
3. `Message` 是产品聊天记录；`Run` 是完整 Agent 工作；模型调用只是 Run 内的实现细节。
4. SDK 自己保存 UI/审计数据；LangGraph checkpoint 仅用于运行状态恢复。
5. 首个 Demo 以工作区和会话为第一入口，而不是 Settings/Connector/Persona。
6. Deep Agents 只作为第一个 adapter，SDK 公共模型不得依赖 Deep Agents 类型。

## 13. 评审后才进入实现的开放问题

1. Project 路径被移动后，是让用户手动“重新定位”，还是允许基于 Git remote/目录指纹自动建议新位置？v0 建议仅手动重新定位。
2. 用户在 Run 中继续发消息，是严格等待、排队，还是将其作为 steering 注入？v0 建议严格等待或取消，避免首次实现同时承担并发状态语义。
3. Assistant 流式 Message 是每 token 落库还是采用 250-500ms 批量持久化？建议短周期批量，结束或暂停时强制 flush。
4. Project 级模型设置是否允许覆盖全局默认？建议允许，但 UI 只显示当前实际模型，不展示完整 provider 复杂度。
5. v0 是否把命令执行与文件写入都设置为审批？建议是；后续再增加受限的低风险自动允许策略。
