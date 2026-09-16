# DeepAgents 技术与能力图

> 源码快照：`langchain-ai/deepagents`，提交 `efa86c5`（当前 `main` 快照）。
> **2026-08-05 更新**：deepagents 本地源码已从 `HydroAgent/deepagents/` 移走，备份在 `C:\workspace\develop\gitStudy\deepagents-source-backup\`。本文档中 `../deepagents/` 开头的内部链接指向该备份目录；若备份被清理，请以 PyPI 版本或上游仓库源码为准。
>
> 图谱依据：本地源码回读 + GitNexus 索引（28,333 个节点、91,606 条关系、1,525 个功能簇、300 条流程）。GitNexus 为导航工具；涉及能力边界的结论均以对应源码为准。索引跳过了 3 个大于 512KB 的生成/供应文件。
>
> 目的：建立 DeepAgents 的技术分层、能力归属和扩展边界，特别区分"核心 SDK 已提供""Deep Agents Code 产品层提供""应用 SDK 仍需要自行提供"。

## 1. 一页结论

DeepAgents 不是一个完整的用户应用平台，而是构建在 LangChain 与 LangGraph 上的 **opinionated agent harness**。

- **DeepAgents Core**：负责把模型、工具、文件/沙箱 backend、Skills、子 Agent、上下文管理和审批中断组合成一个可运行的 LangGraph agent。
- **LangChain / LangGraph**：分别承担 agent loop，以及状态、流式输出、checkpoint、interrupt/resume 等运行时能力。
- **Deep Agents Code (`dcode`)**：是在 Core 之上做出的完整终端编码 Agent 产品；它另外实现了 MCP、会话浏览、Textual UI、模型设置、沙箱和审批策略。
- **应用层仍是空白**：Core 没有通用的 `Project / Thread / Message / Run / Artifact / Approval` 数据模型、API 服务、通用 UI 组件、MCP 注册中心或能力动态装配控制平面。

因此，正确的理解不是“DeepAgents 缺少 Agent 能力”，而是：**它提供了运行内核，但没有提供面向自定义 AI 应用的产品层与控制层。**

## 2. 技术分层总图

```mermaid
flowchart TB
    APP["应用 / 自定义 Agent 产品"]
    APP --> ADAPTER["应用 Runtime Adapter"]
    APP --> DOMAIN["项目、会话、消息、运行、审批等产品模型"]

    ADAPTER --> CORE["DeepAgents Core\ncreate_deep_agent"]
    CORE --> LC["LangChain\ncreate_agent 与 middleware"]
    LC --> LG["LangGraph\nstate、stream、checkpoint、interrupt"]

    APP --> INPUTS["模型、工具、Skill 来源、backend、权限、子 Agent"]
    INPUTS --> CORE

    CORE --> BUILTIN["DeepAgents 内核能力\n文件工具、Skills、子 Agent、记忆、摘要、HITL"]
    APP --> EXTERNAL["外部能力\nMCP 工具、数据库、浏览器、沙箱、领域系统"]
    EXTERNAL --> INPUTS
```

### 责任划分

| 层 | 责任 | 不负责什么 |
| --- | --- | --- |
| LangGraph | 图执行、状态、checkpoint、流式事件、interrupt/resume | DeepAgents 风格的工具/提示词组合；产品业务模型 |
| LangChain | 模型 + 工具 + middleware 的 agent loop | DeepAgents 的默认深度任务策略；产品 API/UI |
| DeepAgents Core | 默认 middleware、backend、Skill、子 Agent、摘要、记忆、HITL 组合 | 项目/会话 CRUD、MCP registry、前端组件、统一安全治理 |
| `deepagents-code` | 编码 Agent 的 TUI、会话、MCP、沙箱、审批与模型配置 | 通用、框架无关的应用 SDK |
| 自定义应用 SDK | 产品数据模型、能力路由、权限策略、API、UI 和领域集成 | 重造 agent graph runtime |

## 3. 核心运行时装配图

核心公共入口是 [`libs/deepagents/deepagents/graph.py`](../deepagents/libs/deepagents/deepagents/graph.py) 中的 `create_deep_agent()`；它返回的是一个 LangGraph `CompiledStateGraph`，而非 HTTP 服务或应用对象。

```mermaid
flowchart LR
    A["调用方配置\nmodel / tools / skills / backend"]
    A --> B["create_deep_agent"]
    B --> C["解析模型与 Harness Profile"]
    C --> D["选择 backend\n默认 StateBackend"]
    D --> E["组装主 Agent 与子 Agent middleware"]
    E --> F["LangChain create_agent"]
    F --> G["LangGraph CompiledStateGraph"]
    G --> H["invoke / stream / checkpoint / interrupt-resume"]
