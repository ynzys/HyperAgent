# HyperAgent 能力扩展研发指南

> 前五节说明当前运行与权限规则。后文保留分阶段研发计划，当前实现以[运行时与持久化边界](HydroAgent-当前实现与持久化边界.md)为准。

## 1. 目标与边界

HyperAgent 是 Deep Agents 的可视化本地运行 Harness，不重建其已有的编码 Agent 工具体系。

Deep Agents 负责：

- 原生文件、搜索、编辑和执行工具：`ls`、`read_file`、`glob`、`grep`、`write_file`、`edit_file`、`delete`、`execute`。
- `grep` 的挂载目录搜索若发生输出解析/解码异常，会返回明确的搜索失败结果，而非伪装成“无匹配”或直接中止 Run；Runtime 日志保留异常堆栈。审批中断与取消仍按原控制流传播。
- `task` 子 Agent。
- LangGraph checkpoint、流式执行、上下文压缩与原生 HITL interrupt/resume。

HyperAgent 负责：

- Project、Conversation、Message、Run、Approval 的产品数据和持久化。
- 选择 Project 根目录、为每一个新 Run 冻结权限策略。
- 将 Deep Agents 的真实 interrupt 映射为 Approval、SSE 事件和 UI，并将用户决策恢复给同一个 LangGraph thread。
- 展示运行状态、工具审批和上下文使用情况；不向会话正文插入内部工具调用、推理内容或压缩摘要。

发行包提供 `capability-builder`、`industry-intelligence`、`image-creator`、`video-creator`、`podcast-creator` 五个内置 Agent。模型视频生成由 `video-creator` 声明的 `builtin:video-generation` 提供。代码动画可通过外部 Agent 接入，宿主不随包安装专用渲染器或配音配乐工具。

## 2. Run 执行模型

```text
Composer { content }
        |
        v
RuntimeService
  - 读取 Project PermissionPolicy
  - 冻结到 Run
        |
        v
DeepAgentsAdapter
  - 创建原生后端和原生工具集
  - 配置 allow / interrupt / deny
        |
        v
Deep Agents / LangGraph
  - 模型按意图调用工具
  - 如命中 interrupt，图暂停
        |
        v
Approval + SSE + ApprovalCard
        |
        v
Command(resume={ decisions })
```

最简文本消息示例

```json
{
  "content": "读取 README 并说明当前结构"
}
```

客户端可通过 `capability_refs` 请求能力、用 `agent_mode` 选择直接运行或委派。服务端按项目权限、Agent 声明及实际可用资源装配工具。直接运行由所选 Agent 使用自己的工具，委派时每个子 Agent 独立装配，父 Agent 不会自动得到子 Agent 的工具。完整参数见[当前 Runtime API 清单](HydroAgent-当前Runtime-API清单.md)。

## 3. 权限策略

每个 Project 持久化一个 `PermissionPolicy`，创建 Run 时复制到 `runs.permission_policy_json`。之后修改 Project 设置只作用于新 Run。

```json
{
  "execution_backend": "filesystem",
  "filesystem_read": "interrupt",
  "filesystem_write": "interrupt",
  "execute": "deny"
}
```

原生决策语义只有三种：

| 决策 | 效果 |
| --- | --- |
| `allow` | 调用直接执行。 |
| `interrupt` | Deep Agents 在实际工具调用前中断，等待本次调用的批准或拒绝。 |
| `deny` | 工具不暴露给模型，或由 Deep Agents 返回拒绝结果。 |

策略维度：

| 字段 | 作用的原生工具 |
| --- | --- |
| `filesystem_read` | `ls`、`read_file`、`glob`、`grep` |
| `filesystem_write` | `write_file`、`edit_file`、`delete` |
| `execute` | `execute` |
| `execution_backend` | `filesystem` 或 `local_shell` |

### 文件写入

