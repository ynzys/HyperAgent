# HydroAgent：个人版 Agent 初步目标与方案

> 状态（`v0.2.44`，2026-09-21；UI 统一提交 `1ba6c0db`）：BaseChat 会话、原生工具挂载与审批链路、Skill M2、MCP M3 基础版、M4 内置 Web Access/Web Research 基础闭环、全局 UI 统一、自动升级第一阶段和 M5a Agent Profile/Subagent 基础闭环均已完成。M2 已交付目录发现、全局/项目安装、Settings 管理和 Run 按需加载；M3 已交付受信任 Server 管理、按需装配、审批、取消清理与 Timeline 溯源，并完成真实 stdio 用户手测及 stdio / Streamable HTTP 自动化验证；M4 以显式 `builtin:web-access`、`builtin:web-research` 提供搜索、打开和 Tavily 深度研究，同时支持官方 Tavily MCP 作为独立备用通道。M5a 已交付内置 `industry-intelligence` Agent、AgentSettings、本地/Git 安装、直接运行、委派多选和显式 `@agent` 委派；终态 Run 的旧助手正文压缩为 `assistant.segment` 保留。通用 Capability Registry、MCP OAuth、可回放深度审计、版本化 Skill 运行时和 M5b 自定义 Tool 仍属后续架构阶段。
> 目标：构建运行在个人电脑上的通用 Agent，并将编码作为可按需启用的核心能力，而不是将产品做成仅面向企业代码仓库的编码 Agent。
>
> 注：工具权限管理的实际实现路线与本文 §3 最初规划的 Skill 懒加载不同——当前采用 `Controlled access` / `Full access` PermissionPolicy 预设 + Deep Agents 原生工具直接挂载方式。Skill M2 与 MCP M3 已在此基础上落地，后续能力边界见 [能力扩展研发指南](HydroAgent-能力扩展研发指南.md)。
## 1. 产品定位与边界

HydroAgent 是一个**本机优先的个人 Agent**：用户通过浏览器（后续可封装为桌面窗口）与它交互，Agent 在本机管理会话、技能、MCP 和指定工作区，并按需调用用户配置的大模型 API。

首期不以企业编码 Agent 为目标，因此不引入以下复杂度：

- 多租户、组织权限和团队管理；
- GitHub App、OAuth 或自动创建 Pull Request；
- 云端托管、LangSmith 运行时、企业级审计；
- 默认启用的多 Agent 编排和大量常驻 MCP 工具；
- 一开始就做桌面打包或移动端。

模型推理可以使用远程 API，也可以以后替换为本地模型；这不改变“Agent 运行、文件操作、会话和凭证保留在本机”的原则。

## 2. 核心体验

用户可以创建或恢复一个会话，在需要编码时选择本地工作区：

```text
新建会话
  -> 提出普通问题：保持轻量上下文
  -> 提出“修改这个项目的登录页”
  -> 选择本地工作区
  -> 激活 coding-workspace Skill
  -> 允许 Agent 读取项目、分析并展示改动 Diff
  -> 用户确认后才写入文件或执行高风险命令
  -> 关闭/刷新页面后仍可继续该会话
```

编码能力是一个 Skill / Agent Profile，而不是所有会话都携带的默认人格、工具和系统提示词。

## 3. 关键设计原则

> 注：§3.2 的 Skill 目录发现与按需加载已由 M2 落地；§3.3 的 MCP 管理、发现和按需装配基础已由 M3 落地。工具权限管理采用 PermissionPolicy 预设 + Deep Agents 原生工具挂载，详见 [能力扩展研发指南](HydroAgent-能力扩展研发指南.md)。

### 3.1 轻量启动上下文

启动时只向模型提供：

- 简短系统提示词；
- 最近对话与压缩摘要；
- `discover_capabilities`（检索能力）；
- `activate_skill`（激活能力）。

Skill 的完整 `SKILL.md`、文件系统/终端工具、MCP 工具 schema 和长工具输出不得在普通对话中常驻。

### 3.2 Skill 按需加载

Skill 注册表只保存名称、简短说明、标签、所需 MCP/工具组等元数据。例如：