```

主 Agent 的 middleware 装配顺序可概括为：

```text
Skills（可选）
→ Filesystem（核心脚手架）
→ 同步 Subagents（存在时）
→ Summarization
→ PatchToolCalls
→ Async Subagents（可选）
→ 调用方 middleware
→ Profile middleware / prompt cache
→ Memory（可选）
→ Human-in-the-loop（可选）
→ Tool exclusion（Profile）
```

其中 `FilesystemMiddleware` 与 `SubAgentMiddleware` 是受保护的核心脚手架：Profile 不能把它们静默排除。默认还会带一个 general-purpose 同步子 Agent；只有显式关闭它且不提供同步子 Agent 时，才不会暴露 `task` 委派工具。

## 4. Core SDK 能力图

| 能力域 | 核心入口 / 模块 | 已提供能力 | 关键边界 |
| --- | --- | --- | --- |
| Agent 构建 | `graph.py:create_deep_agent` | 组合模型、工具、middleware、结构化输出、state schema、checkpointer、store | 返回 graph，不提供应用服务、项目或消息模型 |
| 模型与 Profile | `_models.py`、`profiles/` | `provider:model` 或 `BaseChatModel`；provider/harness profile 可调整 prompt、middleware 和工具描述 | 生产应用应显式传入模型；隐式默认模型已进入弃用路径 |
| 调用方工具 | `tools=` | 接受 LangChain `BaseTool`、callable 或 tool dict | Core 只消费“已经准备好的工具”，不负责工具目录、授权或生命周期 |
| 文件工具 | `middleware/filesystem.py` + HydroAgent runtime | `ls`、`read_file`、`write_file`、`edit_file`、`delete_file`、`glob`、`grep`；大结果可写回 backend 并以引用返回 | `delete_file` 是 HydroAgent 在 deepagents 0.6.x 上补充的项目根单文件删除工具；默认 `StateBackend` 没有真实 shell |
| Shell 执行 | `SandboxBackendProtocol`、`LocalShellBackend`、sandbox backends | 支持 `execute`，但仅在 backend 实现 shell 时暴露 | `LocalShellBackend` 是宿主机无隔离执行；虚拟根目录不约束 shell 命令 |
| Skills | `middleware/skills.py` | 按 Agent Skills 风格扫描 `SKILL.md`；向模型注入元数据与路径，全文由模型按需 `read_file` | 仅是指令/资源的渐进披露，不会自动加载 MCP、工具、权限或新 Agent |
| 同步子 Agent | `middleware/subagents.py` | Declarative `SubAgent` 或调用方提供的 `CompiledSubAgent`，通过 `task` 工具委派 | 不是 Agent registry 或生命周期平台；预编译子 Agent 不自动继承主 Agent middleware/state |
| 异步远程子 Agent | `middleware/async_subagents.py` | 基于 `graph_id` 的后台任务，支持启动、查询、更新、取消与列举 | 属于远端/部署 Agent 协作；不等同于本地动态 Agent 插件系统 |
| 上下文管理 | `summarization.py`、`PatchToolCallsMiddleware` | 摘要、长工具输出处理、消息修补 | 不是知识库、用户画像或业务记忆服务 |
| Memory | `middleware/memory.py` | 从 backend 文件来源把 memory 注入 system prompt | 是文件式记忆，不是通用向量记忆/用户资料服务 |
| 审批 / HITL | `_fs_interrupt.py`、`interrupt_on` | 将工具或内置文件权限的 `interrupt` 转成 LangChain HITL | 恢复依赖外部 checkpointer 与 `thread_id`；不统一覆盖 MCP、自定义工具、网络或 shell |
| State / Persistence | `DeepAgentState`、`backends/state.py`、`store.py` | Delta 消息 reducer；线程内 StateBackend；跨线程 StoreBackend；按路径路由的 CompositeBackend | 不是 `Project / Thread / Message / Run` 业务数据库或 CRUD API |
| 真实文件 / 路由 | `filesystem.py`、`composite.py` | 真实磁盘 backend、State/Store/Filesystem 混合路由 | 真实文件 backend 直接读写磁盘；隔离和 namespace 均由调用方负责 |

## 5. 五个容易混淆的机制

### 5.1 Skill：渐进披露，不是能力热插拔

```mermaid
flowchart LR
    S["Skill sources"] --> M["扫描每个 SKILL.md\n读取 YAML frontmatter"]
    M --> STATE["skills_metadata 写入 agent state"]
    STATE --> PROMPT["system prompt 仅展示\n名称、描述、路径"]
    PROMPT --> MODEL["模型判断任务匹配"]
    MODEL --> READ["read_file 读取完整 SKILL.md\n及辅助文件"]
