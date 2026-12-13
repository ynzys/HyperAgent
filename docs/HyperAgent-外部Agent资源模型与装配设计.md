# HyperAgent：外部 Agent 资源模型与 DeepAgents 装配设计

> 状态：**历史设计记录（2026-09-07）**。本文早期示例形成于结构化本地工具接入前，不能作为当前 Agent 清单的模板。当前清单规范以 [`hyperagent-agent-authoring`](../skills/hyperagent-agent-authoring/SKILL.md) 及其 [`manifest.md`](../skills/hyperagent-agent-authoring/references/manifest.md) 为准。
> 日期：2026-09-07。  
> 目标：让可分享的外部 Agent 足够自包含，同时不允许 Agent 包安装 MCP、取得额外权限，或污染全局资源。  
> 当前 `schema_version: 2` 还支持 `tools.external` 与 `tools.bundled`：前者引用已独立安装的本地工具包，后者声明随 Agent 包安装的工具包。旧示例中的扁平 `capabilities` / `skills` / `scripts` 写法仅用于还原当时的提案状态。

## 1. 要解决的问题

一个 Agent 不是一段提示词，也不是一个 Skill。它是一个独立的运行主体：

```text
Agent = 身份和委派描述 + 专属提示词 + 模型选择 + 受限资源集合 + 权限上限 + 执行预算
```

外部 Agent 会遇到两类互相矛盾的需求：

1. 作者希望 Agent 带着方法论、模板和辅助脚本，到新机器也能运行。
2. 用户不能因为安装一个第三方 Agent，就被自动写入全局 Skill、安装 MCP、注入凭据、开放写文件权限或执行任意宿主命令。

本设计以以下分层解决该矛盾：

```text
Agent 私有包：bundled Skill / script / 模板 / 静态参考资料
App 资源注册表：已安装的 MCP、HyperAgent builtin、凭据和信任状态
父 Agent 会话：当前模型、已挂载资源、用户任务和对话上下文
运行时策略：权限、审批、信任、路径边界、轮数和取消
```

Agent manifest 只能声明需求、筛选可用资源并携带自身目录内容。最终授权始终由 HyperAgent Runtime 决定。

资源结构按资源类型组织；来源只作为每类资源内部的第二层维度：

```text
capabilities   -> native / builtin / mcp 工具
skills         -> bundled / external Skill
scripts        -> bundled / external script（脚本注册表待建设）
cli            -> bundled / external CLI（CLI 注册表待评估）
```

## 2. 2026-09-07 实现快照（历史）

### 当时的发行版内置 Profile

当前发行版内置 Agent 目录只包含 `industry-intelligence`。岩土工程助手
`specialized-geotech-assistant` 不再随 HyperAgent 发行，也不是标准聊天或嵌入服务的默认 Agent。
Geotech 等外部客户端可以通过项目级 Agent Service 集成同步自己的 Profile；同步后的 Profile
属于对应客户端项目，不能据此推断 HyperAgent 内置了该 Agent。旧嵌入服务协议在未同步应用
Profile 且客户端未指定 Agent 名称时使用中性占位身份 `embedded-agent`，不会自动回退到发行版 Profile。

当前 `AGENT.md` 已支持如下 frontmatter：

```yaml
name: industry-intelligence
version: 1.0.0
description: 证据驱动的行业研究 Agent。
model: inherit
capabilities:
  builtin:
    - builtin:web-access
  mcp:
    - mcp:global:industry-context
skills:
  - global/industry-research-method
scripts:
  - scripts/
optional:
  builtin: []
  mcp: []
  skills: []
  scripts: []
max_turns: 24
```

这个格式的特点是使用精确的本地资源 ID：`builtin:*`、`mcp:<scope>:<name>` 与 `global/...` Skill。它适合 HyperAgent 自带、受控发布的 Agent，但会使分享给其他安装环境的 Agent 与本地命名、作用域和安装状态强耦合。

HyperAgent 只接受 v2 清单，`schema_version: 2` 必填。旧格式不会解析、不会自动迁移，也不会静默改变语义；未知字段必须拒绝，不得静默忽略。