| 操作 | 目标文件已经存在时 | 应用场景 |
| --- | --- | --- |
| `write_file(file_path, content)` | 写入完整新内容，原内容全部替换 | 已有完整文件内容，需要新建或重写 |
| `edit_file(file_path, old_string, new_string)` | 按匹配文本局部替换 | 保留其余内容，只改指定片段 |
| 上传、粘贴文件、保存附件或 `copy_attachment_to_workspace` | 返回同名冲突并保留原件 | 从其他位置导入文件 |

主 Agent、直接运行和委派都按本次 Run 实际开放的工具执行。新建与覆盖共用 `filesystem_write`，没有独立的覆盖审批开关。受控访问按调用审批，完全访问直接执行已获授权的操作。拒绝写入时文件保持原样。Agent 的 Skill 与脚本资源挂载保持只读。

### 后端选择

- Web 项目的 `filesystem` 策略允许按权限读写项目文件，禁用原生 `execute`。
- 桌面项目的 `local_shell` 策略以项目目录为文件工具的虚拟根。`execute` 使用当前操作系统账号运行命令，可能访问项目外路径、启动程序或联网。

当前版本尚未接入远程或容器沙箱。沙箱后端是将来的可选 `execution_backend` 实现，不改变 Project 权限策略和原生 interrupt/resume 语义。

### 预设

| 预设 | 桌面后端 | 项目文件 | 桌面 `execute` |
| --- | --- | --- | --- |
| Controlled access | `local_shell` | 读取、写入均 `interrupt` | `interrupt` |
| Full access | `local_shell` | 读取、写入均 `allow` | `allow` |

历史 `Chat only` 与 `Project full access` 预设已在 `v0.2.0` 退役；读取旧配置时统一收敛为 Controlled access，不扩大旧 Project 的权限。

## 4. 审批与恢复

审批不是 Run 开始前的权限申请，也不是针对“能力组”的永久授权。只有模型实际发起且策略命中 `interrupt` 的原生工具调用时，Deep Agents 才暂停。

运行时将 `state.interrupts` 持久化为 `deepagents.tool-interrupt` Approval，记录工具名和参数摘要。用户在 UI 选择 Approve 或 Reject 后，RuntimeService 将对应数量的 `{ "type": "approve" }` 或 `{ "type": "reject" }` 决策放入：

```python
Command(resume={"decisions": [{"type": "approve"}]})
```

并交回同一 thread。拒绝只影响该次实际调用，不修改 Project 策略；批准也不产生永久白名单。

## 5. 已验证路径

- 普通文本消息可只发 `content`。是否调用工具取决于任务和本次 Run 实际装配的能力。
- 真实 `FilesystemBackend` 的 `read_file` 调用在 interrupt 后能够恢复并完成。
- 真实 `LocalShellBackend` 的 `execute` 调用在批准前不执行，批准恢复后才执行。
- 被设置为 `deny` 的工具不暴露给模型。
- 委派给多个专家时分别过滤工具，父 Agent 和其他专家不会自动获得某个专家单独声明的工具。
- 会话区过滤工具调用、`<think>` 内容以及恢复 checkpoint 时可能重放的压缩摘要；自动和手动上下文压缩本身保持可用。

## 6. 后续扩展

Skill 和 MCP 仍遵循按需加载：先根据用户任务匹配能力，再加载相应 `SKILL.md` 或 MCP schema。它们可以向 Deep Agents 提供额外工具，但必须复用同一 Run 权限快照、事件和 Approval 恢复链路，不能绕过原生工具或产品层审计。

引入沙箱时，应新增一个 Deep Agents 原生后端适配选项，而不是重新引入 `workspace.*` 包装工具。

## 7. v0.2.1 后未来里程碑计划

> 用途：给下一次新会话接棒。以下是产品/架构里程碑，不是一次性大改造清单；每个里程碑都应能独立提交、独立回退、独立手测。

### 7.1 固定基线

