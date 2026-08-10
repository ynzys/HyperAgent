# HyperAgent Foundation 与 HyperDesktop 协同设计

> 状态说明（2026-07-29）：本文描述目标架构，不是当前物理存储实现。当前 `model_profiles`、`model_catalog` 与 `context_settings` 仍和业务表共处 `foundation.sqlite3`；主题存于 WebView `localStorage`。当前事实与迁移边界见 [当前实现与持久化边界](HyperAgent-当前实现与持久化边界.md)。

> 状态：设计提案，S0-S2 切片（存储骨架 / 项目与会话 / 真实聊天）已实现；S3-S6 待实施。当前工程布局为 `backend/` + `frontend/` 单体，尚未拆分为 `sdk/` + `apps/`。  
> 目标：让 **HyperDesktop** 成为 Foundation SDK 的第一个真实消费者，并以它的真实用户路径决定 SDK 的最小、稳定边界。

## 1. 本次决策

采用“**Foundation 先立边界、HyperDesktop 同步开发**”的路线，而不是先单独造一个假想的通用平台，也不是把 HyperDesktop 的代码直接固化为 SDK。

这里的 Foundation 是面向自定义 AI 程序的本机应用基础：它管理项目、会话、消息、运行、审批、产物和运行时适配；HyperDesktop 则是一个本机优先的个人通用 Agent 产品，负责产品体验、模型设置、能力目录和个人化策略。

两者的关系应满足三条不可退让的规则：

1. HyperDesktop 只能使用 Foundation 的公开接口，不能直接读写 Foundation SQLite，也不能直接调用 `create_deep_agent()`。
2. Foundation 不含“个人助手”“研究模式”“工作区”等产品语义，也不预设编码是默认能力。
3. 每一项新能力都先完成 HyperDesktop 的一条真实用户路径；只有属于跨 App 的稳定合同或正确性不变量，才下沉到 Foundation。

这使 HyperDesktop 既是第一个产品，也是 SDK 的验收器；以后新的专业应用不需要复制会话、持久化或运行管理，也不会继承 HyperDesktop 的界面和工作流。

## 2. 名词与责任层次

| 名词 | 是什么 | 不是什么 |
| --- | --- | --- |
| **Foundation** | 无头 SDK、内置持久化内核、统一运行/事件/审批合同，以及可复用 transport/UI primitives | DeepAgents 的替代品、SaaS 平台、插件市场 |
| **DeepAgents adapter** | 将 Foundation 的运行合同翻译为 DeepAgents / LangGraph 调用的可选实现 | Foundation 的公开业务模型 |
| **HyperDesktop** | 第一方本机优先的个人通用 Agent：模型设置、会话界面、能力选择、个人工作流 | SDK 的特权宿主 |
| **Capability** | 一次运行可解析出的、带版本与权限声明的能力集合；可由 Skill、MCP、工具或子 Agent 组成 | “把所有 Skill/MCP 常驻进每个会话” |
| **Runtime session** | Foundation 内部维护的“某个 Thread 在某个 runtime 配置下的恢复绑定” | 用户可见的 Thread 或 LangGraph 原始 `thread_id` |

DeepAgents 的实际职责仍是 graph 执行、middleware、backend、checkpoint、stream、interrupt 和 subagent。它的 `SkillsMiddleware` 负责“元数据先行、按需读取 `SKILL.md`”的渐进披露，但不会自动挂载 MCP、权限或新的 Agent；`create_deep_agent()` 返回的也是运行图，而不是产品会话服务。有关源码依据见 [DeepAgents 技术与能力图](DeepAgents-技术与能力图.md)。

## 3. 总体拓扑与依赖方向

```mermaid
flowchart TB
    UI["HyperDesktop Web / Tauri UI"]
    PS["HyperDesktop App Server<br/>产品路由、模型设置、个人能力策略"]
    API["Foundation API / SSE adapter<br/>通用 Project / Thread / Run contract"]
    CORE["Foundation Core<br/>数据、事务、事件、审批、产物、锁"]
    RT["DeepAgents Runtime Adapter<br/>Graph / checkpoint / stream 映射"]
    DA["DeepAgents + LangGraph"]
    DATA["Foundation-owned storage<br/>foundation.sqlite3 + checkpoints.sqlite3 + artifacts"]
    APPDATA["HyperDesktop-owned storage<br/>设置、UI 偏好、个人领域数据"]

    UI --> PS
    PS --> API
    API --> CORE
    PS --> APPDATA
    CORE --> DATA
    CORE --> RT
    RT --> DA
```

