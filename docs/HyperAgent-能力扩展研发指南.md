# HyperAgent 能力扩展研发指南

> 状态：当前研发执行基线
>
> 基线提交：`e168ad4`（通用 Agent 能力运行时设计完成，能力代码尚未开始）
>
> 最近更新：2026-08-04

本文是 HyperAgent 后续能力研发的执行指南。它把产品目标、当前实现事实、长期架构设计和近期开发顺序分开，避免长期设计直接变成一次性的大规模重构任务。

## 1. 产品目标

HyperAgent 是一个面向桌面的本机优先 Harness Agent 软件，产品形态类似 Codex App，但编码不是核心能力。它的核心价值是提供一个可恢复、可审计、可按需扩展的通用 Agent 工作台。

聊天是唯一的产品入口。工具、Skill、MCP 和子 Agent 都是在现有 BaseChat 基础上的能力装配，不是四种并行产品模式，也不是另一个“高级 Agent”。

四类能力的职责固定如下：

| 能力 | 职责 | 是否直接执行动作 |
| --- | --- | --- |
| Tool | 读文件、写文件、搜索网页、执行命令等最小动作 | 是，必须经过服务端权限检查 |
| Skill | 任务知识、流程约束和工具依赖声明 | 否，指导 Agent 使用 Tool |
| MCP | 外部 Tool 的发现、连接和传输来源 | 间接，MCP Tool 仍按普通 Tool 管理 |
| Agent | 使用受限能力集合的执行主体 | 是，通过独立 Run 或 child Run 执行 |

## 2. 当前实现评估

### 2.1 已完成并应保持稳定的部分

| 领域 | 当前事实 | 结论 |
| --- | --- | --- |
| Desktop 基础 | Project、Conversation、模型设置、文件树、预览、Tauri 开发壳 | 已匹配目标，继续增量扩展 |
| BaseChat | `RuntimeService` 调度现有 Deep Agents adapter；模型调用前明确移除工具 | 这是正确的默认行为 |
| Run 生命周期 | queued、resolving、running、cancelled、interrupted、失败恢复 | 可作为能力运行的基础 |
| 持久化 | Project、Conversation、Message、Run、Event、Approval、Artifact 表已存在 | 先复用，不提前新建能力数据库 |
| 实时事件 | Event 表和 `/runs/{run_id}/events` SSE 已存在 | 可直接承载工具事件 |
| 历史恢复 | 聊天消息和 Run 可恢复；LangGraph checkpoint 通过内部 binding 继续使用 | 基础达标，完整历史 Run 时间线仍待补齐 |
| 工具 | 当前 Agent 实际工具集合为空 | 能力层尚未开始，下一阶段从这里进入 |
| Skill/MCP/Subagent | 当前没有运行时实现 | 设计存在，代码未落地 |
| SDK/App 解耦 | 只有逻辑所有权边界，仍是单体 FastAPI + 一个业务 SQLite | 当前阶段合理，物理拆分延期 |

事实依据：BaseChat 策略见 `backend/app/runtime.py`，Run 创建见 `backend/app/service.py`，数据库和事件见 `backend/app/store.py`，SSE 入口见 `backend/app/main.py`。详细存储事实以 [当前实现与持久化边界](HyperAgent-当前实现与持久化边界.md) 为准。

### 2.2 当前结论

第一阶段不是“通用 Agent 已完成”，而是“通用 Agent 的会话、运行、持久化和桌面交互地基已完成”。

当前最重要的产品约束是：

1. BaseChat 继续作为唯一聊天入口和默认 Run profile。
2. 普通消息不自动获得文件、Shell、网络、MCP 或子 Agent 权限。
3. 能力只能在 Run 建立时解析和挂载；第一版不支持执行中任意热插拔。
4. 浏览器和前端只能表达用户意图，最终工具 allow-list 和权限由后端决定。

## 3. 对长期设计的审查结论

### 3.1 保留的设计决策

- 保留“一个 HyperAgent，不是两种产品”的模型。
- 保留 Tool / Skill / MCP / Agent 的四层能力分类。
- 保留能力按需加载，普通聊天不加载完整 Skill 或 MCP schema。
- 保留 Deep Agents 作为可替换 Runtime Adapter，而不是 HyperAgent 的公共数据模型。
- 保留服务端权限、Approval、Event、Artifact 和恢复语义。
- 保留 SDK/App 的逻辑所有权边界；先 Facade 和模块边界，后物理拆分。

