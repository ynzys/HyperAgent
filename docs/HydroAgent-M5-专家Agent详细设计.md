# HydroAgent M5：专家 Agent（Agent Profile / Subagent）详细设计

> 状态：**M5a 基础闭环已实现；直接运行、委派多选和显式 `@agent` 指定均已交付，进入真实验收与剩余 UI 状态补齐阶段**，2026-09-15。
> 定位：M5 拆分为 **M5a Agent Profile / Subagent 闭环（本设计）** 与 **M5b coding-workspace（延后）**。coding 不是主目标，放到最后实现。
> 前置：M1 能力显式化、M2 Skill、M3 MCP、M4 Web Access/Research 均已闭环。本设计复用三者的 registry / resolver / snapshot / 事件体系，不重造运行时。

## 0. 行业标准对照（2026-08-27 调研）

> 目的：确保"专家/Agent/Subagent"的定义与行业通用理解一致，避免做出非通用定义。本设计的技术命名以行业标准为准（`agent:` 前缀、Subagent 字段），"专家"仅作为面向用户的产品文案。

### 0.1 行业权威定义

| 来源 | 术语 | 定义 | 与本设计的关系 |
|------|------|------|----------------|
| Anthropic《Building Effective Agents》 | Agent | **LLM 用工具循环直至任务完成**；区分 workflow（预定义路径）与 agent（LLM 动态决策） | 我们的专家正是 agent 形态 |
| Anthropic《Multi-Agent Research System》 | Subagent / worker | lead agent 分解任务、委托 subagent、整合结果（orchestrator-worker）；subagent = **独立上下文窗口 + 独立工具 + 关注点分离 + 并行压缩** | 我们的自动委派 == orchestrator-worker |
| OpenAI Agents SDK | Agent / Handoff | Agent = **LLM + instructions + tools**；Agents-as-tools / Handoffs 是委派机制 | 我们的自动委派 == Handoff |
| LangChain | Agent / Harness | Agent = model calling tools in a loop；**Harness** = prompt + tools + middleware；**Agent = Model + Harness** | 专家 manifest 本质是一个命名 Harness |
| DeepAgents（本项目实际内核） | SubAgent | `name`（task 调用名）/ `description`（主 agent 决策何时委派）/ `system_prompt` / 可选 `tools` / `model` / `skills` / `permissions` | **字段与本设计 manifest 逐字段吻合** |

### 0.2 关键结论

1. **"专家"不是行业标准术语**。"expert" 在 ML 领域指 MoE（混合专家模型）神经元；产品级 agent 的通用叫法是 **Agent / Subagent / Specialist agent / Handoff**。因此：**内部 schema、capability ref、manifest 统一用 `agent:` 前缀与 Subagent 术语；"专家"仅用于 UI 文案**（面向用户友好词，内部不出现）。
2. **Agent 可以组合 Skill，但 Agent 不等于 Skill**。Skill 是可加载的知识、指令和资源；Agent 是拥有独立 prompt、模型、工具和执行循环的主体。Agent 可以没有 Skill，Skill 也可以被主 Agent 直接使用。
3. **description 是委派决策的关键**。Anthropic 强调 description 必须 "be specific and action-oriented"（主 agent 据此决定何时委派）；DeepAgents 的 SubAgent.description 注释同样如此。manifest 必须校验 description 非空且鼓励动作导向。
4. **权限语义**：DeepAgents 的 `permissions` 语义是"提供则**完全替换**父 Agent 规则（不合并）"。本设计必须在此语义上再做一次"不得扩大父 Run 权限"的安全校验（见 §7）。
5. **能力分层与行业一致**：Tool（原子动作）/ Skill（知识指令）/ MCP（外部工具来源）/ Agent（受限执行主体）——与 LangChain "Agent = Model + Harness"、Anthropic "Agent = LLM + tools in loop" 完全同构。
6. **发现模式（用户已确认）**：采用 Claude Code 的"目录即注册"——用户按标准编写 `AGENT.md` 放进标准目录即被发现并装配为 subagent，无需显式注册表操作。
7. **单一 Agent 概念（已确认：完全统一，不区分内置/自定义）**：专家只有一个逻辑物——**目录 + AGENT.md**。"谁发布的"（source）只是元数据：`builtin` / `market` / `git` / `local` / `external`。不设内置特权运行时；发行源、用户全局源和项目源均由同一 Registry 解析。优先级为 project > global > builtin，用户覆盖可回退到发行源。这与 VSCode 扩展 / Claude Code Skills 的"单一概念 + 来源标记"分发模型一致。