依赖只能从上往下：

```text
HyperDesktop  -> Foundation public API / contracts -> Runtime adapter -> DeepAgents
```

Foundation Core 不依赖 HyperDesktop，DeepAgents adapter 不依赖 HyperDesktop UI。HyperDesktop 若要加入自己的能力、设置或领域数据，只能通过组合、实现接口和传入配置完成，不能反向侵入 Core。

第一版不需要把 Foundation 做成独立常驻服务。它可以嵌入 HyperDesktop 的本机后端进程；`foundation-api` 只是把同一套公开 Core 合同映射为 HTTP/SSE，未来别的桌面壳或 Web UI 可以复用。

## 4. 数据隔离：SDK 拥有自己的目录，而不是使用 `app_id`

每个基于 SDK 的 App 在自己的标准应用数据根下，显式提供一个专属 `storage_dir`。Foundation 完全拥有这个目录；App 不在其中写文件，也不接触其中数据库。

```text
<HyperDesktop data root>/
├─ app/                              # HyperDesktop 自己管理
│  ├─ app.sqlite3                    # 可选：个人领域数据、UI 偏好
│  └─ settings/                      # App 配置（不含 Foundation 内部文件）
│
└─ hyperagent/                       # 传给 Foundation.open(storage_dir=...)
   ├─ foundation.sqlite3             # Foundation 的规范业务数据
   ├─ runtime/
   │  └─ langgraph.sqlite3           # DeepAgents / LangGraph checkpoint
   ├─ artifacts/                     # Foundation 管理的可见产物
   ├─ backups/                       # SDK backup() 生成
   ├─ tmp/
   └─ locks/
      └─ writer.lock
```

初始化形态保持简单：

```python
foundation = await Foundation.open(
    storage_dir=hyperdesktop_data_root / "hyperagent",
)
```

因此 v1 **不引入 `app_id`、应用注册中心或逻辑 namespace**。同一台机器上的两个 App 不会混淆，因为它们传入的是不同物理目录；一个 App 的多个窗口则通过同一个本机后端访问同一 Foundation 实例。

Foundation 仅保留自己的 schema/migration metadata。若目标目录内存在未知文件，SDK 应报错或要求显式处理，不能静默接管、删除或与 App 数据混合。

### 4.1 存储与并发边界

- v1 规定：同一个 `storage_dir` 同时只能有一个读写宿主进程。`Foundation.open(mode="read_write")` 获取 OS 级写锁；另一个进程只能以只读方式打开或收到 `StorageInUse`。
- SQLite 使用 WAL、foreign keys、busy timeout，但这些只提升正常访问的可靠性，不能把多个 agent runtime 写同一个 checkpoint 当作并发模型。
- 进程内再按 Foundation `thread_id` 加锁：同一 Thread 同时只能有一个 active Run。
- 浏览器/Tauri WebView 不直接打开任何 SQLite；它们只调用 HyperDesktop 的本机 API。
- 多进程同时运行同一个数据目录，只有在将来有明确需求时才升级为 Foundation 自己的 local broker/service，而不是一开始设计共享宿主。

### 4.2 凭证、迁移、备份与删除

- 模型 API key、MCP OAuth token 等由 HyperDesktop 提供的 `SecretProvider` 或系统凭证库持有；Foundation SQLite 默认不保存明文密钥。
- Foundation 负责自己的顺序迁移和 schema 版本。迁移脚本随 SDK 发布，不写进用户数据目录。
- `langgraph.sqlite3` 的表结构由 LangGraph saver 管理，Foundation 不手写其迁移；上游或状态 schema 不兼容时，保留旧 checkpoint 并创建新的 RuntimeSession。
- `backup()` 应在 SDK 取得写锁后使用 SQLite backup API 生成两个数据库快照，再复制 artifacts 并写入 manifest；App 不直接复制正在使用的数据库文件。
- `archive` 与 `purge` 分开：归档只隐藏；物理删除必须终止运行、删除规范数据和 artifacts，并作为可恢复清理作业处理跨 DB/文件系统失败。

## 5. Foundation 的规范数据模型