### 3.2 必须简化的部分

以下内容属于长期目标，不作为当前第一刀：

- 不先实现完整 `CapabilityResolver`、能力 revision 和自动语义规划。
- 不先新增 `run_capability_snapshots` 等专用表；先使用现有 Run 快照字段。
- 不先建立十余个通用 Provider/Contract 类；第一个真实 Tool 验证后再抽象第二个来源。
- 不先做 Skill marketplace、MCP OAuth、外部 Agent Provider 或用户上传代码执行。
- 不先进行 Foundation SDK 与 App 的物理拆库。
- 不在 UI 中增加 `Chat / Workspace` 等并行模式切换。

设计文档中“先做 `web-research`”与后面的“Step 1 Tool Kernel / Step 2 `workspace.read`”存在顺序冲突。本指南选择：先用最小内部只读 Tool 验证挂载、权限和事件，再用非编码的 Research Skill/MCP 验证通用性。

## 4. 目标运行模型

```text
现有 BaseChat Composer
        |
        | 用户意图 / App 策略
        v
Run 级 resolved tool_ids（默认为空）
        |
        v
RuntimeService -> RuntimeAdapter -> Deep Agents
        |
        v
Tool 调用 -> 服务端权限检查 -> Event -> SSE / 历史 / Artifact
```

Skill 只增加知识和依赖声明；MCP 只提供外部 Tool；Agent 只负责受限能力集合的执行。四者最终都必须收敛到同一个 Run 的能力集合和权限策略。

## 5. 第一版数据合同

### 5.1 Run 请求

现有 `POST /conversations/{conversation_id}/messages` 保持兼容，后续只增加可选的能力引用字段。浏览器不得提交 Python import、任意命令、任意 MCP URL 或工具实现。

建议的第一版输入形状：

```json
{
  "content": "请读取 README.md 并总结",
  "tool_ids": ["workspace.read"]
}
```

服务端必须重新校验工具是否存在、是否允许用于当前 Project、是否满足当前用户策略。`tool_ids` 不是授权本身，只是用户意图。

### 5.2 Run 快照

第一版继续使用 `runs.capability_snapshot_json`，只保存脱敏的实际选择：

```json
{
  "schema_version": 1,
  "requested_tools": ["workspace.read"],
  "resolved_tools": ["workspace.read"],
  "skills": [],
  "mcp_servers": [],
  "agent_profile": null,
  "permission_summary": {
    "workspace.read": "allow"
  }
}
```

不保存 API key、MCP token、Skill 正文、完整工具输出或内部 checkpoint 路径。工具集合在 Run 启动时冻结；需要新增能力时，后续再通过 Approval 和安全边界设计 revision。

### 5.3 数据库所有权

当前继续使用 `foundation.sqlite3`：

- 运行事实：Project、Conversation、Message、Run、Event、Approval、Artifact。
- App 配置：模型 Profile、模型目录、上下文设置和后续能力配置。
- Tool 描述：第一阶段使用代码注册表，不建数据库目录表。
- LangGraph checkpoint：仅由 Runtime Adapter 管理，不作为 App 数据模型。

物理拆库必须等真实 Tool、Skill、MCP Provider 和子 Agent 都稳定后再做。

### 5.4 工程级权限与批准范围

`Project.trust_state` 只表达用户已选择并打开该目录，不能等同于 Agent 对该目录或主机的授权。实际权限由项目持久化的 `PermissionPolicy` 决定，并在创建 Run 时冻结到 `runs.permission_policy_json` 和能力快照中；以后修改项目设置只影响新 Run，不追溯改变正在运行或已完成的 Run。

权限判定固定拆为三部分：

| 维度 | 第一版取值 | 说明 |
| --- | --- | --- |
| 动作 | `workspace.read`、`workspace.write`、`shell.execute`、`network.request`、`mcp.invoke` | 每个 Tool 声明自身动作，未知动作默认拒绝 |
| 资源范围 | `project`、`host`、域名 allow-list、MCP server/tool allow-list | `project` 仅限当前 `canonical_path`；范围不匹配先拒绝或请求升级 |
| 决策策略 | `allow`、`approval`、`deny` | 服务端按 `deny > scope 不匹配 > approval > allow` 决策 |

第一版的项目默认策略是“受控访问”：首次请求工程工具权限时由用户确认工程范围；获准后，工程内读取允许，工程内写入、重命名和删除请求批准，工程外路径拒绝，Shell 和 MCP 默认拒绝，网络默认请求批准。读取不应逐文件弹窗，否则工具不可用；审批应发生在首次范围授予、范围扩大和有副作用动作上。