### 0.3 命名对照表（全文约定）

| 本文档 | 行业等效术语 | 说明 |
|--------|-------------|------|
| 专家（产品文案） | Agent / Specialist agent | UI 展示用 |
| agent profile / manifest | Harness / SubAgent spec | 磁盘声明格式 |
| `agent:<name>` | SubAgent（DeepAgents） | capability ref 前缀 |
| 显式锁定 | Direct run of a configured agent | 整 Run 以专家身份执行 |
| 自动委派 | Handoff（OpenAI）/ task 工具（DeepAgents）/ orchestrator-worker（Anthropic） | 主 Agent 决策后委派 |

## 1. 目标与定义

### 1.1 专家是什么（产品定义，已与用户确认）

专家是**一个"职业人设"，用户把整件事交给它，它自己闭环完成，交回成品**。

- 有名字、有专长、有做事方式（system prompt）。
- 用户显式点名，或主 Agent 按描述自动委派。
- 可管理：像 App 装插件——能看、能装、能删，有独立身份。
- 用户拿成品，不关心内部步骤；但内部事件可审计、Timeline 可见。

**与 Skill 的本质区别**：Skill 是操作手册（知识/指令，指导某个 Agent 自己干）；专家是独立执行主体（使用自己的 prompt、模型、工具和上下文完成任务）。专家可以依赖 Skill，但不是 Skill 的执行化版本；没有 Skill 的专家仍然是合法 Agent。

### 1.2 技术形态

```
专家 = AgentProfile（manifest + 依赖集合）
├── 身份：name / description（何时该委派）/ version
├── 人格：system_prompt（它怎么干活）
├── 模型：model_profile 可选覆盖（默认继承父 Run）
├── 工具来源（专家允许调用现有工具，也可以携带资源）
│     ├── L1 引用现有能力：builtin:* / mcp:<scope>:<name>
│     ├── L2 依赖 Skill：加载 Skill 指令、参考资料和资源脚本
│     ├── L3 资源脚本：显式运行时经既有 execute 工具运行；委派时经受限 Runner 执行（M5a）
│     └── L4 静态注册工具：manifest 定义工具 schema + 实现，编译进 agent loop（M5b）
└── 边界：父 Run 权限上限、信任策略、取消和资源预算

运行时形态（M5a 首版）
= 显式运行：Agent Profile 直接装配为本次 Run 的顶层 Agent
= 自动委派：Agent Profile 预编译成拥有独立后端的 DeepAgents CompiledSubAgent
= 两种模式都由同一个 DeepAgents agent loop 编排
= 自动委派的 SubAgent 是主 Run 内的 ephemeral invocation；不新增 child Run 持久化模型
```

### 1.3 落地节奏（已确认）

| 阶段 | 内容 |
|------|------|
| **M5a（首版，本设计）** | Agent Profile/Registry/Resolver、显式运行、自动委派、L1 现有工具、L2 Skill 依赖和 L3 目录脚本；复用现有 Run/Approval/取消/事件合同。 |
| **M5b（第二阶段）** | 静态注册自定义工具实现（L4：manifest 定义工具 schema + 代码，编译进 agent loop），以及独立 trust、生命周期和市场分发。 |

## 2. 能力引用合同（对齐现有 capability_refs）

现状 `service.py::_partition_capability_refs` 只接受 `mcp:` 与 `builtin:` 两种前缀。M5a 新增 `agent:` 前缀；Agent Profile 内部再声明其工具和 Skill 依赖：

```python
# 扩展后的 capability ref 语法（Run 入队时的用户输入）
mcp:global:docs          # 现有：全局 docs MCP server
builtin:web-access       # 现有：内置 Web Access
builtin:web-research     # 现有：内置 Web Research
agent:research           # 新增：显式运行或纳入自动委派的 Agent Profile
```

### 2.1 CapabilityRef 扩展（对齐 `HydroAgent-通用Agent能力运行时详细设计.md` §7.1）

```python
class CapabilityRef(BaseModel):
    id: str                         # e.g. "agent:research"
    version: str | None = None
    source: str | None = None       # builtin / skill / mcp / agent
    requested_by: str = "resolver"  # user / resolver / subagent
```