```

- 后面的 skill source 会覆盖前面同名 Skill。
- `skills_metadata` 已在 state 中时不会再次扫描，因此它是“每个会话/检查点一次”的发现机制。
- `allowed_tools` 当前属于 frontmatter metadata，不是权限执行器。
- 若需要 `Skill → MCP → 工具 → 权限 → Agent Profile` 的按需装配，必须在应用层增加 capability registry、resolver 与 runtime manager。

### 5.2 MCP：Core 只接收工具，连接管理在产品层

```mermaid
flowchart LR
    CONFIG["MCP 配置、凭证、信任策略"] --> GATEWAY["应用 MCP Gateway / Adapter"]
    GATEWAY --> TOOLS["已授权的 LangChain tools"]
    TOOLS --> CORE["create_deep_agent(tools=...)"]
```

Core SDK 没有 MCP client、server registry、OAuth、工具发现、连接缓存或懒连接管理。`deepagents-code` 的 [`mcp_tools.py`](../deepagents/libs/code/deepagents_code/mcp_tools.py) 实现了相对成熟的产品方案：配置发现/合并、stdio 与远端 transport、环境变量插值、allow/deny filter、项目 trust、OAuth、懒建 session、重连和 UI 信息展示。

这部分可以作为未来通用 MCP adapter 的设计参考，但不应误认为是 Core 的稳定通用 API。

### 5.3 子 Agent：任务委派，不是 Agent 市场

| 类型 | 运行方式 | 继承关系 | 适用理解 |
| --- | --- | --- | --- |
| `SubAgent` | DeepAgents 编译为同步 `task` 工具后的 runnable | 默认可继承父 Agent 的模型、工具、权限与中断配置，子项可覆盖 | 针对任务的临时委派 |
| `CompiledSubAgent` | 调用方提供已编译 graph | 不自动注入主 Agent middleware、state schema 或审批 | 复用一个外部已定义 Agent |
| `AsyncSubAgent` | 通过 `graph_id` 访问远端后台 Agent | 远端自己拥有配置、状态与 HITL | 异步、部署型协作 |

应用层若需要“Agent Profile 列表、版本、权限、按项目选择、运行审计”，仍需自己建立 registry 与运行时解析器。

### 5.4 会话、状态与持久化：运行态不等于产品会话

```text
LangGraph checkpointer
  = graph state、消息、interrupt、恢复点

DeepAgents backend / store
  = agent 文件、memory、跨线程资源的存储路由

应用数据库
  = Project、Thread、Message、Run、Artifact、Approval、用户与权限
```

`DeepAgentState` 的 Delta reducer 解决的是长线程 checkpoint 体积增长，不会自动给应用提供消息列表、归档、标题、运行记录或多用户隔离。

### 5.5 权限与隔离：HITL 不等于 sandbox

- `FilesystemPermission` 只在 DeepAgents 内置 filesystem 工具层执行，规则按声明顺序 first-match-wins。
- 它不自动保护调用方工具、MCP 工具、网络操作、直接 backend 调用或任意 shell 命令。
- `interrupt` 是“等待人类确认”的交互机制；可靠的隔离仍必须由 OS、容器或远程 sandbox backend 提供。
- 本地 `LocalShellBackend` 可在宿主机执行命令，不应被当作安全 sandbox。

## 6. Deep Agents Code：完整产品参考，而非 Core SDK

`libs/code` 的 `deepagents-code`（命令为 `dcode`）是一个预制终端编码 Agent。它证明了 DeepAgents 可支撑复杂产品，但它的默认假设是“用户正在一个代码工作区中使用终端”。

```mermaid
flowchart LR
    CLI["dcode CLI"] --> UI["Textual UI 或 headless renderer"]
    UI --> CLIENT["RemoteAgent\nHTTP + SSE"]
    CLIENT --> SERVER["临时 langgraph dev 子进程"]
    SERVER --> FACTORY["server_graph.make_graph"]
    FACTORY --> CLIAGENT["create_cli_agent"]
    CLIAGENT --> CORE["DeepAgents Core"]