```mermaid
erDiagram
    PROJECT ||--o{ THREAD : contains
    THREAD ||--o{ MESSAGE : has
    THREAD ||--o{ RUN : executes
    RUN }o--|| MESSAGE : input
    RUN ||--o{ RUN_EVENT : records
    RUN ||--o{ APPROVAL : waits_for
    RUN ||--o{ ARTIFACT : produces
    RUN ||--o{ CAPABILITY_SNAPSHOT : uses
    THREAD ||--o{ RUNTIME_SESSION : binds

    PROJECT {
      uuid id
      string title
      datetime created_at
      datetime updated_at
      boolean archived
    }
    THREAD {
      uuid id
      uuid project_id
      string title
      int version
      datetime last_activity_at
    }
    MESSAGE {
      uuid id
      uuid thread_id
      int ordinal
      string role
      json content_json
    }
    RUN {
      uuid id
      uuid thread_id
      uuid input_message_id
      uuid runtime_session_id
      string status
    }
```

Foundation v1 管理下列实体及其迁移、事务和生命周期：

| 实体 | 基本职责 | 关键边界 |
| --- | --- | --- |
| `Project` | 通用组织容器 | 不是代码仓库、工作区或某个产品的“知识库” |
| `Thread` | 用户可见的会话对象 | 不等同于 LangGraph `thread_id` |
| `Message` | 用户可见的规范消息，使用结构化 content blocks | 附件仅引用 `artifact_id`，不把大文件放进 JSON |
| `Run` | 一次 Agent 执行尝试，关联输入消息和最终结果 | 不是单纯的流连接 |
| `RunEvent` | 对 UI 回放、审计和恢复有意义的有序事件 | 不把每个 token delta 都永久写入 SQLite |
| `Approval` | 通用等待、批准、拒绝、过期状态机 | “何时需要审批”的产品策略可由 App/adapter 配置 |
| `Artifact` | 文件、报告、引用或生成物的元数据和受控相对路径 | payload 由 Foundation 的 `artifacts/` 持有 |
| `CapabilitySnapshot` | 本次 Run 实际使用的 profile/skill/MCP/tool 的脱敏快照 | 不保存密钥或完整大工具输出 |
| `RuntimeSession` | Thread 与某种 adapter/checkpoint 的内部绑定 | 不向 App 暴露 checkpoint 表或内部 key |

建议 ID 使用 UUIDv7；`messages` 通过 `(thread_id, ordinal)` 获得稳定显示顺序。

### 5.1 运行态与业务态必须分离

```text
Foundation business database
  = Project / Thread / Message / Run / Approval / Artifact

LangGraph checkpoint database
  = graph state / interrupt / resume point / runtime-private message state
```

不能从 checkpoint 反推产品消息列表：checkpoint 是运行状态 blob，消息可能需要从 delta writes 重放，且状态 schema/adapter 可以变化。Foundation 规范消息才是 UI、导出和未来 runtime 迁移的唯一业务事实。

Foundation `Thread` 通过内部 `RuntimeSession` 映射到 `checkpoint_thread_key`。切换模型、Profile、状态 schema 或 adapter 时可以新建 RuntimeSession，同时保留同一 Thread 的规范历史；因此 API 永远不应把 LangGraph 的配置对象或 `thread_id` 泄漏给 App。

## 6. 最小公开合同

Foundation 的主路径必须是一个原子操作：提交用户输入时，同时创建 User Message 与 `pending` Run，不能让 App 先手写消息、再尝试启动运行。

```python
project = await foundation.projects.create(title="个人")
thread = await foundation.threads.create(project_id=project.id, title="新会话")

run = await foundation.runs.submit(
    thread_id=thread.id,
    input=MessageInput.text("帮我分析这个问题"),
    runtime=resolved_runtime,
)

async for event in foundation.runs.events(run.id):
    render(event)

await foundation.approvals.resolve(
    approval_id=approval.id,
    decision="approve",  # or "reject"
)
```

Core 的公开面应围绕实体服务和运行服务，而不是数据库连接：

| 服务 | 核心操作 |
| --- | --- |
| `projects` | create / list / rename / archive |
| `threads` | create / list / title / history / archive |
| `messages` | list / import / draft；普通对话仍优先走 `runs.submit` |
| `runs` | submit / events / cancel / resume / retry |
| `approvals` | list pending / resolve / expire |
| `artifacts` | register / open / export |
| `diagnostics` | storage health / schema version / non-secret runtime summary |

### 6.1 Run 状态与事件

建议最小状态机为：