- 起点版本：`v0.2.1`；UI 统一功能参考提交为 `1ba6c0db`。
- 已完成基础：模型 Provider 原生端点、Tauri 开发壳、Run/Event/Approval/Permission/Capability Summary 合同、工具事件生产和持久化、side-effect RunTimeline 展示规则。
- 当前 UI 基线：全局字号层级、控件高度、开关状态、圆角层级、表单宽度、Lucide 图标语义和 hover/focus/selected 反馈已统一；设计原则记录在仓库 `AGENTS.md`。
- 默认不再反复重做：Run 状态机、Approval approve/reject/resume 链路、工具事件基础合同、普通聊天不显示持久日志卡的规则。
- 后续改动原则：只有当新能力真实需要字段或状态时，才做 additive schema / API 扩展；不要为了“预想平台化”提前重构底座。

### 7.2 里程碑 M1：能力显式化收口

状态：已完成（随基础 Runtime 与 M2 一并落地）。

目标：让用户和开发者能清楚看到当前 Run 具备哪些能力、哪些权限需要审批、哪些事件会留下持久痕迹。

- 补齐 Capability Summary 在 UI 和 API 上的展示细节，重点是权限、后端、模型能力来源。
- 保持普通聊天路径轻量，不因为能力存在就显示完整 RunTimeline。
- 手测退出条件：普通聊天无持久日志卡；文件读取/写入触发的工具 Run 可看到权限摘要、审批卡、工具事件；刷新后展示一致。

### 7.3 里程碑 M2：Agent Skill 扩展机制

状态：本次完成。目标不是交付一个示例 Skill，而是让用户可以按标准目录安装、复制、管理和运行一组 Agent Skills。

#### 目录与规范

- 全局 Skill 存放在 `<数据根>/skills/<skill-name>/SKILL.md`，项目 Skill 存放在 `<project>/.hyperagent/skills/<skill-name>/SKILL.md`。
- Skill 目录是唯一内容源，目录可包含 `scripts/`、模板、参考资料和其他资源。`SKILL.md` 必须是 UTF-8、带 YAML frontmatter，且其小写 kebab-case `name` 必须与目录名一致，并声明非空 `description`。
- Skill 根及其内容树必须是所属容器内的普通物理目录；symbolic link、Windows junction 或其他 reparse point 会被拒绝，不会被发现、编辑、删除或挂载给 Runtime。
- 外部直接复制进根目录的标准 Skill 会在下次目录扫描时自动发现，标记为 `external`；不要求先通过应用安装。
- 全局与项目同名 Skill 可以同时使用。设置页和 Composer 都保留两项并标记其作用域；`/skill global/<name>` 与 `/skill project/<name>` 显式选择来源。兼容未带作用域的 `/skill <name>` 时，优先项目来源，不存在时回退到全局来源。

#### 安装与设置页

- Settings 增加 Skills 页签，按 Global / 当前 Project 明确区分作用域，展示来源、状态、附属资源数量和 Git 元数据。
- 添加操作支持从本地 Skill 目录复制安装，或从 Git URL 克隆安装；Git 安装可指定 ref 和仓库内 Skill 子目录。
- HTTP(S) Git 地址不得嵌入用户名或令牌；使用 SSH 地址或 Git Credential Manager 完成认证。旧安装来源和历史 Run 审计中的 HTTP(S) userinfo 会在读取/启动迁移时被清除。
- 支持读取和编辑已安装 `SKILL.md`、刷新 Git 来源、删除 Skill。安装来源记录在 Skill 根目录的 `.hyperagent-installations.json`，只用于刷新和来源展示，不替代目录发现。
- Git 刷新保留原 URL、ref 和子目录。M2 不提供 Skill 市场、自动拉取、自动依赖安装或信任评分。

#### Run 加载、资源与权限