```

### DCode 已实现的产品能力

| 能力 | 实现概念 | 是否可直接当通用 SDK |
| --- | --- | --- |
| 终端 UI | Textual 聊天、Diff、审批、线程/模型/Agent/MCP 选择器 | 否；与终端、编码工具、slash command 和 widget 强耦合 |
| 流式运行 | `RemoteAgent` 将 LangGraph HTTP + SSE 还原成消息、工具、interrupt 流 | 可借鉴并抽取为 framework-agnostic stream adapter |
| 会话 | SQLite checkpoint + `sessions.py` 反推线程、首消息、消息数和 cwd | 可借鉴运行态恢复，不宜作为产品数据模型 |
| MCP | 发现、合并、信任、OAuth、session manager、懒连与重连 | 很好的参考/可抽取候选，但当前绑定 dcode 配置与 UI |
| Skills/插件 | built-in、插件、用户、项目目录的 source precedence；marketplace 与 trust | 可借鉴优先级/安装设计，不能替代应用 capability resolver |
| 审批 | Manual / Auto / YOLO、interrupt/resume、fail-closed 状态读取 | 策略思想可复用；具体工具分类和终端 UX 是编码产品判断 |
| 沙箱 | 本地 backend 与多家远端 sandbox provider 选择、复用与 bootstrap | 可做 backend adapter；不是默认统一安全模型 |

### DCode 的产品专属假设

以下内容不应原样带入通用 Agent SDK：当前工作目录/Git/包管理器检测、shell 与文件 Diff、终端 slash command、项目 `AGENTS.md` 自动发现、Textual widget、编码 rubric、CLI 模型认证 UI、编码工作流的工具审批分类。

## 7. 相邻包与扩展生态图

```mermaid
flowchart TB
    CORE["DeepAgents Core"]
    CODE["deepagents-code\n终端编码产品"] --> CORE
    ACP["deepagents-acp\nIDE 协议适配器"] --> CORE
    CLI["deepagents-cli\nManaged deployment CLI"] --> CORE
    TALON["deepagents-talon\n实验性本机 host"] --> CORE
    PARTNERS["partners\n可选 sandbox / middleware"] --> CORE
    EVALS["evals\n评测与基准"] -. "开发质量保障" .-> CORE
    EXAMPLES["examples\n参考模式"] -. "演示" .-> CORE
```

| 包 / 目录 | 定位 | 能力 | 不应误解为 |
| --- | --- | --- | --- |
| `libs/deepagents` | Core SDK | graph harness、middleware、backend、profile、子 Agent | 完整桌面/网页平台 |
| `libs/code` | `dcode` 终端编码产品 | TUI、MCP、会话、模型、审批、沙箱、插件 | 通用应用 SDK |
| `libs/acp` | ACP 编辑器协议桥 | 将 compiled graph 映射给支持 ACP 的 IDE，如 Zed | MCP registry 或通用会话层；其自由形式 interrupt 也受 ACP 表达能力限制 |
| `libs/cli` | Managed Deep Agents / LangGraph Platform 部署工具 | 项目 scaffold、agent 定义、托管 MCP/server 注册、部署 | 本机 agent runtime 或 UI 框架 |
| `libs/talon` | 实验性长期运行 host | channel、cron、MCP、异步子 Agent、媒体与 observability | 耐久的通用 Project/Thread/Message 平台 |
| `libs/partners` | 可选集成包 | Daytona、Modal、Runloop、Vercel 等 sandbox，及 QuickJS 等 middleware | 安装 Core 后自动可用的能力 |
| `libs/evals` | 开发/评测基础设施 | trajectory、LLM 评测、Harbor/TerminalBench 基准 | 用户运行时能力 |
| `examples` | 用例与模式参考 | research、MCP、content、text-to-SQL、async subagent 等 | 稳定框架 API |

## 8. 能力矩阵：已有、可借鉴、仍需补齐

图例：`✅` Core 直接提供；`◐` 可通过配置/外围产品获得；`⛔` 需要应用 SDK 自行实现。

| 目标能力 | Core | DCode / 外围 | 应用 SDK 仍需承担 |
| --- | --- | --- | --- |
| Agent loop、工具调用、stream、checkpoint | ✅ | ◐ 产品化使用 | API 封装与业务运行管理 |
| 自定义模型与工具 | ✅ | ◐ 丰富 provider UI | provider 配置、密钥管理、产品级模型选择 |
| 文件、搜索、shell | ◐ 取决于 backend | ✅ 编码场景组装 | 资源范围、危险命令与统一策略 |
| Skills 的 metadata-first 加载 | ✅ | ✅ 多来源 precedence | Skill registry、安装、激活策略、依赖/权限声明 |
| MCP 工具接入 | ◐ 仅消费传入 tools | ✅ DCode 产品实现 | 通用 registry、凭证、信任、按会话连接与工具筛选 |
| 同步/远程子 Agent | ✅ | ✅ 编码工作流包装 | Agent Profile registry、生命周期、审计与路由 |
| 人工审批 | ◐ HITL primitive | ✅ 终端审批 UX | 统一 approval policy、审计、非终端 UI |
| 会话恢复 | ◐ 依赖 LangGraph checkpointer | ✅ checkpoint 视图 | Project/Thread/Message/Run/Artifact 规范模型 |
| 通用 UI 组件 | ⛔ | ◐ Textual TUI 参考 | Web/Desktop UI 组件与状态管理 |
| 本机/远端 transport | ⛔ | ◐ `RemoteAgent` 参考 | runtime adapter 协议与服务生命周期 |
| 安全隔离 | ◐ backend/permissions primitive | ◐ sandbox 选择与 HITL | 安全策略、工具/MCP/网络权限、租户与密钥隔离 |
| 部署与运维 | ⛔ | ◐ Managed CLI、Talon | 应用部署、监控、升级与数据迁移 |

## 9. 对“基础 Agent App SDK”的直接启示

这张图不等于实现计划，但它明确了一个合理边界：如果要做面向自定义 AI 程序的基础 SDK，应围绕以下层次补齐，而不要重写 DeepAgents 的 graph/middleware runtime。

```text
应用 SDK 负责
  Project / Thread / Message / Run / Artifact / Approval
  Agent Profile、Skill Registry、MCP Registry
  capability resolver（按任务、项目、权限装配最小能力集）
  In-process / LangGraph server runtime adapter
  framework-agnostic event contract
  React / Tauri 等 UI primitives