## 3. v2 早期提案概念（历史）

### 3.1 工具、Skill 和脚本的资源层次

| 对象 | 含义 | 示例 | 是否可由 Agent 包自行带来 |
|---|---|---|---|
| 原生工具（native） | DeepAgents / HyperAgent Runtime 提供的原子动作 | `read_file`、`glob`、`write_todos`、`task` | 否 |
| builtin 工具 | HyperAgent 注册的产品内置工具 | `web-access` | 否 |
| MCP 工具 | 某个已配置 MCP 服务暴露的工具 | `search-service.search` | 否 |
| 环境 Skill | 用户已安装到 global/project 的 Skill | `global/industry-research-method` | 否；仅可引用 |
| bundled Skill / script | Agent 包目录自带资源 | `skills/evidence-grading` | 是；但仅私有挂载 |

`capabilities` 就是 Agent 的具体工具配置，统一包含 `native`、`builtin` 和 `mcp` 三类。它不承载抽象语义能力。这样保留了当前 M5a 的字段含义，也避免引入第二套 `resources.tools` 配置。

`skills`、`scripts` 和未来的 `cli` 按同一原则表达来源：`bundled` 是 Agent 包私有资源，`external` 是由 App 资源目录或未来资源注册表管理的环境资源。当前 App 已有 Skill、MCP 和 builtin 工具管理，但还没有独立的脚本注册表或 CLI 注册表；因此 `scripts.external` 和 `cli` 属于后续扩展，不应在当前实现中静默接受。

### 3.2 三种资源来源

| 来源 | 配置表达 | 是否需要预安装 | 是否会进入 global/project | 典型用途 |
|---|---|---|---|---|
| 父会话继承 | `capabilities.inherit: parent` | 父会话已有 | 否 | 复用当前会话中的工具 |
| App 注册资源 | `capabilities.mcp.requires`、`skills.external` | 是，且须启用、可信 | 否 | 子 Agent 使用环境中的 MCP 或 Skill |
| Agent 私有包 | `skills.bundled`、`scripts.bundled` | 随 Agent 安装 | 否 | 自带方法论、模板、辅助脚本 |
| 未来脚本注册资源 | `scripts.external` | 由脚本注册表管理 | 否 | 复用已注册、可信的外部脚本 |
| 未来 CLI 注册资源 | `cli.external` | 由 CLI 注册表管理 | 否 | 复用已注册、可信且参数受控的命令行能力 |

这里的“随 Agent 安装”是将文件保存在 Agent 自身目录，不是运行时执行安装动作，更不是把资源复制到全局目录。

## 4. 最小 Agent 文件

一个无需特殊资源的 Agent 只需要身份、委派描述和专属提示词：

```md
---
schema_version: 2
name: industry-intelligence
description: 用于行业、公司与市场的证据驱动研究。
---

你是行业研究专家。

优先使用可信的一手来源，区分事实、推断与未知信息。
输出结论摘要、证据来源、风险和待验证项。
```

默认语义：

- `model` 继承父 Agent 所用模型。
- 候选工具继承父会话资源，随后仍受子 Agent 运行时策略过滤。
- 不引用环境 Skill，不加载额外 MCP，也不携带包内 Skill 或脚本。
- `max_turns` 使用平台默认值。
- 子 Agent 的有效工具与权限取父 Run 授权和 Agent 声明的交集；未声明的原生工具不开放，仍不允许递归委派。

`name` 用于 `task` 的子 Agent 名称；`description` 是父 Agent 判断“何时应该委派给它”的依据；Markdown 正文成为子 Agent 的专属 system prompt。

## 5. 完整 v2 示例

以下是一个只读行业研究 Agent。它继承父会话，使用父会话中已存在的文件读取与网页工具；同时可从 App 注册表中单独挂载一个已配置 MCP；并携带自己的私有 Skill 与脚本。