- 新 Run 在启动时记录当时有效 Skill 的清单和内容哈希用于审计；Skill 资源不再按 Run 复制，Runtime 直接从全局和项目 Skill 目录读取。编辑、重新安装与审批恢复之间的版本固定将在独立的 Skill 版本管理机制中处理。
- 使用 Deep Agents 原生 `SkillsMiddleware` 做渐进式发现和 `SKILL.md` 加载，不在 HyperAgent 重新实现 Skill prompt 解析器。`CompositeBackend` 将当前 Skill 根目录同时挂载为 `/skills/global/` 和 `/skills/project/`；HyperAgent 在其元数据加载层保留两个来源并加作用域名称，避免 Deep Agents 的同名去重隐藏其中一项。
- Controlled access Run 可读取已挂载的 Skill 资源；项目文件、命令和其他原生工具调用仍按同一 Run 的 Approval 决策执行。Skill 不建立旁路执行通道。
- Full access 的本地 Shell Run 通过 `HYPERAGENT_SKILLS_GLOBAL_ROOT` 和 `HYPERAGENT_SKILLS_PROJECT_ROOT` 访问当前 Skill 目录中的资源程序。执行仍由既有 `execute` 工具和审批策略控制，不为 Skill 建立旁路执行通道。

#### 审计与退出条件

- 有效 Skill 清单和内容哈希写入现有 `capability_snapshot` 的 `skills` 字段，不修改高扇出的 Run 数据库 schema 或公开 `RunCapabilitySummary` 合同。
- 读取 `/skills/<scope>/<name>/SKILL.md` 时记录持久 `skill.loaded` Run 事件，RunTimeline 显示实际加载的 Skill；普通聊天只有在 Skill 被模型按需读取时才出现该痕迹。
- 验证退出条件：全局/项目目录发现和覆盖正确；本地/Git 安装、Git 刷新、外部复制、编辑和删除可用；Skill 资源能在允许执行的 Run 中从当前目录运行；拒绝、取消和恢复仍复用同一 Run 的权限、事件和 Approval 语义。

### 7.4 里程碑 M3：MCP 能力集成（基础版已完成）

目标：完成可管理、可枚举、可按需加载的 MCP 集成基础，让 MCP 成为 Skill 之外的另一种能力来源。Web Access 作为后续 M4 内置能力，不为它在 M3 实现临时联网工具或外部 Server 映射。

截至 2026-08-15，M3 基础版已完成：全局/项目 MCP 管理、标准 JSON 导入与外部复制识别、三种传输、npx/npm global/custom stdio 启动、持久化发现目录、Composer 按需选择、Run 装配、审批、取消清理和 Timeline 来源标识均已交付。用户已手测配置、安装、选择和真实 stdio MCP 工具调用；自动化覆盖真实 stdio 与 Streamable HTTP loopback 的握手、枚举、调用、取消和关闭。

完整可回放 MCP 审计快照是 MCP-P1-02 后续项，不阻塞 M3 基础版：当前 Run 在入队时保存能力引用，并在启动时解析最新可信配置；`mcp_loaded` 与标注 `source=mcp` 的 `tool.*` 事件记录实际加载和调用事实。

详细实现边界见 [HyperAgent M3 MCP 能力集成详细设计](HydroAgent-M3-MCP能力集成详细设计.md)。

#### 复用 Deep Agents 能力

- 不自研 MCP 协议、JSON-RPC、传输实现、工具调用循环或连接重试机制。
- 优先复用 Deep Agents Code 已验证的 MCP loader/session/trust 设计，以及其依赖的官方 `mcp` 与 `langchain-mcp-adapters`。
- 当前 HyperAgent 使用 `deepagents==0.6.12`，而本地 Deep Agents Code 快照面向 `0.7.0b2`；实现前必须先做依赖兼容性检查。若不能直接依赖 `deepagents-code`，只实现一个薄的 HyperAgent adapter，调用官方 MCP client/adapter，不复制 Deep Agents Code 的 TUI、命令系统或产品状态。
- 运行时仍由 `create_deep_agent()` 负责 Agent loop；MCP 工具在 Run 创建/恢复边界加载后，通过 `tools=` 传入 Deep Agents。

#### MCP 配置与发现