```text
pending -> running -> awaiting_approval -> running -> succeeded
                    |                       |
                    v                       v
                 cancelled                failed

running / awaiting_approval -- process crash --> interrupted (recoverable)
```

标准 `RunEvent` 至少覆盖：

- `run.started`、`run.status_changed`、`run.completed`、`run.failed`、`run.cancelled`；
- `assistant.delta`（仅为实时传输，可不持久化）与 `assistant.finalized`（持久化为 Assistant Message）；
- `tool.started`、`tool.completed`、`tool.failed`；
- `approval.requested`、`approval.resolved`；
- `artifact.created`；
- `runtime.warning` 与经过脱敏的错误摘要。

事件带 `run_id`、单调 `sequence`、时间戳、种类和结构化 payload。UI 只消费这一标准合同：在线时渲染 delta，重开时用最终消息和已持久化的关键事件重建时间线，而不依赖 LangChain/LangGraph 的原始对象。

### 6.2 RuntimeAdapter 合同

Foundation 只依赖一个运行时端口；DeepAgents 是首个实现，而不是写死在 Core 中。

```text
Foundation RunService
  -> RuntimeAdapter.start(run_context, emit_event)
  -> RuntimeAdapter.resume(run_context, approval_decision, emit_event)
  -> RuntimeAdapter.cancel(run_context)
```

Adapter 接收的 `run_context` 包含规范消息、已解析能力、脱敏模型引用、审批策略和内部 RuntimeSession；它把底层 stream、tool call、interrupt、产物和错误翻译为 Foundation `RunEvent`。成功时由 Foundation 原子提交最终 Assistant Message、Artifact 元数据、完成事件和 Run 状态。

进程崩溃时 checkpoint 可能已经写入、而 Foundation Run 尚未完成。启动恢复时必须将遗留 `running` Run 标记为 `interrupted/recoverable`，让用户选择 resume 或 retry，绝不能把它伪装成成功。

## 7. DeepAgents adapter 的明确职责

`runtime-deepagents-py` 内部负责：

1. 基于已解析的 `ResolvedCapabilitySet` 创建或复用合适的 graph；
2. 将 Foundation `RuntimeSession` 的私有 `checkpoint_thread_key` 配置给 LangGraph checkpointer；
3. 把 DeepAgents stream 和 HITL interrupt 规范化为 `RunEvent` 与 `Approval`；
4. 将批准/拒绝重新映射为 graph resume，处理 cancel 与恢复；
5. 记录实际暴露的工具、Skill、MCP、Profile 版本，供 Foundation 写入 `CapabilitySnapshot`。

普通聊天必须使用显式的 `BaseChat` runtime profile：不创建本机 shell backend，并在模型调用前排除所有工具 schema（包括内置 filesystem 和 `task`）。不能只靠“不传 `tools=`”实现裸聊天，因为 DeepAgents 的 `create_deep_agent()` 默认带文件工具，`tools=` 只是追加工具。

同样，不能把 `SkillsMiddleware` 当成能力热插拔器。它只把 Skill metadata 和路径放进 prompt/state，完整 `SKILL.md` 再由模型通过文件工具读取；Skill → MCP → tool → 权限 → subagent 的装配应在 Foundation Run 边界完成，由 adapter 根据 `ResolvedCapabilitySet` 构建。

## 8. Skill、MCP 与 Agent 的能力模型

Foundation v1 不做插件市场、万能 MCP 注册中心或 OAuth 平台，但要先固定一个足够小的能力合同：

```text
CapabilityRef
CapabilityDescriptor
CapabilityResolver
ResolvedCapabilitySet
CapabilitySnapshot
```

| 内容 | 所属 |
| --- | --- |
| 能力引用、版本、通用权限声明、Run snapshot 数据结构 | Foundation contracts |
| 根据用户、项目、任务和产品策略决定“本次可用什么” | HyperDesktop 的 `CapabilityResolver` 实现 |
| Skill source、MCP 连接、工具转换、DeepAgents subagent 编译 | HyperDesktop capability provider + DeepAgents adapter |
| 每次 Run 实际启用的脱敏集合与工具清单 | Foundation 持久化 `CapabilitySnapshot` |

能力的最小工作流如下：

