# HydroAgent M5：专家 Agent 实施计划

> 状态：**Agent 基础闭环和结构化本地工具接入均已实现**；Composer 支持直接运行单选、委派多选与显式 `@agent` 指定。工具实现状态按 2026-12-13 核对。
> 关联设计：[HydroAgent-M5-专家Agent详细设计](HydroAgent-M5-专家Agent详细设计.md)。
> 目标：在 HydroAgent 现有 Tool、Skill、MCP 和 Run/Approval 基础上，增加可发现、可配置、可组合、可委派的 Agent Profile 能力。

## 1. 实施目标

M5 首版（M5a）不是重新实现 Agent Runtime，而是完成以下产品闭环：

```text
用户编写或安装 AGENT.md
  -> HydroAgent Registry 发现 Agent Profile
  -> Resolver 解析来源、作用域、依赖、权限和版本
  -> Runtime Adapter 按模式装配：
       显式运行：Agent Profile -> 顶层 Agent
       自动委派：Agent Profile -> DeepAgents SubAgent
  -> 复用现有 Run、Approval、取消、事件和 Timeline 语义
```

M5a 的 Agent 是一次性执行主体。Composer 选择的是 Conversation 的工作模式，但每个新 Run 都冻结独立的 Agent Profile 快照。通过 `task` 委派的 SubAgent 是主 Run 内的 ephemeral invocation，不新增独立 child Run、独立 checkpoint 或第二套 Timeline。

## 2. 当前实现基线（2026-09-05）

### 已完成

- `AGENT.md` 目录发现、frontmatter 解析、UTF-8/路径安全校验和资源 fingerprint。
- distribution / global / project 三层来源，以及 project > global > distribution 覆盖和删除回退。
- 本地目录安装、Git 安装、编辑、删除、Git 刷新和来源 provenance 记录的后端 API。
- `agent:<name>` 引用、Profile 解析、required/optional 依赖检查和不可变 Agent capability snapshot。
- direct 顶层 Agent 运行与 delegate `task` 多专家装配（一次 Run 可冻结多个委派 Profile）。
- Agent 与主 Agent 的 Builtin、MCP、Skill 工具集合隔离，以及模型继承/覆盖。
- Agent 脚本资源路径约束、最大轮数限制、显式运行与委派的权限/审批/取消边界复用和 `agent_loaded` Timeline 事件。
- 内置 `industry-intelligence` Agent、Settings Agent 页面、Composer 紧凑选择器（名称 + 直接运行单选 + 允许委派多选）及 delegate 模式 `@agent` 候选补全和 Run 级冻结。
- 结构化本地工具包已接入统一的 ToolBinding / ToolBundle 运行链路；支持独立安装工具包、Agent manifest 引用已安装工具包，以及 Agent 包内随包工具。
- `builtin:tool-management` 和 `builtin:agent-management` 已分开；Capability Builder 默认声明前者，用于管理可共享的独立工具包。Agent 自带工具不需要该管理能力。
- 桌面 Settings 的本地工具页包含全局、项目和内置工具标签；内置工具只读，可按名称或能力标识筛选。桌面聊天工具栏支持按工具包选择本地工具。

### 后续验收与未开始项

- AgentSettings 已支持本地目录/Git 安装、replace 确认、查看、编辑、删除和 Git 刷新；依赖状态、覆盖关系和恢复发行版本提示仍可继续完善。
- `industry-intelligence` 的真实外部网络 direct/delegate 多轮手测尚未形成稳定验收记录。
- 委派模式下 Deep Agents 的默认 `general-purpose` 工人可通过 Settings → Agents 开关控制，默认关闭；打开后才会插入通用工人。
- Agent 独立 child Run、独立历史、暂停/恢复/重试、长期状态和递归委派不属于当前 M5a 首版。
- 本地工具当前仅在 Desktop Runtime 执行。签名、OS 沙箱、Web 执行和工具市场仍未实现，不属于已交付能力。

## 3. 下一阶段可执行顺序

按以下顺序推进，前一阶段验收通过后再进入后一阶段：

1. **industry-intelligence 真实验收**：验证 direct、delegate、显式 `@agent` 与普通聊天四条路径；覆盖多轮 `web_search` / `web_open`、引用、失败、取消、审批和权限收窄。
2. **补齐 Agent 管理 UI**：完善依赖状态、覆盖关系和恢复发行版本提示；本地目录/Git 安装（URL/ref/子目录）、replace 确认和安装错误已交付。
3. **收敛单 Agent 运行合同**：补齐模型覆盖、Skill/MCP/Builtin 快照可视化、脚本资源错误、最大轮数、取消、审批和失败清理的测试与 Timeline 展示。
4. **保持默认关闭 general-purpose**：该开关已经交付；回归验证应确保委派名单只保留用户勾选的专家，且仅在 Settings → Agents 主动打开后才插入 Deep Agents 默认工人。
5. **结构化本地工具后续**：工具包安装、Agent 引用、随 Agent 打包、Runtime 装配与桌面管理已实现。后续若有需要，再单独评估签名、OS 沙箱、市场分发、Web 执行和 `coding-workspace`。