- MCP 采用 HyperAgent 独立存储，不自动共享 Claude 或 Deep Agents 的配置目录。
- 全局 MCP 使用 `<数据根>/mcp/servers.json`，项目 MCP 使用 `<project>/.hyperagent/mcp/servers.json`。
- 支持标准 `mcpServers` JSON 结构的新增、编辑、删除、启用/禁用和导入；外部复制到受管目录的配置文件在刷新/扫描时可被识别。
- `stdio` 启动方式提供 `npx`、`npm global` 和 `custom command` 三种入口。`npm global` 在保存时执行一次全局 npm 安装，自动解析包的 executable，并保留用户填写的 args/env；运行时继承宿主环境并优先使用 npm 全局 bin 目录。
- 每个服务器保留作用域、来源、配置指纹、启用状态和信任状态；最近一次 Refresh 的 Tools、Prompts、Resources 目录保存至同作用域的 `discovery.json`。全局/项目同名服务器不静默覆盖，UI 使用 `global/<name>`、`project/<name>` 标识。
- 发现只读取并校验元数据，不因扫描而启动进程或建立远程连接。

#### 传输枚举

对外合同使用以下规范化枚举：

| 传输 | 配置要点 | 说明 |
| --- | --- | --- |
| `stdio` | `command`、`args`、可选 `env` | 本机启动 MCP Server 进程；属于高信任边界 |
| `sse` | `url`、可选 `headers` | Server-Sent Events 远程传输 |
| `streamable_http` | `url`、可选 `headers` | MCP Streamable HTTP；UI 文案显示 “Streamable HTTP” |

兼容读取 `http`、`streamable-http`，并将用户常说的 `streamhttp` 映射为 `streamable_http`；持久化只写规范化值。传输枚举不能只靠 URL 猜测，缺失 `type` 时仅对标准 stdio 结构做兼容推断。

#### 按需加载与 Deep Agents 装配

- Settings 的 MCP 页签负责管理服务器；启用不等于立即连接。
- Composer/Resolver 只把用户本次明确选择且已信任的服务器装配进 Run；普通聊天的实际 tools 仍为空。
- 连接成功后使用 Deep Agents Code/官方 adapter 的工具发现与 `list_tools` 能力，保留工具名称、描述和 JSON Schema；工具按服务器命名空间暴露，避免全局同名冲突。
- MCP session 按 Run 生命周期懒创建并复用，Run 终态、取消或失败时由 adapter 统一关闭；不为每个工具调用重复启动 stdio 进程。
- 当前 Run 只在入队时记录 `capability_refs`，启动后通过 `mcp_loaded` 记录实际 Server、transport、工具名和数量；不保存 API key、headers secret 或完整工具输出。配置 fingerprint、工具 schema hash、resolver version 和权限摘要属于 MCP-P1-02 后续审计增强。

#### 信任、权限与事件

- 添加/导入服务器是用户明确的配置动作；项目级配置即使被发现，也不能自行获得信任。stdio 启动和远程连接都必须经过服务器级启用/信任检查。
- MCP 工具调用复用现有 Permission/Approval 链路。Controlled access 下所有 MCP Tool 都进入 Approval，Full access 下才直接调用；MCP Server 不能自行扩大权限。
- 首版不做“全局网络开关”；远程 MCP 的网络访问受服务器信任和本次 Run 动态解析的能力引用约束，严格网络沙箱作为后续安全增强。
- 复用现有 Run 事件合同：`runtime:mcp_loaded` 记录实际加载，`tool.started/completed/failed` 以 `source=mcp` 标识来源，既有 Approval 和终态事件记录审批与关闭；不另建平行的 `mcp.*` 事件族。

#### M3 基础版验收状态

- 已完成 Settings 的添加、编辑、删除、启用/禁用、JSON 导入、测试连接和刷新目录，支持 `stdio`、`sse`、`streamable_http`。
- 已完成标准 `mcpServers` 导入、外部复制识别，以及全局/项目同名 Server 的作用域区分。
- 已完成普通聊天零 MCP tools；只有明确选择的可信 Server 才在 Run 启动时建立 session、枚举并注入 Deep Agents。
- 已通过真实 stdio 与 Streamable HTTP loopback 完成枚举、调用、批准/拒绝、取消、刷新与 session/子进程清理验证，并完成真实 stdio MCP 用户手测。
- 仍不实现 MCP 市场、OAuth 平台、多服务器编排、Prompt/Resource 执行桥或 Web Research 智能体工作流。