```mermaid
sequenceDiagram
    participant U as User
    participant P as HyperDesktop
    participant F as Foundation
    participant R as DeepAgents Adapter
    participant M as Skill/MCP/Agent provider

    U->>P: 发送任务或选择模式
    P->>P: 解析产品策略与能力候选
    P->>F: submit(thread, resolved capability set)
    F->>F: 写入 Message、Run、CapabilitySnapshot
    F->>R: start(run context)
    R->>M: 仅装配本次所需 Skill/MCP/tools
    R-->>F: 标准事件 / 审批 / 产物
    F-->>P: SSE RunEvent
```

核心规则是：**能力在 Run 边界装配，而不是试图在同一个已运行 graph 内无限热插拔。** 普通聊天、研究、文档和以后可选的编码，都可以拥有不同的 `ResolvedCapabilitySet` 与 RuntimeSession。这样既能做懒加载，也能让每次运行可复现、可审计。

## 9. 第一个 App：HyperDesktop

### 9.1 产品定位

HyperDesktop 是本机优先的个人通用 Agent。浏览器或后续 Tauri 只作为 UI；本机 Python 后端、会话、文件和凭证留在用户机器上，模型请求发送到用户配置的远程 API 或将来的本地模型。

它不是“缩小版 Coding Agent”。第一阶段默认是普通聊天和个人任务协作；编码、工作区、shell、Git、复杂 MCP 都是以后按需启用的 Capability，而不是启动时必须携带的能力。

### 9.2 HyperDesktop 拥有的事情

| HyperDesktop 负责 | 原因 |
| --- | --- |
| 导航、主题、文案、首次引导、项目命名/删除确认 | 是产品体验，不是跨 App 不变量 |
| 模型设置、`apiUrl`、模型名和 SecretProvider | 个人产品的选择与凭证 UX |
| 个人能力目录、默认 Profile、是否展示“研究模式” | 是产品策略 |
| 对一个项目附加的“个人工作区”“收藏”“知识库”等语义 | 不同专业 App 会有不同含义 |
| FastAPI 组合根、App 专属 routes、React/Tauri 页面 | 是宿主与产品交互 |
| 本机网络/文件操作何时提示用户 | 是个人产品的审批策略 |

HyperDesktop 不拥有 Foundation schema、迁移、artifact 路径、checkpoint 表、Run 状态机或通用事件协议。

### 9.3 第一条完整用户路径

```text
首次启动
  -> 用户在 HyperDesktop 配置模型
  -> HyperDesktop 打开自己的 <data>/hyperagent/ 目录
  -> 创建或打开“个人” Project
  -> 新建 / 继续 Thread
  -> 发送普通消息
  -> Foundation 原子创建 Message + Run
  -> BaseChat DeepAgents adapter 流式执行
  -> UI 显示文本与 Run 状态
  -> Foundation 持久化最终 Assistant Message 与关键事件
  -> 刷新 / 重启后恢复 Project、Thread、Message、Run
```

这个路径先不需要文件、shell、MCP 或编码能力；它验证的是 SDK 最难替代、也最容易被后来应用重复造错的部分：持久化、运行状态、流式事件和恢复。

### 9.4 第一个按需能力：内置 `web.research`

基础聊天和 S3/S4 的运行回放、审批链路稳定后，HyperDesktop 用产品内置的 `web.research` 验证 Capability 模型。用户看到的是“联网研究”能力，不需要理解 MCP、transport、server config 或 OAuth；MCP 只是未来可选的 provider 类型，不是第一版用户可见的能力形态。

```text
用户明确选择联网研究，或任务被 HyperDesktop 解析为研究
  -> HyperDesktop resolver 返回内置 web.research capability
  -> Foundation 保存本次 CapabilitySnapshot
  -> adapter 读取研究 Skill / 指令，并仅暴露内置 web.search / web.open 等最小工具
  -> 如果底层实现使用 MCP，也由内置 provider 封装，不暴露给第一版 UI
  -> UI 显示“本次启用了联网研究能力”
  -> 如策略要求网络访问确认，则产生 Approval
  -> 结束后保留来源、结果、Artifact、关键工具事件与决策
```

验收重点不是接入很多 MCP，而是证明即使未来配置 20 个 Skill、10 个 MCP，普通聊天实际传给模型的 tools/skills 仍是最小集合。`web.research` 先作为内置能力跑通产品体验、权限、事件和回放；MCP provider 在后续小切片里验证“第三方能力来源”。编码能力留在此后，作为另一个独立 Capability 进入，不反过来塑造 SDK 的默认模型。