近期不要继续扩展子 Agent 框架、独立 child Run 或 Agent 市场；先用现有 direct / 多选 delegate 做真实任务验收。

## 4. 首个 Agent 选择

### 4.1 选择：网络研究分析 Agent

首个已实现的 Agent 为 **`industry-intelligence`（Research Analyst / 网络研究分析 Agent）**：

```text
agent:industry-intelligence
  -> builtin:web-access
  -> optional Skill: research-method
  -> web_search / web_open
  -> 多轮检索、阅读、比较、归纳
  -> 返回带来源和不确定性说明的结构化报告
```

### 4.2 选择理由

1. **最能验证 Agent 的本质**：它必须根据搜索结果动态决定下一步，而不是执行固定的一次调用。
2. **能验证工具循环**：至少包含搜索、打开、再搜索、交叉比较和最终汇总。
3. **能验证独立上下文**：搜索结果和页面正文留在 SubAgent 上下文中，只向主 Agent 返回最终报告。
4. **能复用现有能力**：使用已完成的 `builtin:web-access` 和可选 Skill，不需要新增 MCP Server 或第三方代码执行。
5. **风险较低**：只读、无文件写入、无 Shell、无发布操作，适合首先验证 Resolver、SubAgent、取消和审计。
6. **与现有 M4 不重复**：不直接把 `builtin:web-research` 当作黑盒报告工具，而是使用 `web_search` / `web_open` 展示一个由 Agent 自主规划的多轮工作闭环。`builtin:web-research` 仍保留为单次托管研究能力。

### 4.3 首个 Agent 的边界

首版只负责：

- 公开网页检索和页面阅读；
- 来源去重、比较和引用；
- 结论、证据和不确定性整理；
- 以最终文本报告返回主 Agent 或用户。

首版不负责：

- 登录、表单提交、发布和下载执行；
- 写入工作区；
- 调用任意外部 MCP；
- 递归创建其他 Agent；
- 跨 Run 记忆和长期研究项目。

这里的“跨 Run 记忆”指 Agent 自动提炼、维护并检索长期研究状态。HydroAgent 已支持每次 Run 加载项目根目录 `AGENTS.md`，并允许人工会话通过只读工具按需读取其他会话；这两项基础能力不提供自动提炼或长期研究项目管理。

## 5. 阶段划分

### M5-0：合同与边界冻结（已完成）

**目标**：在写代码前确定所有高扇出合同。

工作项：

- 定义 `AgentProfile`、`AgentDescriptor`、`AgentSource` 和 `AgentStatus`；
- 确定 `AGENT.md` frontmatter 与正文分工；
- 确定 `agent:<name>` capability reference；
- 确定发行、全局、项目三类来源与优先级：

```text
project > global > builtin
```

- 确定 required / optional 依赖语义；
- 确定 `model: inherit` 和显式模型覆盖；
- 确定 Composer Agent 选择作用于当前 Conversation 的后续 Run，取消选择不影响历史 Run；
- 确定 M5a 不持久化 child Run；
- 确定 Agent 不允许通过声明扩大父 Run 权限；
- 确定 M5a 不加载任意 Python/JS 作为静态 Tool。

退出条件：

- 设计文档中的 Profile、Resolver、Runtime、事件和安全边界无互相矛盾；
- 可以用 Research Analyst 描述完整的发现、解析和执行路径。

### M5-1：Agent Registry 与目录发现（已完成）

**目标**：用户可以按标准创建、安装和管理 Agent。

工作项：

- 新增 `backend/app/agents.py`；
- 实现发行源、全局源和项目源扫描；
- 复用 Skill 的安全目录检查、UTF-8 校验、frontmatter 解析和内容 fingerprint；
- 支持 `AGENT.md` 的 metadata-only discovery；
- 实现来源、版本、hash、作用域和覆盖关系；
- 支持外部复制、本地安装和 Git 安装；
- 实现删除、编辑和刷新；
- 防止用户 frontmatter 冒充 `source=builtin`；
- 保留发行源原始版本，支持恢复默认和升级比较。

验收：