```json
[
  { "id": "coding-workspace", "description": "分析、修改和测试本地项目" },
  { "id": "web-research", "description": "检索和归纳网页资料" },
  { "id": "caxa-design", "description": "调用 CAXA 设计工具" }
]
```

仅当用户任务命中某个 Skill 后，运行时才加载该 Skill 的说明、权限与工具。任务完成或切换时，不将这些内容继续作为后续普通对话的常驻上下文。

### 3.3 MCP 按需连接

MCP 是工具协议，不等同于上下文管理。M3 已实现 MCP Gateway 基础：

1. 用户在 Composer 中显式选择受信任的 MCP Server；
2. 仅在对应 Run 启动时连接该服务并获取工具；
3. 只将本轮所需的工具 schema 绑定给模型；
4. 工具输出和加载事实写入 Run 事件，不把大输出完整保留在提示词中。

Skill 声明 MCP 依赖、按任务自动匹配能力和产品级工具组筛选仍属于后续 Capability Registry；当前 M3 不把已配置的 Server 自动注入普通聊天。

首次激活新能力可以多一个检索/加载回合，以换取更低的常驻 token 成本和更少的误调用。

### 3.4 本机权限与可见性

- 只能操作用户显式选择的工作区；
- 读取可默认允许，写文件、执行命令、网络调用和发布操作需要确认；
- UI 必须显示工具调用、命令输出、文件 Diff 与审批状态；
- API Key 只保存在本机后端，不发送给浏览器前端。

## 4. 初版技术方案

```text
React Web UI (localhost)
  |-- 会话、流式回复、工作区、Diff、审批、设置
  |  HTTP + SSE / WebSocket
  v
Python FastAPI (localhost)
  |-- 模型适配 / Agent 运行时 / 权限控制
  |-- Skill Registry + Lazy Loader
  |-- MCP Gateway
  |-- SQLite 会话与摘要
  v
Deep Agents + LangGraph
  |-- 工作区文件、终端、Git 与受控工具
  v
用户配置的模型 API 或本地模型
```

### 后端

- **Python**：Deep Agents 与 LangGraph 的 Python 生态作为 Agent 内核；
- **FastAPI**：提供本机 API、流式响应、会话和配置管理；
- **SQLite**：首期保存会话、摘要、设置、运行记录与授权状态；
- **模型适配**：用 `langchain-openai` 的 `ChatOpenAI` 显式传入 `model`、`api_key`、`base_url`，以支持 OpenAI 兼容 API；非兼容 API 后续接入对应 LangChain Adapter 或 LiteLLM Proxy；
- **工作区执行**：只针对指定目录启用文件系统、终端和 Git 工具；先本机受控执行，后续需要时再增加 Docker 沙箱。

### 前端

- **React + Vite + TypeScript**：先作为本机 Web UI；
- **Tailwind + shadcn/ui**：快速实现一致的个人工具界面；
- 后续如需 Windows 桌面版，使用 **Tauri** 将 React UI 与本机 Python 服务封装，不重写 Agent 核心。

### 首版页面

1. 聊天页：会话列表、流式回复、上下文/Skill 状态；
2. 工作区页：选择项目目录、浏览改动；
3. 审批弹窗：文件写入、终端、网络与发布操作；
4. 设置页：模型名、`apiUrl`、API Key、启用的 Skill/MCP。

## 5. 推荐代码结构

```text
HydroAgent/
├─ backend/
│  ├─ app/
│  │  ├─ api.py                 # FastAPI：会话、流式聊天、配置
│  │  ├─ agent_runtime.py       # Deep Agents 封装
│  │  ├─ model_factory.py       # apiUrl / API Key / model -> ChatOpenAI
│  │  ├─ session_store.py       # SQLite 会话与摘要
│  │  ├─ skills/
│  │  │  ├─ registry.py         # Skill 元数据与检索
│  │  │  └─ runtime.py          # 按需加载 SKILL.md
│  │  ├─ mcp/
│  │  │  └─ gateway.py          # MCP 按需连接、筛选工具
│  │  └─ workspace/
│  │     └─ permissions.py      # 文件/终端/网络审批
│  └─ skills/
│     └─ coding-workspace/
│        ├─ manifest.json
│        └─ SKILL.md
├─ frontend/
│  └─ ...                       # React + Vite
├─ data/
│  └─ agent.db                  # 本机生成，不提交密钥
└─ docs/
```