```md
---
schema_version: 2
name: industry-intelligence
version: 1.0.0
description: >-
  面向行业、公司和市场问题进行证据驱动研究，给出可追溯的结论、
  关键风险和信息缺口。

model: inherit
max_turns: 24

capabilities:
  inherit: parent

  # 只筛选继承而来的具体工具；allow 永远不能扩大父会话权限。
  native:
    allow:
      - read_file
      - glob
      - grep
    deny:
      - write_file
      - edit_file
      - delete
      - task

  builtin:
    allow:
      - builtin:web-access

  # 从 App 已注册的 MCP 中为子 Agent 单独挂载。
  # 这不是安装 MCP，也不会把它反向挂载给父 Agent。
  mcp:
    requires:
      - server: industry-context
        tools:
          - search
          - company_profile
    prefers:
      - server: web-research
        tools: "*"

# Skill 按来源分组：external 引用当前环境，bundled 属于本 Agent 包。
skills:
  external:
    prefers:
      - global/industry-research-method
  bundled:
    - skills/evidence-grading

# 脚本也按来源分组。当前 App 尚无 scripts.external 注册表，
# 所以本例只使用 Agent 包自带脚本。
scripts:
  bundled:
    - scripts/normalize_sources.py

# CLI 是未来候选资源类型；当前版本不支持此字段。
# cli:
#   external:
#     prefers:
#       - global/node

# 仅能请求更少权限。Runtime 计算的有效权限不得超过父 Run 或平台策略。
permissions:
  requested_access: read-only
  network: inherit
---

你负责行业研究。优先使用可信的一手材料；区分事实、推断和未知项。
每个关键结论都要附上来源，或明确说明缺乏可验证来源。

完成后输出：
1. 结论摘要；
2. 证据与来源；
3. 风险、冲突信息和待验证项。
```

### 5.1 `requires`、`prefers` 与 `inherit`

| 字段 | 问题 | 资源来源 | 不满足时 |
|---|---|---|---|
| `capabilities.inherit: parent` | 子 Agent 从哪里取得默认工具候选集？ | 父会话 | 没有额外失败；只是候选集为空或较小 |
| `capabilities.mcp.requires` | 任务无法完成时必须具备哪个已注册 MCP？ | App MCP 注册表 | 拒绝启动，并报告缺少项 |
| `capabilities.mcp.prefers` / `skills.external.prefers` | 哪个 MCP 或环境 Skill 可增强效果？ | App 注册表 / Skill catalog | 继续启动，记录降级诊断 |

`capabilities.mcp.requires` 是一个补充来源：即使父 Agent 本次没有加载该 MCP，子 Agent 也可以单独挂载 App 中已安装、已启用、可信且策略允许的 MCP。它不能安装服务器、保存凭据，或绕过信任和权限判断。

## 6. 资源解析与授权顺序

一个 Agent 被选择为 direct Agent 或 delegate Agent 时，Runtime 必须执行相同的确定性解析，且在 Run 创建时冻结结果：

```text
读取 AGENT.md
  -> 解析并校验 schema、目录安全和包内路径
  -> 读取父 Run 快照：模型、已授权工具、权限、上下文、信任策略
  -> 收集继承工具候选集
  -> 解析 capabilities.mcp：仅从 App MCP 注册表查找已配置服务
  -> 按 capabilities.native / builtin 的 allow / deny 过滤继承候选集
  -> 应用父 Run 权限上限、平台子 Agent 限制、MCP 信任策略和审批策略
  -> 挂载 skills.bundled / scripts.bundled 的只读目录
  -> 解析 skills.external 引用
  -> 若存在 scripts.external 或 cli，交给对应资源注册表解析（当前版本拒绝未知字段）
  -> 生成完整、不可变的 Agent 资源快照与降级诊断
  -> 编译 DeepAgent
```

以下逻辑必须明确：

1. `allow` 是筛选器，不是授权器；声明一个不存在或未获授权的 native/builtin 工具不会让它出现。
2. `deny` 的优先级高于 `allow`。平台强制 deny 又高于 manifest 的任何声明。
3. 权限只能收窄：`effective_permissions = parent_limit ∩ platform_limit ∩ agent_request`。
4. MCP 的 required/preferred 校验必须在工具、权限和信任都处理完之后进行，防止“看起来有 MCP，实际不可调用”的伪满足。
5. 解析结果应冻结进 Run snapshot；排队后编辑、删除或升级 Agent/MCP/Skill 不改变既有 Run 的执行事实。