### 7.5 运行时演进 R1：Conversation 级热运行时（条件性改造）

状态：已列入计划；不阻塞 M3 收口或 M4 内置 Web Access。

当前每个 Run 都重新创建 `create_deep_agent()`、模型 HTTP client 和所选 MCP session，但通过同一个内部 `thread_id` 与 LangGraph checkpoint 延续对话、上下文压缩和 interrupt/resume 状态。因此当前问题是连接/构建成本，而不是每轮对话丢失记忆。

R1 的目标是：在同一个 Conversation 的配置未变化时，复用已编译 Agent 和受信任 MCP session，让连续多轮交互的体验接近 Claude Code；checkpoint 仍是唯一的持久化事实来源，进程内对象只是可丢弃的热缓存。

#### 触发时机

- M3 基础版已完成用户手测与真实 Server 验证；R1 仍不提前插入当前工作，先以 M4 内置 Web Access 验证日常多轮使用。
- 当测量确认“同一 Conversation 中反复选择同一 MCP”造成可感知的启动/连接等待，或需要支持有价值的有状态 MCP 会话时，启动 R1 设计与实现。
- 若 Server 启动成本尚可、用户主要是一次性任务，维持 Run 级生命周期；不要为了预期性能先引入常驻进程复杂度。

#### 改造边界

```text
ConversationRuntime (进程内热缓存)
  = compiled Agent + MCP sessions + backend + runtime fingerprint

LangGraph checkpoint (持久化事实)
  = thread_id 下的消息、摘要、interrupt/resume 状态
```

- Runtime fingerprint 至少包含：Project 路径、模型/Profile capability、权限快照、Skill catalog hash、所选 MCP refs 与各 Server 配置 fingerprint。
- 指纹一致且 Conversation 无活动 Run 时复用；每个新 Run 仍创建自己的审计快照，不能因复用而继承旧 Run 的权限或能力集合。
- Profile、权限、Skill 或 MCP 配置变化，以及 Project 切换、取消、连接失败、进程退出和空闲超时，都必须关闭对应 MCP session、丢弃热缓存；下一 Run 从 checkpoint 重建。
- 继续保持同一 Conversation 串行执行；不借 R1 改变现有 Run/Approval 状态机，也不允许两个 Run 并发使用同一个 MCP ClientSession。
- 需要补充内存上限、LRU/空闲回收、显式诊断事件和崩溃后的 checkpoint 恢复测试。

#### R1 退出条件

- 同一 Conversation 的连续 MCP Run 在指纹一致时可复用 session；配置变化后必定重新装配。
- 取消、审批恢复、MCP 进程异常、应用重启和空闲回收均不会留下孤儿进程或污染下一 Run。
- Run 审计、权限快照、工具事件和上下文恢复与当前合同一致；冷启动回退路径始终可用。

### 7.6 里程碑 M4：内置 Web Access 与 Web Research（基础闭环已完成）

目标：提供显式启用、只读的内置 Web 能力，以稳定 `web_search` / `web_open` / `web_research` 合同完成“搜索/阅读/引用来源/深度研究”的基础闭环。官方 Tavily MCP 同时作为可配置的完整备用通道，由 M3 的通用 MCP 能力负责，不与内置合同合并。