- 新建 `AGENT.md` 后下一次 catalog 扫描可发现；
- 项目同名覆盖全局，全局同名覆盖发行源；
- 删除覆盖项后回退；
- 非法 frontmatter、目录越界、符号链接/reparse point 被拒绝；
- 普通聊天不会因为扫描而连接 MCP、执行脚本或调用模型。

### M5-2：Capability Resolver 与快照（已完成）

**目标**：把 Agent Profile 解析为本次 Run 的不可变能力计划。

工作项：

- `RuntimeService` 接入 `AgentManager`；
- 扩展 `capability_refs` 解析，支持 `agent:<name>`；
- 生成 `capability_snapshot.agent`；
- 记录实际生效来源、版本、manifest hash 和 profile hash；
- 解析 Agent 的 builtin、MCP、Skill 和 scripts 依赖；
- 对 required 依赖缺失返回明确错误；
- 对 optional 依赖缺失允许运行并记录降级项；
- 对 MCP 依赖执行启用、信任、作用域和项目归属二次校验；
- 确保解析结果只收窄父 Run 能力和权限。

建议快照结构：

```json
{
  "version": "agent_capability_refs.v1",
  "refs": ["agent:industry-intelligence"],
  "mode": "delegate",
  "effective_source": "builtin",
  "profile_version": "1.0.0",
  "manifest_hash": "sha256:...",
  "requested_capabilities": ["builtin:web-access"],
  "resolved_tools": ["web_search", "web_open"],
  "optional_missing": []
}
```

验收：

- required 能力缺失时 Run 不会静默降级；
- optional 能力缺失时状态可见；
- 已排队 Run 的快照可解释；
- 不允许通过 Agent Profile 获得父 Run 未授权的网络、文件或 MCP 能力。

### M5-3：Runtime Adapter 与显式运行（已完成基础闭环）

**目标**：用户可以直接把一个 Agent 当作本次 Run 的主执行主体。

工作项：

- 定义 Agent Profile 到顶层 Agent harness 或 DeepAgents `SubAgent` 的转换；
- `model` 缺省或为 `inherit` 时继承父 Run 模型；
- 编译前始终生成完整的 `model` 和 `tools` 字段；
- 解析 Agent instructions、tools、Skill 和 middleware；
- 主 Agent 与 Agent 的工具集合分别计算；
- 显式运行模式直接使用 Agent Profile 的顶层 model、instructions 和 tools，不创建 `task` 委派入口；
- 显式运行必须关闭 DeepAgents 默认 `general-purpose` SubAgent，不能仅依赖 `subagents=[]` / `None`；运行时通过 harness `enabled=False` 落实，并可用设置打开；
- 复用现有 Run 状态机、Approval、取消和错误处理；
- 记录 `runtime` 事件 `subtype=agent_loaded`。

验收：

- Composer 选择 `agent:industry-intelligence` 后直接运行；
- Agent 能看到自己的 instructions 和 `web_search` / `web_open` schema；
- 主 Agent 不会额外获得只属于显式 Agent 的工具；
- Controlled access 下网络策略仍然有效；
- 取消、超时和失败不会留下 MCP session 或 HTTP client 资源。

### M5-4：自动委派与多 Agent Profile（多选委派已完成，默认 general-purpose 可配置）

**目标**：主 Agent 可以根据 Agent description 自动委派任务。

已落地：Composer 可勾选多个专家，Run 快照写入 `profiles[]`，运行时为每个专家编译独立 `task` 目标。Deep Agents 默认 `general-purpose` 由 Settings → Agents 控制，默认关闭。

工作项：

- 将当前 Run 中 eligible 的 Agent Profile 编译为 DeepAgents `SubAgent`，仅用于自动委派模式；
- 通过 `task` 暴露 Agent 名称和 action-oriented description；
- 支持一次 Run 注册多个 Agent Profile；
- 每个 Agent 单独构造 model、instructions、tools 和 middleware；
- Agent 调用结果只返回最终报告给主 Agent；
- 记录 `task` 的 `subagent_type`、Agent Profile hash 和调用结果；
- 复用父 Run 的 Approval、取消和终态；
- 首版禁止 Agent 递归委派未在快照中声明的 Agent。

验收：

- Research Analyst 可以被主 Agent 自动选中；
- 主 Agent 可以在同一 Run 中调用多个不同 Agent；
- 独立 Agent 的中间工具结果不会污染主对话；
- Agent 调用失败能明确返回失败原因；
- 父 Run 取消时正在执行的 Agent 调用会停止；
- 主 Agent 不能调用本次快照之外的 Agent。

### M5-5：Agent 资源与 L2 脚本（基础闭环已完成，待验收）