## 6. MVP 实施顺序与验收

> 注：以下阶段最初以 Skill Registry / MCP Gateway 路线规划。实际第一阶段实现了 PermissionPolicy 预设 + Deep Agents 原生工具挂载 + 审批链路，详见 [能力扩展研发指南](HydroAgent-能力扩展研发指南.md)。后续 Skill/MCP 按需加载将在此基础上叠加。

### 阶段 0：模型与会话技术验证（已完成）

- 使用一个用户配置的 OpenAI 兼容 `apiUrl` 启动 Agent；
- 支持两轮以上连续对话；
- 使用 SQLite 按 `thread_id` 恢复会话；
- 记录每轮实际注入的上下文和工具清单。

**验收：** 刷新/重启后可恢复会话；未进入编码任务时不存在文件、终端或 MCP 工具 schema。


### 阶段 0+：工具权限管理与原生工具挂载（已完成，`v0.2.0` 收口）

- PermissionPolicy 持久化到 Project，Run 启动时快照冻结；
- 两档预设：Controlled access / Full access；历史 Chat only 与 Project full access 配置会收敛为 Controlled access，不扩大原有权限；
- Deep Agents 原生文件工具和 `execute`/`task` 的 deny/interrupt/allow 决策；
- `LocalShellBackend` 作为两档预设的执行环境；
- 原生 interrupt → Approval → resume 完整审批链路；
- Composer 菜单与 Settings 双入口权限管理 UI。

**验收：** 默认 Controlled access 下每次原生工具、命令、子 Agent 与 MCP 调用都需审批；Full access 下工具自动执行。


### 阶段 1：Skill M2 基础体系（已完成）

- 按标准目录发现全局与项目 Skill，支持外部复制后自动识别；
- 从本地目录或 Git URL 安装，支持资源目录、Git ref 和仓库内子目录；
- Settings 提供 Skill 的增删改查、来源展示、Git 重新安装和目录打开；
- Run 按需加载 Skill，记录 `skill_sources.v1` 清单/hash 与 `skill.loaded` 事件；Skill 资源读取独立于项目文件权限，脚本执行仍遵循 Run 的通用权限策略。

**验收：** Global/Project 作用域、安装/编辑/删除/刷新和 Run 加载闭环通过；目录边界、Git 凭据脱敏、`.git` 排除、并发替换和前端项目切换竞态均有回归覆盖。

### 阶段 2：MCP 能力集成（M3，已完成）

- 在 Settings 管理全局/项目 MCP Server，支持 `stdio`、`sse`、`streamable_http`；
- 支持标准 `mcpServers` 导入、外部配置发现、启用/禁用、信任、工具枚举和按需加载；
- 复用官方 MCP SDK 与 `langchain-mcp-adapters`，将已选择 Server 的工具传给 Deep Agents；
- 普通聊天不连接 MCP；Run 记录实际服务器、工具、传输、权限和调用事件。

**验收：** 已通过真实 stdio 与 Streamable HTTP loopback 验证握手、枚举、调用、批准/拒绝、取消、刷新和 session/子进程清理；已完成真实 stdio MCP 的配置、安装、选择与工具调用用户手测。完整可回放审计快照（MCP-P1-02）后置，不阻塞 M3 基础版。

### 当前缺口与问题处理

- M2 与 M3 的功能闭环已完成。暂时无法稳定复现的问题不降级为“已修复”，也不反向阻塞已验证的阶段；应保留触发条件、日志、模型/Server 配置和最小复现，待可复现后进入单独缺陷处理。
- 已明确的后续项不是当前功能缺陷：MCP-P1-02 的脱敏配置指纹、工具 schema hash、resolver version 与权限摘要；MCP OAuth、Prompt/Resource 执行桥、MCP 市场和远程安装。
- Web Access/Web Research 基础闭环已收口；仅处理必要的兼容性、配置和安全修复。仅在真实多轮 MCP 使用显示出连接成本或有状态会话需求后，再启动 Conversation 级热运行时改造。