- 用户通过 Composer 的 Globe 显式选择 `builtin:web-access` 与 `builtin:web-research`；未选择时普通聊天不联网，两项能力可以并行启用。
- `WebProvider` 以 DuckDuckGo/Tavily 提供稳定 `web_search` / `web_open` 合同，Provider、搜索预算和 Tavily 本地密钥由 Web Settings 管理；Run snapshot、来源、引用和工具事件保持可追溯。
- `builtin:web-research` 使用 Runtime 管理的 Tavily Key 提供单次报告任务，负责输入校验、超时、取消、来源隐藏和稳定错误结果；内置 bundle 不经过 MCP resolver、MCP Server 信任或 MCP approval 链路。
- Tavily 官方 MCP 通过 Settings 配置并按 Run 选择，提供 Tavily 原生的搜索、打开、研究和爬取工具；它是独立的外部备用通道，不自动与内置工具互相回退或重复编排。
- 内置 Research Run 会注入“不要使用其他工具辅助访问、验证或调研公开网络”的提示；这是模型行为边界，不替代 Shell 外连的硬隔离。
- 不扩展成通用浏览器自动化、登录、表单提交或发布操作。
- M4 Research 能力已完成并冻结；后续只处理必要的兼容性、配置和安全修复，不继续自研跨 Provider Research Agent/Workflow。

### 7.7 里程碑 M5：Agent Profile / Subagent 专家能力

状态：M5a 基础闭环已落地，含 direct 单选、delegate 多选和 delegate 模式中的显式 `@agent` 指定；M5b 插件 Tool 扩展和 `coding-workspace` 仍后置。委派时 Deep Agents 默认 `general-purpose` 由 Settings → Agents 控制，默认关闭。

目标：让 HyperAgent 支持可发现、可配置、可组合、可委派的 Agent Profile。用户可以按标准编写或安装 `AGENT.md`，HyperAgent 负责发现、解析和装配，DeepAgents 负责实际 agent loop。

- Agent Profile 是独立执行主体的声明：instructions、model、工具/能力依赖、Skill 依赖和运行限制。
- 显式运行：用户单选一个 Agent Profile，整次 Run 直接以该 profile 执行。
- 自动委派：用户可勾选多个专家；主 Agent 仅通过已纳入本次 Run 快照的 `task` 调用这些 Subagent。用户可在 delegate 模式以 `@agent` 显式指定其中一位专家，指定对象同样冻结在 Run 快照中。
- 主 Agent 与每个 Subagent 分别计算工具集合；Agent Profile 不能扩大父 Run 权限。
- M5a 的 `task` Subagent 是主 Run 内的 ephemeral invocation，复用现有 Run/Approval/取消/事件合同，不新增 child Run 或第二套 Timeline。
- 内置行业调研 Agent `industry-intelligence` 使用 `builtin:web-access` 和随包提供的 `industry-research-method` Skill，无需注册外部 MCP。直接运行与委派均沿用应用配置的搜索供应商和次数上限。Agent 最多搜索 4 次、打开 4 次网页，汇总核对引用和来源独立性，返回带出处的结构化报告。核对过程无需 Shell 权限。

详细设计与实施计划见：

- [HyperAgent M5 专家 Agent 详细设计](HydroAgent-M5-专家Agent详细设计.md)
- [HyperAgent M5 专家 Agent 实施计划](HydroAgent-M5-专家Agent实施计划.md)
- [HyperAgent 内置编码 Agent 设计方案](HyperAgent-内置编码Agent设计方案.md)

### 7.8 里程碑 M6：Foundation 提取与第二消费者检查

目标：当出现第二类 App 或明确复用需求时，再做 Foundation 抽取和 workspace 边界迁移。

- 将当前 v0 本机语义中的 `canonical_path` 迁移为 `WorkspaceRef` / `WorkspaceBackend`。
- 保持 HyperDesktop 本机路径体验不回退，同时让 Foundation Core 不再暴露本地路径假设。
- 退出条件：第二消费者只通过公开合同工作；本机桌面 App 仍通过 LocalWorkspace 实现原有项目目录能力。

### 7.9 后置里程碑：产品化分发与协同

以下内容不进入下一阶段主线，除非有明确产品需求：

- 自动更新第二阶段：跨版本迁移、失败回滚和更广泛的平台验收。
- 远程 workspace、租户、密钥服务、容器/沙箱执行后端。
- 多真人实时协同和多活动 Run 运行模型。
- MCP 市场、远程 Skill 分发和插件生态。