## 7. 到 `create_deep_agent(...)` 的转换

DeepAgents 是运行时组合 API，不提供外部 Agent 包格式或依赖安装标准。HyperAgent 负责把 manifest 解析结果转换为其参数。

概念映射如下：

| Agent manifest / Runtime 结果 | `create_deep_agent(...)` 参数 | 原则 |
|---|---|---|
| `name` | `name` | 同时是 `task` 可发现的子 Agent 名称 |
| `model: inherit` 或覆盖模型 | `model` | 解析为实际模型对象，不依赖隐式继承 |
| Markdown 正文 + 用户任务包装 | `system_prompt` | prompt 说明如何使用已经注入的资源，不凭空授予资源 |
| 过滤且已授权的 native/builtin/MCP 工具 | `tools` | 只能是有效候选池的子集 |
| `skills.bundled`、`skills.external` 的只读路由 | `middleware` | 由 Skills middleware 暴露，而不是把 Skill 当作普通 tool |
| `max_turns` | `middleware` | `AgentTurnLimitMiddleware` 负责稳定中止 |
| 有效权限及审批规则 | `permissions`、`interrupt_on` | 必须已与父/平台边界求交集 |
| 受限文件视图与私有挂载 | `backend` | 子 Agent 使用隔离/受限 Backend |
| 嵌套 Agent 声明 | `subagents` | 当前固定为空，禁止递归委派 |
| 运行状态持久化 | `checkpointer` | 仅由 Runtime 管理，不允许 manifest 控制 |

概念代码如下。参数名以实际 DeepAgents 安装版本为准：

```python
child = create_deep_agent(
    name=resolved.name,
    model=resolved.model,
    tools=resolved.tools,
    system_prompt=resolved.system_prompt,
    middleware=resolved.middleware,
    backend=resolved.backend,
    permissions=resolved.permissions,
    interrupt_on=resolved.interrupt_on,
    subagents=[],
    checkpointer=runtime_checkpointer,
)
```

自动委派时，本次勾选的每个专家都作为父 Agent 的 `task` 目标注册：

```python
parent = create_deep_agent(
    model=parent_model,
    tools=parent_tools,
    system_prompt=parent_prompt,
    subagents=[
        {
            "name": resolved.name,
            "description": resolved.description,
            "runnable": child,
        }
        for resolved, child in selected_specialists
    ],
    # 其余参数由主 Run 自己的已冻结配置决定。
)
```

父 Agent 始终保留自身模型、工具、Backend 和对话上下文。`description` 只用于帮助父模型决定是否调用 `task`；它不强制委派，也不把父 Agent 替换成子 Agent。默认关闭 Deep Agents 的 `general-purpose` 工人；Settings → Agents 打开后才会插入。

direct 模式则以同一个 `resolved` 结果直接创建顶层 Agent，不把它再注册为自身的 `task` 子 Agent。

## 8. 当前子 Agent 的强制安全边界

V2 委派子 Agent 采用父 Run 授权与 Agent 声明的交集：

- 项目读、写、编辑、删除和 shell 必须同时满足父 Run 权限及 `capabilities.native.allow/deny`；父级 deny 不可提升，interrupt 仍需审批。
- 对话状态独立，项目目录共享；使用带权限检查的本机后端，所需 Skill/script 路径保持文件工具只读挂载。
- 内建工具和 MCP 仅暴露该 Agent 已解析、获准的工具，不旁路继承父会话中未声明的工具；已配置 MCP 的按需加载行为不变。
- 子 Agent 调用在执行前再次检查有效工具范围；父级批准 task 不代表批准后续写文件或执行命令。
- 并行任务使用各自输出目录，返回产物路径与校验结果，避免主 Agent 再次传输和写入完整文件。
- `subagents=[]`，不允许递归委派。
- 外部 manifest 不能配置 `backend`、完整 `permissions`、`interrupt_on`、基础 middleware、checkpoint 或嵌套子 Agent。