`agent:` 引用进入 `capability_snapshot["agent"]`，与现有 `mcp` / `builtin` / `skills` 并列，不修改高扇出 schema。Agent Profile 的 `tools`、`skills` 和 `scripts` 依赖在 Resolver 中展开为本次 Run 的实际集合。

## 3. 专家 Manifest（磁盘格式）

专家采用 Claude Code 同款"目录即注册"模式：**用户按标准编写 `AGENT.md` 放进标准目录即被发现**。发现由 HydroAgent 的 Registry 完成，DeepAgents 不负责扫描；目录是唯一内容源，可含 `scripts/`、模板、参考资料。

### 3.1 来源模型与目录布局（已确认：单一 Agent 概念）

专家只有**一个逻辑对象**：**目录 + AGENT.md**。`source` 是来源元数据，不是概念划分——内置、市场、用户自写全部是同一类专家，走同一套 Registry、Resolver 和运行时装配机制。物理上保留来源层，避免升级时丢失发行原始版本：

```text
# 发行源（source=builtin；只读原始模板，不直接由用户编辑）
<backend 打包资源>/agents/<name>/AGENT.md
%USERPROFILE%\.hydroagent\agents\<name>\AGENT.md   # 用户全局（source 按安装方式）
<project>\.hydroagent\agents\<name>\AGENT.md       # 项目（source 按安装方式）
```

**来源与生命周期（统一语义）**：
- **发行预装**：应用首次启动/升级时，将发行源纳入 Registry；如需用户编辑，创建对应的用户覆盖项，不能修改发行源本身。
- **市场安装（将来）**：从 HydroAgent 市场拉取，走**同一套安装机制**，`source=market`。市场管控 = 管 market/builtin 的发布与信任，不引入新架构。
- **用户自写/本地/Git**：`source=local` / `git` / `external`，目录即注册。

**工具来源（已确认：专家允许调用其他工具，也允许自带工具）**：

| 等级 | 表达 | 安全模型 | 归属 |
|------|------|---------|------|
| **L1 引用现有工具** | manifest `capabilities`（builtin / mcp 白名单） | 无新代码，信任链完整 | M5a |
| **L2 自带目录脚本** | 专家目录 `scripts/`；显式运行时挂载专家根目录环境变量并经 `execute` 运行，委派时由受限 `run_agent_script` 工具执行内建 Agent 的冻结 Python 脚本 | 显式运行和委派均复用 `execute` 的拒绝/审批/完全访问策略；不开放宿主 Shell | M5a |
| **L4 静态注册工具** | manifest 定义工具 schema + 实现，编译进 agent loop | 第三方代码成为一等工具，需独立 trust 评级 | M5b |

L2 是"自带工具"的 M5a 形态——复用 Skill 已验证的目录脚本机制（`runtime.py` 已实现 Skill 根目录挂载 + `execute` Policy 守卫），专家目录同样支持 `scripts/`。显式运行会挂载 Agent 脚本根并按现有执行权限运行；委派运行使用预编译的独立后端，内建 Agent 可通过受限 `run_agent_script` 执行冻结的 `.py` 脚本，且复用同一 `execute` 权限：受控访问触发审批，完全访问直接执行，拒绝时不暴露 Runner；其他来源仍只读。该 Runner 不开放宿主 Shell，但第一阶段仍与宿主 Python 进程共享操作系统权限，完整 OS 沙箱后续再补。

**覆盖与回退（用户已确认）**：
- 解析优先级：**project > global > builtin**（同 source 内按安装顺序，后装者优先）。
- 同名即覆盖：用户创建同名自定义项即覆盖较低优先级来源；**删除该同名项即回退**到次高优先级来源。
- 覆盖是显式动作（用户主动创建同名项），不因升级意外发生。
- Settings 对"已被覆盖"的项显示覆盖状态与来源，可对比差异后决定去留。

**升级语义**：应用升级时更新发行源；用户覆盖项不被覆盖，Settings 可提示“发行版本已更新，你的版本仍保留”，并提供差异查看/恢复默认入口。

`AGENT.md` 必须 UTF-8、带 YAML frontmatter；`name` 为小写 kebab-case 且与目录名一致；`description` 非空。安装/来源记录与 Skill 相同（`.hydroagent-installations.json` 复制机制）。

### 3.2 frontmatter 字段