### 阶段 3：内置 Web Access 与 Web Research（M4，基础闭环已完成）

- 用户显式选择 `builtin:web-access`，以内部 `web_search` / `web_open` 提供搜索、阅读和引用来源的产品体验；
- 用户显式选择 `builtin:web-research`，以内部 Tavily adapter 提供一次深度研究报告；官方 Tavily MCP 可通过 M3 通用 MCP 作为独立备用通道；
- 未启用时普通聊天不联网，启用后能解释实际 Provider、来源摘要和工具事件；
- 内置 Research Run 注入禁止使用其他工具辅助访问或验证公开网络的提示；不自动在内置工具与 MCP 之间回退或合并结果；
- 不扩展通用浏览器自动化、登录、表单提交或发布操作。

### 阶段 4：Agent Profile / Subagent 专家能力（M5a，已完成）

- 用户可按标准创建或从本地目录/Git 安装 `AGENT.md`；
- HydroAgent 发现并解析 Agent Profile，支持发行、全局和项目来源；
- 支持直接运行、主 Agent 通过 `task` 自动委派，以及 delegate 模式中的显式 `@agent` 指定；
- Agent 可以组合现有内置工具、已信任 MCP、Skill 和目录脚本；
- 主 Agent 与 Subagent 分别计算工具集合，不能扩大父 Run 权限；
- 首个内置 Agent 为只读 `industry-intelligence`，用于多轮 Web 工具循环和结构化报告。

**验收：** 用户可以直接运行 `industry-intelligence`，允许主 Agent 委派它，或在 delegate 模式中显式 `@industry-intelligence`；普通聊天不加载 Agent；缺失依赖、权限拒绝、取消和失败均有明确结果。

### 阶段 5：Agent Tool 插件与分发（M5b，后续）

- 支持 Agent 静态注册自定义 Tool schema 和实现；
- 增加插件代码信任、签名、隔离、生命周期和版本管理；
- 将发行 Agent、市场 Agent 和用户 Agent 纳入统一安装与升级机制；
- coding-workspace Agent 作为后置领域 Agent 实现。

**验收：** 自定义 Tool 仍经过独立信任、权限、审批和取消边界；市场/发行更新不覆盖用户修改。

### 阶段 6：MCP Gateway 扩展

- 在 M3 的单机 MCP 管理基础上，再扩展 OAuth、更多远程 Server、复杂工具组和更高层能力解析；
- 只绑定任务必要工具，并记录调用。

**验收：** 即使配置多个 MCP，普通对话首轮上下文仍保持很小；只有用户明确选择的 MCP Server 或对应产品能力才连接/暴露 MCP 工具。

### 阶段 6：个人 UI 与桌面封装（基础与首期分发已完成）

- 聊天、工作区、审批和设置页面，以及 Tauri 开发壳已完成；
- UI 统一基线已完成：字体层级、控件尺寸、圆角、主题开关、同类表单样式和交互反馈统一，并记录在 `AGENTS.md`；工作区模式文案已完成 i18n；
- 浏览器与 Tauri 开发态继续作为日常手测入口；
- 已交付 sidecar、Windows/macOS 安装包、Tauri updater 签名的更新包、发布下载页和自动升级第一阶段；后续再评估跨版本迁移、失败回滚和更广泛的平台验收。

## 7. 当前不做的事项

- Open SWE 式 GitHub App、组织权限、Slack/Linear 触发与自动 PR；
- LangSmith 作为运行时、云沙箱或部署依赖；
- 多 Agent 常驻编排；
- 全量 MCP 工具自动注册；
- 在未验证 Web 本机体验前开发桌面壳。

## 8. 首个验收指标

即使将来配置 20 个 Skill、10 个 MCP，普通聊天首轮仍只发送简短系统提示词、会话必要摘要和两个能力工具；只有进入具体任务（如编码）时，才加载该能力的 Skill、工具和 MCP schema。