## 10. 初始工程布局：`sdk/` 与 `apps/` 两个顶级工作区

从工程落盘角度，当前目录下应明确分为两个顶级工作区：

- `sdk/`：唯一存放可复用 Foundation 代码、公开合同、adapter、通用 transport/UI 的工程；
- `apps/`：唯一存放具体产品的工程；第一个产品是 `apps/hyperdesktop/`。

这样“SDK 是什么、产品是什么”在目录、依赖、测试和将来的发布上都一目了然。初期仍可在同一 workspace 同步开发，不急于拆成多个 Git 仓库或发布多个 PyPI/npm 包；`sdk/` 内的子目录是 SDK 的内部包边界，不是与 `apps/` 并列的产品工程。

```text
HyperAgent/
├─ sdk/                           # 可独立构建、测试、版本化的 SDK 工程
│  ├─ foundation-py/             # entities、SQLite、migrations、RunService、contracts ports
│  ├─ runtime-deepagents-py/     # DeepAgents / LangGraph adapter
│  ├─ contracts/                 # JSON Schema / TypeScript 的公开 DTO 与 RunEvent
│  ├─ foundation-api/            # 通用 FastAPI + SSE mapping（可嵌入 App）
│  └─ ui-react/                  # 无业务语义的 React primitives
│
├─ apps/                          # 具体产品工程
│  └─ hyperdesktop/
│     ├─ server/                 # 组合 Foundation、adapter、HyperDesktop settings/routes
│     ├─ web/                    # HyperDesktop 产品页面与状态管理
│     ├─ capabilities/           # base-chat / web-research 等第一方能力
│     └─ composition.py          # 唯一的组装点
│
└─ docs/
```