```yaml
---
name: research
version: 1.0.0
description: >-
  执行网络调研并产出结构化报告。适合需要搜索、阅读多来源、
  汇总结论的任务；不适合本地编码。
model: inherit           # 可选；默认继承父 Run
capabilities:            # 可选；声明允许使用的现有能力
  builtin:
    - builtin:web-access
  mcp: []
skills:                  # 可选；预加载到该 Agent 的 Skill
  - global/research-method
scripts:                 # 可选；仅声明可使用的脚本资源目录
  - scripts/
max_turns: 20            # 可选；Agent loop 上限
---

You are a research specialist.

Investigate the requested topic, compare multiple sources, identify uncertainty,
and return a concise structured report with citations.
```

> `source` 字段不属于用户可声明的 Agent 配置；它由 Registry 根据发行目录、安装 provenance 和作用域确定。`capabilities` 是声明/请求集合，不是最终授权结果；正文是 Agent system instructions，frontmatter 只承载可校验的元数据和运行配置。`tools` 不是 manifest 字段：最终工具由 `builtin` / `mcp` 解析后，与父 Run capability、PermissionPolicy 和信任策略取交集生成；未知字段必须拒绝，不能静默忽略。

### 3.3 解析与校验规则

- 参照 `skills.py`：`_parse_frontmatter`、`_MAX_*_BYTES`、`_assert_tree_is_safe`（拒绝 symlink/reparse point）、`_IGNORED_ENTRY_NAMES`（`.git`）。
- `capabilities.mcp[*]` 必须在运行时二次校验：作用域、启用、信任、项目归属（照搬 M3 语义）。
- Agent Profile 的 `capabilities` 是请求集合，不是授权结果；实际工具必须经过父 Run capability、PermissionPolicy 和信任策略的交集解析。
- `model` 未指定或为 `inherit` 时继承父 Run；SubAgent 编译前必须生成完整的 `model` 和 `tools` 字段，不能依赖 DeepAgents 的隐式继承。
- `max_turns` 是运行时上限，达到上限后以稳定的受控失败/中止结果返回，不能无限循环。
- Agent 不得声明扩大父 Run 的权限；`permission` 只允许收窄，且由 HydroAgent 在编译前校验。
- 专家目录删除/编辑对 Run 的语义：Run 入队时解析并冻结完整的有效 Agent Profile、依赖解析结果、来源、版本、hash、工具集合与降级项到 `capability_snapshot.agent`；启动、审批恢复和重试均只使用该不可变快照，不重新读取 `AGENT.md`。因此排队后编辑或删除专家不会改变已存在 Run 的执行事实；变更只作用于后续新 Run。
- 覆盖语义：同名项按优先级（project > global > builtin）取最高者；删除同名项即回退到次高优先级来源。

## 4. 专家 Registry（对齐 `skills.py::SkillManager` 模式）

新增 `backend/app/agents.py::AgentManager`，镜像 SkillManager 的接口与安全边界。**所有专家（builtin / market / local / git）都是同一类对象**，Registry 不做概念分层：

| 操作 | 说明 |
|------|------|
| `catalog(project)` | 返回发行 + 全局 + 项目专家清单（`AgentCatalogResponse`），含状态、来源、覆盖关系、资源数、hash |
| `list_scope(scope, project)` | 单作用域列表 |
| `read_agent(scope, name)` | 读 `AGENT.md` 正文 |
| `save_agent(scope, name, content)` | 保存用户覆盖项；发行源只读，不能直接修改 |
| `install_local(scope, source_path)` | 从本地目录复制安装 |
| `install_git(scope, url, ref, subdir)` | 从 Git 克隆安装（复用 Skill 的 git 实现） |
| `delete_agent(scope, name)` | 删除用户覆盖项 + 清理 provenance；删除后回退到下一优先级来源 |
| `seed_builtin()` | 首次启动/升级时登记或更新发行源；不覆盖用户项 |

来源与状态（对齐 Skill 的 `SkillSource` / `SkillStatus`）：