**目标**：允许 Agent 携带资源和脚本，但不引入任意 Tool 插件。

工作项：

- 支持 Agent 目录中的 `scripts/`、模板和参考资料；
- 通过受控 `execute` 使用脚本；
- 挂载 Agent 资源路径，不扩大工作区范围；
- 复用 Skill 的资源访问和环境变量约定；
- 脚本执行继续受 PermissionPolicy、Approval、超时、取消和输出限制；
- 在事件中标注 Agent 资源来源。

验收：

- Agent 可以发现并调用自己的脚本资源；
- 脚本不能访问 Agent 根目录之外未授权的资源；
- Controlled access 下脚本执行需要审批；
- Full access 也不能突破路径和运行时限制；
- 删除或更新资源不会污染已完成 Run 的历史事实。

### M5-6：前端与手测闭环（部分完成）

**目标**：用户可以理解、选择和诊断 Agent。

工作项：

- Settings 新增 Agent 管理页；
- 展示发行、全局、项目来源和覆盖关系；
- 展示 Agent 的依赖状态、缺失能力和当前生效版本；
- Composer 增加 Agent 选择；
- 区分“直接运行 Agent”和“允许主 Agent 自动委派”；
- RunTimeline 展示 Agent 加载、task 委派和工具调用；
- 补充移动端和窄窗口布局；
- 不在普通聊天中显示完整 Agent prompt 或工具详情。

验收：

- 用户能发现 Agent 为什么可用或不可用；
- 用户能看出当前实际使用的是哪个来源和版本；
- 用户能直接运行 Agent，也能允许主 Agent 委派；
- 失败、取消、等待审批和恢复状态可解释；
- 普通聊天仍保持轻量。

## 6. 测试计划

### 单元测试

- Agent frontmatter 解析和正文读取；
- name、description、version、model、max_turns 校验；
- 目录安全与资源 fingerprint；
- 来源和作用域优先级；
- 覆盖、回退和发行版本更新；
- required / optional 依赖；
- Agent Profile 到 SubAgent spec 的转换；
- 工具集合交集和权限收窄。

### 集成测试

- Research Analyst 的 `web_search` / `web_open` 多轮工具循环；
- MCP 依赖的信任、启用和项目归属校验；
- 主 Agent 与 SubAgent 工具隔离；
- 显式运行和自动委派；
- 多 Agent Profile 注册；
- Approval、取消、超时和失败；
- 资源脚本经 `execute` 运行；
- 事件和 capability snapshot 可回放解释。

### 手测场景

1. 安装 Research Analyst，直接运行一个需要多来源比较的问题。
2. 不显式选择 Agent，让主 Agent 自动委派 Research Analyst。
3. 在 Composer 中撤销 Web Access，确认 Agent 不会静默联网。
4. 修改同名全局 Agent，确认项目 Agent 仍优先。
5. 删除覆盖 Agent，确认回退到发行版本。
6. 在研究执行中取消 Run，确认没有残留请求或任务。
7. 在 Controlled access 下验证 Agent 不会绕过网络和工具权限。
8. 普通聊天不选择 Agent，确认没有额外 Agent 或 Web 工具。

## 7. 明确不纳入 M5a

- 独立 child Run 数据模型；
- Agent 跨 Run 持久状态和热运行时；
- Agent 之间的长期协作图；
- Agent 递归无限委派；
- 任意 Python/JS 静态 Tool 插件；
- MCP OAuth、市场服务端和远程安装平台；
- coding-workspace；
- 通用浏览器自动化；
- 多租户、组织策略和云端执行。

## 8. 后续 M5b

在 M5a 稳定后，再单独评估：

- Tool 插件签名、沙箱和更细化的生命周期管理；
- Agent 资源预算（token、工具次数、时长）；
- Agent 独立暂停、恢复、重试和历史；
- Agent 市场、发布者身份和版本升级；
- coding-workspace Agent。

## 9. 完成定义

M5a 只有同时满足以下条件才算完成：

- 用户可以按标准创建或安装 Agent；
- HydroAgent 可以发现、解析、选择和装配 Agent；
- Agent 可以直接运行并自主完成多轮工具任务；
- 主 Agent 可以通过 `task` 委派 Agent；
- Agent 工具集合与主 Agent 隔离；
- 所有工具调用仍经过既有权限和审批边界；
- 依赖缺失时行为明确，不静默扩大或替换能力；
- Agent 版本、来源、hash、工具和降级信息可审计；
- 取消、失败、恢复和普通聊天行为不回归；
- 首个 Research Analyst 完成真实多轮研究手测。
