# HyperAgent：个人版 Agent 初步目标与方案

> 状态（`v0.1.6`）：BaseChat 会话、工具权限管理、原生工具挂载与审批链路已完成；Skill M2（目录发现、全局/项目安装、Settings 管理、Run 按需加载）已完成；M3 MCP 已完成初步实现，自动化验证通过，尚未进行用户手测。Web Research 作为其后的第一个产品消费者。通用 Capability Registry、MCP OAuth 与版本化 Skill 运行时仍是后续架构阶段。
> 目标：构建运行在个人电脑上的通用 Agent，并将编码作为可按需启用的核心能力，而不是将产品做成仅面向企业代码仓库的编码 Agent。
>
> 注：工具权限管理的实际实现路线与本文 §3 最初规划的 Skill 懒加载不同——当前采用 PermissionPolicy 预设 + Deep Agents 原生工具直接挂载方式。Skill/MCP 作为后续能力扩展保留，详见 [能力扩展研发指南](HyperAgent-能力扩展研发指南.md)。
## 1. 产品定位与边界

HyperAgent 是一个**本机优先的个人 Agent**：用户通过浏览器（后续可封装为桌面窗口）与它交互，Agent 在本机管理会话、技能、MCP 和指定工作区，并按需调用用户配置的大模型 API。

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

> 注：§3.2 的 Skill 目录发现与按需加载已由 M2 落地；§3.3 的 MCP Gateway 仍属于后续规划。工具权限管理采用 PermissionPolicy 预设 + Deep Agents 原生工具挂载，详见 [能力扩展研发指南](HyperAgent-能力扩展研发指南.md)。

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

MCP 是工具协议，不等同于上下文管理。HyperAgent 需要 MCP Gateway：

1. Skill 声明其需要的 MCP 服务和工具组；
2. 命中 Skill 后才连接该服务并获取相关工具；
3. 只将本轮所需的少量工具 schema 绑定给模型；
4. 工具输出保存到运行记录/文件，不把大输出完整保留在提示词中。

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
HyperAgent/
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

> 注：以下阶段最初以 Skill Registry / MCP Gateway 路线规划。实际第一阶段实现了 PermissionPolicy 预设 + Deep Agents 原生工具挂载 + 审批链路，详见 [能力扩展研发指南](HyperAgent-能力扩展研发指南.md)。后续 Skill/MCP 按需加载将在此基础上叠加。

### 阶段 0：模型与会话技术验证（已完成）

- 使用一个用户配置的 OpenAI 兼容 `apiUrl` 启动 Agent；
- 支持两轮以上连续对话；
- 使用 SQLite 按 `thread_id` 恢复会话；
- 记录每轮实际注入的上下文和工具清单。

**验收：** 刷新/重启后可恢复会话；未进入编码任务时不存在文件、终端或 MCP 工具 schema。


### 阶段 0+：工具权限管理与原生工具挂载（已完成）

- PermissionPolicy 持久化到 Project，Run 启动时快照冻结；
- 四档预设：Chat only / Controlled access / Project full access / Full access；
- Deep Agents 原生文件工具和 `execute`/`task` 的 deny/interrupt/allow 决策；
- `FilesystemBackend` / `LocalShellBackend` 按预设挂载；
- 原生 interrupt → Approval → resume 完整审批链路；
- Composer 菜单与 Settings 双入口权限管理 UI。

**验收：** 默认 Controlled access 下工具需审批；Chat only 下模型不暴露任何工具；Full access 下工具自动执行。


### 阶段 1：Skill M2 基础体系（已完成）

- 按标准目录发现全局与项目 Skill，支持外部复制后自动识别；
- 从本地目录或 Git URL 安装，支持资源目录、Git ref 和仓库内子目录；
- Settings 提供 Skill 的增删改查、来源展示、Git 重新安装和目录打开；
- Run 按需加载 Skill，记录 `skill_sources.v1` 清单/hash 与 `skill.loaded` 事件；Skill 资源读取独立于项目文件权限，脚本执行仍遵循 Run 的通用权限策略。

**验收：** Global/Project 作用域、安装/编辑/删除/刷新和 Run 加载闭环通过；目录边界、Git 凭据脱敏、`.git` 排除、并发替换和前端项目切换竞态均有回归覆盖。

### 阶段 2：MCP 能力集成（M3，初步实现，待用户手测）

- 在 Settings 管理全局/项目 MCP Server，支持 `stdio`、`sse`、`streamable_http`；
- 支持标准 `mcpServers` 导入、外部配置发现、启用/禁用、信任、工具枚举和按需加载；
- 复用官方 MCP SDK 与 `langchain-mcp-adapters`，将已选择 Server 的工具传给 Deep Agents；
- 普通聊天不连接 MCP；Run 记录实际服务器、工具、传输、权限和调用事件。

### 阶段 3：Web Research（M4，第一个 MCP 消费场景）

- 选择受信任的 Web Research MCP，将其工具映射为搜索、阅读和引用来源的产品体验；
- 未启用时普通聊天不联网，启用后能解释实际研究能力和来源摘要；
- 不扩展通用浏览器自动化、登录、表单提交或发布操作。

### 阶段 4：Capability Registry 与版本化 Skill 运行时（后续架构阶段）

- 实现技能元数据、能力检索与激活；
- 至少提供 `coding-workspace` Skill，并将 `web-research` 建立为基于 MCP 的产品能力；
- Skill 内容只在激活后读取。

**验收：** 启动请求不含完整 Skill 正文；切换到编码任务才出现编码工具和指令。

### 阶段 5：MCP Gateway 扩展

- 在 M3 的单机 MCP 管理基础上，再扩展 OAuth、更多远程 Server、复杂工具组和更高层能力解析；
- 只绑定任务必要工具，并记录调用。

**验收：** 即使配置多个 MCP，普通对话首轮上下文仍保持很小；只有用户明确选择的 MCP Server 或对应产品能力才连接/暴露 MCP 工具。

### 阶段 4：个人 UI 与桌面封装

- 完成聊天、工作区、审批和设置四个页面；
- 在浏览器中完成日常使用验证；
- 稳定后再评估 Tauri 打包为 Windows 桌面应用。

## 7. 当前不做的事项

- Open SWE 式 GitHub App、组织权限、Slack/Linear 触发与自动 PR；
- LangSmith 作为运行时、云沙箱或部署依赖；
- 多 Agent 常驻编排；
- 全量 MCP 工具自动注册；
- 在未验证 Web 本机体验前开发桌面壳。

## 8. 首个验收指标

即使将来配置 20 个 Skill、10 个 MCP，普通聊天首轮仍只发送简短系统提示词、会话必要摘要和两个能力工具；只有进入具体任务（如编码）时，才加载该能力的 Skill、工具和 MCP schema。