```python
AgentSource = Literal["builtin", "market", "local", "git", "external"]
AgentStatus = Literal["ready", "invalid"]   # 覆盖关系用 descriptor 字段表达，不新增状态

class AgentDescriptor(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    version: str
    description: str
    scope: SkillScope | Literal["distribution"] # 发行、全局或项目
    source: AgentSource
    status: AgentStatus = "ready"
    content_hash: str
    capability_hash: str                # capabilities frontmatter 的规范化 hash（审计用）
    resource_count: int
    overrides: str | None = None        # 被更高优先级同名项覆盖的来源
    overridden_by: str | None = None    # 覆盖了本项的来源
    effective: bool = False             # 当前是否为同名解析后的生效版本
    git_url: str | None = None
    git_ref: str | None = None
    git_subdirectory: str | None = None
    git_revision: str | None = None
    error: str | None = None
```

## 5. 装配流程（M5a）

### 5.1 Run 入队（`service.py::_prepare_start`）

```text
capability_refs 含 agent:<name>
  -> _partition_capability_refs 增加 agent 分支：
       校验 name 存在于全局或项目 registry（否则 ValueError）
  -> capability_snapshot["agent"] = {
       "version": "agent_capability_refs.v1",
       "refs": ["agent:industry-intelligence"],
       "manifest_hash": <AGENT.md content hash>,
       "capability_hash": <frontmatter capabilities hash>,
     }
  -> 解析专家的 capabilities 依赖，合并进本次 Run 的 mcp_refs / builtin_refs / skill_sources：
       agent.capabilities.mcp     -> mcp_refs（启动时二次校验信任）
       agent.capabilities.builtin -> builtin_refs（必须存在于 builtin_tool_catalog）
       agent.capabilities.skills  -> 追加进 skill_sources（对齐现有 skill_sources 机制）
```

显式运行与自动委派是两种不同模式：

- **显式运行**：用户选择 `agent:<name>`，该 Agent Profile 成为本次 Run 的主执行配置；不再通过 `task` 委派自己。
- **自动委派**：本次 Run 的主 Agent 保持主 prompt；只有经过 Resolver 纳入本次 Run 的 Agent Profile 才会编译成 `task` 可调用的 SubAgent。
- 一个 Run 只能显式运行一个 Agent。自动委派可同时暴露多个已勾选专家，由主 Agent 按任务决定调用哪个或哪几个，不强制发生 `task`。首版不支持专家再递归委派其他 Agent。

Composer 中的 Agent 选择表示当前 Conversation 的工作模式：用户选择后，后续新 Run 默认沿用该模式；每个 Run 仍然保存不可变的 Agent Profile、版本、hash、工具和权限快照。取消选择后恢复普通主 Agent，不修改已经完成或排队中的 Run。

### 5.2 Run 启动（`runtime.py::_run_agent` 扩展点）

当前 `runtime.py:2703-2729` 已为 `policy is not None and not base_chat` 场景装配单个 `GeneralPurposeSubagent`（继承父 Run 的工具暴露与 interrupt 配置）。M5a 扩展：

```text
解析 run.capability_snapshot["agent"]
  -> AgentManager 返回已解析且可执行的 Agent Profile
  -> 分别解析主 Agent 和每个可委派 Agent 的工具集合：
       main_tools = 当前 Run 主 Agent 已授权工具
       agent_tools = agent.requested_tools
                    ∩ parent_run_capabilities
                    ∩ permission_policy
                    ∩ trust_policy
  -> 显式运行 mode=direct：
       create_deep_agent(
         model=agent.model or parent_model,
         tools=agent_tools,
         system_prompt=agent.instructions,
         middleware=agent_middleware,
         interrupt_on=agent_interrupts,
         subagents=None,
         general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False),
       )
  -> 自动委派 mode=delegate：
       create_deep_agent(
         model=parent_model,
         tools=main_tools,
         system_prompt=parent_prompt + DELEGATION_COORDINATION_PROMPT,
         subagents=[
           {name, description, runnable=compiled_agent}
           for compiled_agent in selected_specialists
         ],
       )
       每个 compiled_agent 使用该专家冻结的 tools、backend 和 middleware
```