设置页面同时提供全局默认策略和当前工程覆盖。全局默认只影响新工程；实际授权按工程保存。UI 使用权限预设而不是一个含义含混的单一开关：

| 预设 | 文件范围 | 写入 | Shell/网络 |
| --- | --- | --- | --- |
| 受控访问（默认） | 当前工程 | approval | Shell deny；网络 approval |
| 工程内完全访问 | 当前工程 | allow | Shell/network 仍单独配置，默认不随文件权限放开 |
| 完全访问（高风险） | 主机范围 | allow | 可明确开启 Shell/network；必须二次确认 |

每次 ApprovalCard 必须展示动作、实际范围、目标路径/URL/MCP、参数摘要，以及适用时的 diff 或完整命令；其决策选项固定为“仅此一次”“本次 Run”“此工程”“拒绝”。“此工程”更新项目策略，“仅此一次”和“本次 Run”只更新当前 Run 的受控 revision。拒绝、取消或过期都不能执行工具或产生副作用。`secret.read` 始终对模型拒绝，secret 只由 Provider/Backend 使用。

### 5.5 Stage 1 已实现协议（2026-08-04）

首个真实能力包是 `workspace.read`。它不是一个可由浏览器指定实现的任意工具，而是后端 `ToolRegistry` 中唯一的稳定 tool ID；运行时向模型公开的实际函数为 `workspace_list`、`workspace_read_file` 与 `workspace_search`。三者始终固定在当前 Project 的 `canonical_path` 内，只接受相对路径、解析真实路径后再次校验根目录、不读取二进制文件，并限制单文件、目录和搜索结果大小。

发送请求兼容性如下：普通消息仍只提交 `content`，只有用户在 Composer 中显式附加后才额外提交 `tool_ids: ["workspace.read"]`。后端重新解析 tool ID 和 Project 的 `PermissionPolicy`，客户端不能以 tool ID 取得授权。

每个新 Run 都持久化当时的 `permission_policy_json`，并在 `capability_snapshot_json` 中记录 `requested_tools`、`resolved_tools`、`pending_tools` 与无敏感信息的 `permission_summary`。受控策略的读取权限为 `approval` 时，Run 进入 `waiting_approval`，在模型或文件系统尚未接触前创建 Approval 并记录 `approval_required` 事件。批准后才将工具 ID 写入 `resolved_tools` 并记录 `approval_approved`；拒绝会记录 `approval_rejected` 并取消 Run，不执行工具。

当前批准范围的落地语义：

- “仅此一次”和“本次 Run”都只授予当前 Run；第一版只有一个预运行的只读能力包，二者的细粒度差异留待存在单动作审批时再区分。
- “此工程”额外把 Project 的 `workspace_read` 改为 `allow`，只影响之后新建的 Run；已经存在的 Run 继续使用自己的策略快照。
- 工具执行本身会持久化 `tool.started`、`tool.completed` 或 `tool.failed` 事件。普通 BaseChat 与未获批准的 Run 的实际工具集仍为空。

本切片明确未开放 `workspace.write`、Shell、网络、Skill、MCP 和 Subagent；更不能因为 Deep Agents 的内置文件工具存在就将其作为本地沙箱使用。运行时中最后一道 tool policy 只向模型暴露 HyperAgent 注册且本 Run 已获授权的函数。

## 6. 分阶段实施计划

### Stage 0：基线冻结（已完成）

保持现有聊天、路由、Store、SSE、恢复、Tauri 开发壳和 UI 分层不变。验收基线为后端 139 个测试和前端现有测试保持通过。

### Stage 1：工程权限策略 + Tool Attach Kernel + `workspace.read`（已完成）

目标是验证“同一个 BaseChat Run 可以按需获得一个受控 Tool”，并让权限不是仅停留在前端偏好。

- 为每个工程持久化 `PermissionPolicy`，为新工程保留全局默认策略；新增 Settings 的当前工程权限配置。
- Composer 增加工具附件入口，默认不选工具，不增加模式切换。
- 后端校验 `tool_ids`，按当前工程策略生成并冻结 Run 权限快照。
- 增加最小 ToolRegistry/ToolPolicy，严格生成本次 Run 的工具集合。
- 实现 `workspace.read`：只读、单文件、UTF-8、Project 相对路径，禁止路径逃逸；实际导航可由 `workspace.list/search` 原语协作，但统一归属只读权限组。
- 记录 `tool.started`、`tool.completed`、`tool.failed`。