manifest 是资源请求，不是授权凭证。声明 `write_file` 不会越过父级写权限。宿主 `execute` 不是沙箱，文件工具只读规则不限制 shell 的真实访问能力；本阶段不新增沙箱。历史 Run 快照保持原有装配行为。

## 9. Agent 包安装语义

Agent 包可以包含如下目录：

```text
industry-intelligence/
├── AGENT.md
├── skills/
│   └── evidence-grading/
│       └── SKILL.md
├── scripts/
│   └── normalize_sources.py
├── templates/
└── references/
```

安装 Agent 包时：

1. 校验文件树、frontmatter、资源路径和来源信息。
2. 将整个包保存到 Agent 自己的作用域目录（builtin/global/project 的 Agent 目录）。
3. `skills.bundled` 和 `scripts.bundled` 只通过该 Agent 的私有根目录解析。
4. 不向 global/project Skill catalog 写入记录，不覆盖同名 Skill，不创建 MCP 配置，不写入密钥。
5. 卸载 Agent 时，私有 bundle 随 Agent 一并移除；其他全局或项目资源不受影响。

包内脚本“存在”不等于“可执行”。外部 V2 Agent 必须声明 `execute`，并满足父 Run 的执行权限和审批要求，才能通过 runtime 提供的 Agent 资源路径运行脚本；不可凭脚本声明自行升级权限。

## 10. 诊断与用户可见性

启动前应将解析结果以结构化诊断记录到 Run：

| 情况 | 结果 | 建议诊断 |
|---|---|---|
| required MCP 未安装/未启用/不可信 | 拒绝启动 | 缺少 `industry-context.search`，并说明原因 |
| preferred MCP 或 Skill 缺失 | 降级启动 | 未加载可选资源，列出后备策略 |
| required MCP 缺少指定工具 | 拒绝启动 | `industry-context` 未暴露 `search` 工具 |
| manifest 试图请求超出策略的工具 | 拒绝或明确剔除 | 平台禁止子 Agent 使用 `write_file` |
| bundled 路径越界/符号链接危险 | 拒绝安装或启动 | 指出不安全路径，不读取其内容 |

诊断不得泄露 MCP 密钥、完整敏感配置或工具参数。Timeline 应展示“已挂载资源”和“降级原因”，而不是把内部 prompt 或 secret 输出到 UI。

## 11. 实施原则与待决项

### 11.1 已达成的设计原则

1. **提示词不注入资源**：提示词只能指导模型使用已挂载工具、MCP 和 Skill。
2. **外部 Agent 不能自我提权**：manifest 只能收窄或请求；最终策略由 Runtime 判定。
3. **不自动安装外部依赖**：MCP、global/project Skill 和凭据必须由用户/App 显式管理。
4. **包内资源私有**：bundled Skill/script 不污染 global/project 命名空间。
5. **默认可分享**：最小 Agent 使用必填的 v2 身份字段和 prompt；具体环境依赖是可选增量。
6. **统一资源模型**：内置 Agent 与外部 Agent 都使用 v2 清单；资源 ID 的解析和授权边界一致。
7. **Run 可复现**：所有解析和授权结果在 Run 边界冻结。

### 11.2 仍需决定的事项

1. 是否为环境 MCP 增加“允许被 Agent 独立挂载”的显式管理员策略，防止所有已安装 MCP 都可被第三方 Agent 请求。
2. bundled script 的可信执行模型。当前不应把 Agent 包内任意代码自动视为安全；完整 OS 沙箱和第三方代码信任评级应独立设计。
3. CLI 是否作为独立的一等资源：需要注册表、版本、参数 schema、工作目录策略、审批和可执行文件信任校验；不能退化为任意 shell 字符串。

## 12. 结论

v2 的核心不是给 Agent 更多权限，而是把资源来源和授权责任讲清楚：

```text
最小 Agent：身份 + 委派描述 + prompt
可选增强：筛选已继承工具 + 请求已注册 MCP + 引用环境 Skill
真正自带：仅限 Agent 私有 bundle
最终决定：永远由 HyperAgent Runtime 的权限、信任和快照解析做出
```

这使外部 Agent 可以轻量分享，也使 App 对 MCP、凭据、文件访问和子 Agent 权限保持集中控制。