- **自动委派**：父 Agent 保留自身模型、工具和对话上下文；勾选的专家注册为 `task` 目标。主 Agent 可按任务调用其中一个或多个。默认不插入 `general-purpose`；若在 Settings → Agents 打开，主模型才可能把它当作额外工人。
- **显式运行**：整 Run 以 Agent Profile 的 instructions、model 和 main_tools 执行；不创建 `task` 委派入口。
- 显式运行必须显式关闭 DeepAgents 默认的 `general-purpose` SubAgent；仅传入 `subagents=[]` / `None` 不够，运行时通过 harness `enabled=False` 落实。设置打开后，日常会话才会挂上这个通用工人。
- **缺失依赖**：required 依赖缺失时 Agent 不可运行并明确报告缺失项；optional 依赖缺失时允许运行但标记降级；禁止静默扩大权限、替换成其他能力或自动回退。
- **取消/终态清理**：`task` 子 Agent 是主 Run 内的 ephemeral invocation，沿用现有取消、工具事件和 Approval 语义；M5a 不新增独立 child Run、独立 checkpoint 或第二套 Timeline。

### 5.3 事件与审计（复用现有合同）

| 事实 | 现有合同 | 落点 |
|------|---------|------|
| 专家解析/装配 | 复用 `runtime` 事件，payload 使用 `subtype=agent_loaded` | 记录 name、version、scope、source、mode（direct/delegate）、manifest_hash、resolved tool 数量和降级项 |
| 委派事实 | 复用 `tool.started/completed/failed` | `task` 工具调用记录 `subagent_type` 和 Agent Profile 标识 |
| 子 Agent 工具 | 复用既有工具事件 | 事件归属于父 Run，payload 标注 `agent_name`；不创建 child Run |
| Timeline 展示 | 复用 RunTimeline | 专家装配信息和 task/工具事件沿用现有卡片，不引入第二套 Timeline |

### 5.4 capability_snapshot 示例

```json
{
  "version": "capability_snapshot.v1",
  "agent": {
    "version": "agent_capability_refs.v1",
    "refs": ["agent:industry-intelligence"],
    "mode": "delegate",
    "effective_source": "builtin",
    "profile_version": "1.0.0",
    "manifest_hash": "sha256:...",
    "capability_hash": "sha256:...",
    "requested_capabilities": ["builtin:web-access"],
    "resolved_tools": ["web_search", "web_open"],
    "optional_missing": []
  },
  "mcp": {"version": "mcp_capability_refs.v1", "refs": ["mcp:global:docs"]},
  "builtin": {"version": "builtin_capability_refs.v1", "refs": ["builtin:web-access"]},
  "skills": {"version": "skill_sources.v1", "catalog_hash": "...", "skills": [...]}
}
```

## 6. API 与前端