> 2026-08-05 更新：`deepagents/` 上游源码已从仓库根目录移走（备份在 `C:\workspace\develop\gitStudy\deepagents-source-backup\`）。当前 deepagents 通过 `pip install "deepagents>=0.6.12,<0.7"` 作为外部依赖引入；`runtime.py` 直接 `from deepagents import create_deep_agent`，不再需要本地源码或 `sys.path` 操作。

依赖方向在工程层同样固定为 `apps/* -> sdk/* -> DeepAgents`。`apps/hyperdesktop` 可以通过 workspace/editable dependency 使用 SDK 的公开包，但不能从 `sdk/` 私有模块直接取实现。

`ui-react` 只提取已被 HyperDesktop 真实验证、没有产品语义的组件，例如 `ThreadList`、`MessageList`、`Composer`、`RunTimeline`、`ApprovalCard`、`ArtifactPanel`。个人首页、模型设置页、能力目录和产品路由留在 HyperDesktop。若一个组件尚未形成稳定的受控输入/输出，先放在 App，不要提前做“UI 组件库”。

## 11. 共同开发的垂直切片

每个切片都必须同时有 Foundation 交付、HyperDesktop 消费代码和验证；禁止只完成 SDK 空接口，或只在 App 内绕开 SDK 把功能做出来。

| 切片 | Foundation / adapter 交付 | HyperDesktop 交付 | 退出条件 |
| --- | --- | --- | --- |
| **S0：存储骨架** | `Foundation.open(storage_dir)`、目录约束、迁移、写锁、诊断 | 解析 HyperDesktop data root；仅传入 `hyperagent/` | App 数据与 SDK 数据互不读取；重复打开同目录的写入者被拒绝 |
| **S1：项目与会话** | Project / Thread / Message CRUD、结构化消息、恢复 | 项目/会话列表、创建会话、消息历史 | 重启后标题、顺序、内容正确；App 无 SQLite 直连 |
| **S2：真实聊天** | Run 状态机、标准事件、FakeRuntimeAdapter 测试实现 | 模型设置、本机 FastAPI/SSE、聊天页 | 一次真实模型对话能流式显示并落为 Message + Run；普通 chat 无文件/shell/MCP/tool |
| **S3：运行回放** | RunEvent、Artifact、失败/取消/崩溃恢复 | RunTimeline、错误和工具状态显示 | UI 不读取 raw LangGraph event，也能回放已完成 Run |
| **S4：审批** | Approval 状态机、resume/reject/cancel 合同 | ApprovalCard、确认交互 | 刷新后审批仍存在；拒绝不执行副作用 |
| **S5：按需能力** | capability contracts、snapshot 持久化、provider 边界 | 内置 `web.research`；MCP provider 作为后续扩展验证 | 普通聊天没有研究工具；研究 Run 的能力、工具事件和决定可追溯；MCP 不作为第一版用户可见入口 |
| **S6：提取与第二消费者检查** | 固化已证明稳定的 API/UI | 将重复组件移入 package；设计一个文档 Agent 消费样例 | 第二类 App 能只依赖公开接口完成纸面或最小 smoke 设计 |

S0–S2 是第一个可用里程碑；S4–S5 才证明 Foundation 不是只有聊天壳的封装。

每个切片的 Definition of Done：

1. HyperDesktop 只导入 Foundation public modules，不使用私有实现；
2. Foundation 核心逻辑先通过 `FakeRuntimeAdapter` 覆盖持久化、stream、失败、取消和审批；
3. DeepAgents 只在 adapter 集成测试中验证，不让 Core 测试依赖真实模型；
4. 对真实模型至少做一次本机 smoke，记录实际 tools/skills，不只检查配置是否存在；
5. 新增的 App 需求都在表格中明确标注“下沉 SDK”或“保留 HyperDesktop”的原因。

## 12. 下沉规则：什么属于 SDK，什么留在 App

| 判断 | 去向 | 例子 |
| --- | --- | --- |
| 是数据正确性、迁移、恢复或跨 App 一致性不变量 | 立即进 Foundation | Message 顺序、Run 状态、审批恢复、artifact 存储 |
| 是 runtime 专有的 graph/checkpoint/tool 细节 | 进 adapter，不进入 Core API | `CompiledStateGraph`、LangGraph config、tool call ID |
| 有稳定的无业务语义输入/输出，且 HyperDesktop 已真实使用 | 候选 Foundation API/UI | RunTimeline、ApprovalCard、SSE event mapping |
| 依赖产品命名、默认策略、版式、个人设置或领域语义 | 留在 HyperDesktop | “研究模式”、模型设置页、个人项目、工作区 |
| 只出现一次且尚未证明可泛化 | 先留在 HyperDesktop | 某个专用 MCP 的 onboarding、特定资料库流程 |

有两类例外不需要等待第二个 App 才下沉：用户已经明确要求的 Project/Thread/Message/Run/Approval/Artifact 内核，以及为保证迁移、隔离、恢复而必需的内部机制。

反过来，v1 不暴露可替换 `StorageBackend`。SDK 已被要求管理自己的数据库；对 App 暴露的只有 `storage_dir` 和稳定服务 API。存储引擎抽象只会在出现真实的第二种持久化需求后再评估。

## 13. 明确不做

- `app_id`、多租户、账号体系、云同步、共享 host；
- 插件市场、第三方 Skill 安装信任链、完整 MCP OAuth 平台；
- 通用工作流编排器、可视化 Agent Builder；
- 默认编码工作区、Git、shell、Docker sandbox；
- 一开始把每个逻辑模块发布成独立 SDK；
- 完整桌面打包、跨平台安装和企业运维；
- 让 UI 或 App 绕开 Foundation 直接使用 DeepAgents。

这些不是否定未来扩展，而是保护第一阶段的关键验证：**应用可否在不重复实现持久化与运行管理的前提下，快速做出自己的 Agent 产品。**

## 14. 第一阶段验收清单

- [ ] `Foundation.open(storage_dir)` 是 SDK 持久化的唯一入口；App 不了解任何 Foundation 表。
- [ ] 删除或迁移 `app/` 数据不影响 Foundation 的项目和会话，反之亦然。
- [ ] HyperDesktop 不导入 Foundation 私有模块，也不直接调用 DeepAgents。
- [ ] Project、Thread、Message、Run、Approval、Artifact 在刷新与后端重启后正确恢复。
- [ ] 普通聊天的实际 tool 清单没有文件、shell、MCP、研究或编码工具。
- [ ] 研究 Run 仅装配研究能力所需工具，并持久化 CapabilitySnapshot、关键事件和审批决定。
- [ ] 可以用 FakeRuntimeAdapter 完整测试 Core；用 DeepAgents adapter 验证 checkpoint/resume 映射。
- [ ] 至少有一个第二类应用（例如文档 Agent）的最小消费者设计能只用公开 API 表达出来。

完成这些后，再决定是否进入编码能力、更多 MCP、桌面打包或第二个专业 App；届时的扩展将建立在已经通过真实 HyperDesktop 使用验证的 Foundation 之上。