退出条件：普通消息实际工具仍为空；显式附加后只看到工程范围内的只读 Tool；策略不允许或用户拒绝时不读取文件；刷新和重启后工程策略及 Run 事件可回放。

### Stage 2：副作用 Tool + Approval

- 实现 `workspace.write`，先生成 diff 或临时内容。
- 进入现有 `waiting_approval` 状态，补齐 Approval API、SSE 和 UI。
- 批准后原子写入；拒绝、取消或过期不产生副作用。
- 再评估 `shell.execute`，高风险命令默认拒绝或必须审批。

### Stage 3：本地 Skill

- 只实现 Skill metadata、版本、来源、信任状态和工具依赖。
- 只有能力匹配且策略允许时才读取 `SKILL.md` 正文。
- Skill 不执行任意 Python/Node 代码，不绕过 Tool 权限。
- 先用 `research` 或 `workspace-assistant` 验证“知识与工具分离”。

### Stage 4：MCP

- MCP 作为外部 Tool Provider，转换为同一 ToolRegistry 的 Tool。
- 只连接用户明确配置且通过 allow-list 的 server/tool。
- MCP 未激活时不连接、不暴露 schema、不读取 secret。
- 用一个网页研究 MCP 验证非编码通用能力。

### Stage 5：内建 Subagent

- 先实现少量产品内置 Agent profile，不支持任意外部代码 Agent。
- 子 Agent 使用 child Run、独立 checkpoint 和父子关系。
- 子 Agent 只能继承父 Run 的权限子集，父 Run 取消时联动取消。

### Stage 6：SDK/App 提取

在至少一个真实 Tool、一个 Skill、一个 MCP Provider 和一个 Subagent 通过验证后，再提取 Foundation SDK、App 数据库和独立 Artifact 存储。

## 7. 每个切片的统一完成标准

每个阶段都必须同时满足：

1. BaseChat 默认行为不变，旧 API 请求继续可用。
2. 服务端重新校验所有能力和权限，前端不拥有最终授权权。
3. Run 快照、事件、错误和恢复语义可持久化。
4. 普通聊天不加载未启用的工具、Skill 正文或 MCP schema。
5. 至少有 Fake Provider、拒绝路径、重启恢复和实际本机 smoke 测试。
6. 修改共享 `RuntimeService`、Store 或 API 前先做 GitNexus impact；提交前运行 `gitnexus_detect_changes`。

## 8. 明确暂不做

- 第二种 Agent/Workspace 产品模式。
- 自动把所有工具常驻绑定到每次聊天。
- 工具 marketplace、Skill 安装信任链、MCP OAuth 平台。
- 用户上传任意 Python/Node Agent。
- 物理拆库、分布式 Runtime Pool、云端沙箱和多租户。
- 先做编码 Agent 再反向塑造通用 SDK。

## 9. 更新规则

- 当前代码事实更新到 [当前实现与持久化边界](HyperAgent-当前实现与持久化边界.md)。
- 本指南只记录已经确认的研发顺序、范围、状态和验收证据。
- 长期架构决策更新到 [通用 Agent 能力运行时详细设计](HyperAgent-通用Agent能力运行时详细设计.md)。
- 每个 Stage 完成后更新本文件的状态、提交号、测试结果和已知限制。
- 代码、设计和本指南不一致时，先以代码和测试事实为准，再修正文档，不保留相互矛盾的阶段描述。

## 10. 更新记录

| 日期 | 变更 |
| --- | --- |
| 2026-08-04 | 建立当前研发基线；确认 BaseChat 单入口；撤回过早的 Tool Kernel/Workspace mode 实现；确定从 Run 级 Tool Attach 和 `workspace.read` 开始。 |
| 2026-08-04 | 明确工程级权限：`trust_state` 与 Agent 授权分离；默认受控访问；全局默认与工程覆盖分层；审批支持一次、本次 Run 与此工程三个范围。 |
| 2026-08-04 | 完成 `workspace.read` 的首个端到端切片：Project 权限策略冻结到 Run，Composer 显式附加、预运行 Approval、只读工作区 ToolRegistry、工具 SSE/持久化事件与 ApprovalCard 均已落地。已验证路径逃逸拒绝、批准后绑定、项目级授权、拒绝不执行，以及普通消息不附加工具。 |