DeepAgents 负责
  graph 执行、middleware、backend、checkpoint、stream、interrupt、subagent
```

其中最值得从 `deepagents-code` 借鉴而非照搬的部分是：`RemoteAgent` 的流式适配、MCP session/config/trust 分层、server 生命周期管理、审批 fail-closed 思路、Skill source precedence，以及 SQLite checkpoint bridge。

## 10. 源码导航图

建议按下列顺序阅读，逐步从内核走向产品层：

1. [`openwiki/architecture/overview.md`](../deepagents/openwiki/architecture/overview.md)：仓库与运行时总览。
2. [`libs/deepagents/deepagents/graph.py`](../deepagents/libs/deepagents/deepagents/graph.py)：`create_deep_agent` 的真实装配逻辑。
3. [`libs/deepagents/deepagents/middleware/`](../deepagents/libs/deepagents/deepagents/middleware/)：Skills、Filesystem、Subagents、Memory、Permissions、Summarization。
4. [`libs/deepagents/deepagents/backends/`](../deepagents/libs/deepagents/deepagents/backends/)：State、Store、Filesystem、Composite、Shell/Sandbox 的能力与安全边界。
5. [`libs/code/ARCHITECTURE.md`](../deepagents/libs/code/ARCHITECTURE.md)：DCode 产品的客户端/服务端拓扑。
6. [`libs/code/deepagents_code/mcp_tools.py`](../deepagents/libs/code/deepagents_code/mcp_tools.py)：MCP 产品层实现。
7. [`libs/code/deepagents_code/sessions.py`](../deepagents/libs/code/deepagents_code/sessions.py)：checkpoint 与线程视图。
8. [`libs/acp/README.md`](../deepagents/libs/acp/README.md)、[`libs/talon/README.md`](../deepagents/libs/talon/README.md)：协议适配与长期运行 host 的边界。

## 11. 后续维护规则

- 每次基于上游行为做设计判断前，先确认 `deepagents` 当前提交和 GitNexus 索引是否仍一致。
- 不把 `examples/`、`deepagents-code` 或 `deepagents-cli` 的产品行为自动归因给 Core SDK。
- 不把 Skill 的“全文按需读取”误写成 MCP/工具/Agent 的动态热插拔。
- 不把 HITL、文件权限或 shell allow-list 误写成完整 sandbox 安全边界。
- 任何通用应用层设计都应把 LangGraph runtime state 与业务 `Project / Thread / Message / Run` 数据分离。