### 6.1 后端 API（对齐 Skills 路由）

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/agents` | 发行、全局 + 项目专家目录（`AgentCatalogResponse`） |
| GET | `/agents/{scope}/{name}` | 读取 AGENT.md |
| POST | `/agents/{scope}/{name}` | 保存 |
| POST | `/agents/install-local` | 本地目录安装 |
| POST | `/agents/install-git` | Git 安装（复用 Skill git 逻辑） |
| DELETE | `/agents/{scope}/{name}` | 删除 |

Composer：专家选择器只展示名称，右侧用单选表示直接运行、勾选表示允许委派；描述仅作悬停说明。直接运行提交单个 `agent:<name>` 且 mode=`direct`；委派可提交多个 `agent:<name>` 且 mode=`delegate`。普通聊天固定不发专家引用。自动委派时仅把本次勾选且可运行的 Agent Profile 暴露给主 Agent。

### 6.2 前端

- Settings 新增 **Agents** 页签（镜像 Skills 页签）：Global / Project 作用域、来源、状态、资源数、Git 元数据；安装（本地/Git）、编辑 AGENT.md、刷新、删除。
- Composer Agent 菜单为紧凑名单：名称 + 直接运行单选 + 允许委派多选；选中后工具栏显示已选名称。
- RunTimeline：`agent_loaded` 事件渲染为"专家已加载"卡片；`task` 委派沿用工具事件展示。

## 7. 安全边界（M5a）

- 专家 manifest 是**声明**，不是可执行的 Python/JS 模块。`AGENT.md` 正文是 instructions；L3 脚本仍通过既有 `execute` 工具运行，L4 静态注册工具属于 M5b。
- `capabilities.mcp[*]` 必须通过 M3 的作用域/启用/信任/项目归属二次校验；未信任的 server 即使被专家声明也不能装配。
- `permission.native` 只允许收窄，不允许扩大；`interrupt` 只增不减。
- 主 Agent 和每个 SubAgent 分别构造工具集合；不得把专家工具无条件合并为主 Agent 工具。
- 专家的工具集合 = requested capabilities ∩ parent Run capabilities ∩ PermissionPolicy ∩ trust policy；任何工具都不因"被 Agent 声明"而绕过权限。
- **L2 目录脚本**：与 Skill 脚本同等对待——是资源而非一等 Tool；显式运行经 `execute`，委派经受限 `run_agent_script` Runner，二者均受同一 Policy/审批约束；专家根目录挂载只提供脚本访问路径，不授予脚本额外权限。
- Agent 不能递归创建未在本次 Run 快照中声明的 Agent；首版不允许 Agent 动态扩大能力集合。
- 模型覆盖（`model_profile`）只改变执行模型，不改变权限边界；密钥仍由 `LocalEnvStore` / 模型配置管理，不进 snapshot。
- 目录安全：沿用 `_assert_tree_is_safe`（拒 symlink / reparse point / `.git`），大小与文件数上限照抄 Skill。

## 8. 退出条件（M5a 手测）

1. **目录发现**：发行/全局/项目专家的发现、外部复制识别、安装（本地/Git）、编辑、删除、刷新全部可用；来源标记正确（`builtin` / `market` / `local` / `git` / `external`）。
2. **发行源**：首次启动可发现发行源（source=builtin），与用户目录专家使用同一 Registry，无特权运行时。
3. **覆盖与回退**：用户创建与发行/全局同名专家时，装配用更高优先级（project > global > builtin）；删除同名项后回退；Settings 正确显示覆盖状态（`overrides` / `overridden_by` / `effective`）。
4. **升级语义**：应用升级更新发行源；用户覆盖项不被覆盖，Settings 提示差异并支持恢复默认。
5. **显式运行**：Composer 选择 `agent:industry-intelligence`，Run 直接以 Agent Profile 执行，且只获得解析后的工具集合。
6. **自动委派**：主 Agent 只可通过 `task` 调用本次快照中已勾选且可运行的 Agent；一次可注册多个，是否调用由主模型决定；`task` 的审批/取消沿用父 Run 语义。
7. **依赖处理**：required 依赖缺失时明确失败；optional 依赖缺失时可降级并显示；未信任 MCP 不得装配，不能静默回退。
8. **工具隔离**：主 Agent 和每个 SubAgent 的工具集合独立计算；SubAgent 不能获得父 Run 未授权的工具。
9. **L2 自带脚本**：专家目录 `scripts/` 的脚本可经 `execute` 运行，走 Policy/审批；脚本不能绕过权限。
10. **审计**：`capability_snapshot.agent` 记录实际生效的来源、模式、版本、hash、解析工具和降级项；`runtime` subtype 与 `task` 工具事件齐全。
11. **普通聊天不受影响**：不选择专家时，普通聊天仍零专家引用、零额外工具。

## 9. 实现步骤（建议顺序）

1. **合同收敛**：确定 `AgentProfile`、`AgentDescriptor`、`AgentSource`、required/optional dependency、显式运行/自动委派和 M5a ephemeral 语义。
2. **Registry**：新增 `AgentManager`，扫描发行/全局/项目目录，解析优先级、来源、版本、hash、覆盖关系和目录安全。
3. **Resolver**：解析 Agent Profile 的 tools、MCP、Skill 和 scripts 依赖，执行 required/optional 缺失判断，并生成不可变 Run snapshot。
4. **Runtime adapter**：分别构造主 Agent 与 SubAgent 的 model、instructions、tools、middleware 和 interrupt 配置；编译 DeepAgents SubAgent。
5. **显式运行与自动委派**：先实现显式运行，再实现 `task` 多 Agent 委派；首版禁止未声明的递归委派。
6. **API/UI**：Settings Agent 目录、Composer Agent 选择、状态/依赖/覆盖展示和 Timeline runtime subtype。
7. **测试与手测**：目录发现、来源优先级、依赖缺失、工具隔离、显式运行、自动委派、审批、取消、脚本资源、安全边界。
8. **提交与索引**：完成必要提交、tag 和 GitNexus 索引刷新。

## 10. 后续（M5b，另行设计）

- L4 静态注册工具：专家 manifest 定义工具 schema + 实现，编译进 agent loop；需独立 trust 评级、代码加载与生命周期设计。
- 资源预算（token / 调用次数 / 时长上限）。
- 跨 Run 有状态专家（依赖 R1 Conversation 级热运行时）。
- 专家市场（source=market 分发与信任管控）。