### 7.10 新会话启动建议

下一次新会话建议从这里开始：

1. 固定基线：确认当前是 `v0.2.1` 或其后续干净提交。
2. 选择一个里程碑：M3 MCP 与 M4 Web Access/Web Research 基础闭环已完成；Research 的内置编排不再扩展。下一步进入 M5a Agent Profile/Subagent 闭环；coding-workspace、R1 和 M5b 插件 Tool 按真实需求后置，不为预期需求提前扩展底座。
3. 先做设计检查：确认是否需要 schema/API additive change。
4. 再做最小实现：一个里程碑一个可手测闭环。
5. 完成后提交、打必要 tag，并刷新 GitNexus 索引。

### 7.11 已完成：图片理解与模型视觉输入

状态：已实现，作为 M3 后的运行时安全性补强。

- `ModelCapability` 增加 additive 的 `vision_input` 标识，按 Profile + Model ID 持久化；设置页与输入框都由用户在三态中声明：`支持` / `不支持` / `未知`（`unknown` 表示尚未判断，与「不支持」不同）。该值会进入 Run capability snapshot，因此已创建的 Run 按创建时能力执行。
- 图片是消息的一等附件，而不是项目资源：输入框支持文件选择、截图粘贴和复制图片；预览区对 PNG/JPEG/WebP 提供 `Recognize image`。附件二进制仅放在 `<数据根>/runtime/message-attachments/`，数据库只保存元数据和消息引用。附件不会自动进入项目工作区，用户可在会话附件管理界面显式复制到所属项目。
- 上传仅接受 PNG、JPEG、WebP，限制为 20 MiB 和 20 MP；普通文档/音频限制为 100 MiB，视频限制为 500 MiB，单条消息附件合计限制为 500 MiB。服务端重编码图片并去除 EXIF。消息创建时在同一 SQLite 事务中认领草稿附件，失败不产生半绑定消息；未发送草稿 24 小时后自动清理，删除会话或项目也会同时删除附件二进制。
- Run 和 checkpoint 仅保存轻量的附件标记。模型调用边界的 Middleware 临时读取并注入标准图片块，避免 Base64 进入持久化历史、上下文估算或项目工作区。
- 视觉输入按三态执行，但只有 `支持` 会内联发送图片；`不支持` 与 `未知` 都只发送文字化说明（图片交给已加载的 MCP 视觉工具），不发起图片请求。
- MCP 工具只在两个不发图的状态下被武装：`不支持` 与 `未知` 会把本轮消息里的引用（`attachment://current_image_1`）交给**所有**已加载的 MCP 工具，并让模型收到的文字说明点出这些引用。`支持` 不做任何武装——模型直接收到内联图片，不会去调工具，因此也不会铸造引用。模型传了旧名字或未知名字时，宿主拒绝该次调用并返回一个列出当前引用的工具结果，而不是把字面路径交给 MCP 服务器。
- MCP 服务器失败（包括引用无法解析）会转成失败的 tool result 交回模型，不终止整轮。LangGraph 只把工具**参数校验**错误转成 tool result，其他异常一律重新抛出并结束 Run，所以这一步必须由宿主完成。
- 为什么 `未知` 也按不支持处理：实测网关会**收下图片并静默丢弃**（返回 200，模型自己回答「我看不到图片」），既不抛异常也就无法降级，Run 最终只剩空回答。保守处理让未判断的模型保持可用，同时 `未知` 仍是与「不支持」不同的、可由自动探测或用户修正的状态。
- 降级规则：声明为 `支持` 时，只有端点把图片明确指为问题时才重试一次，不创建新 Run、不重复工具调用，并在 Run Timeline 记录降级原因。
- 视觉能力由用户按实际端点声明；对于不兼容的 OpenAI-compatible 或私有网关，拒绝后会安全降级，但不会自动推断模型是否真正支持视觉。
