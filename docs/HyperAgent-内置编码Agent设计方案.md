# HyperAgent 内置编码 Agent 设计方案

状态：设计方案，尚未开发。

## 1. 目标

在 HyperAgent 现有 Agent Profile 与 Runtime 框架内提供一个内置编码专家。它使用 HyperAgent 的模型配置、Run 生命周期、项目工具、权限与审批、取消和 Timeline，不另起编码 Agent 运行时。

首期目标是让用户可以直接运行编码专家，也可以让主 Agent 在需要时委派编码任务给它。编码专家需要理解项目、实施改动、运行适当验证，并准确汇报结果。

首期不包括 GitHub PR 自动创建、远程编码沙箱、后台 CI 跟进、独立长期编码会话或编码 Agent 内部的递归子 Agent 编排。

## 2. 设计结论

首期交付一个发行内置的 `coding-agent` Profile。Profile 使用 `AGENT.md` 声明角色、能力依赖和执行约束，使用 bundled Skills 提供按需加载的编码工作流。运行时仍由 HyperAgent 编译和执行。

Profile 支持现有两种运行方式：

- `direct`：编码 Agent 成为本次 Run 的主执行者，适合用户明确要求它负责完成编码任务。
- `delegate`：原主 Agent 保留主导权，通过 `task` 调用编码 Agent，适合需要综合规划、工具调用或结果整合的任务。

这里的能力组合通过委派完成。主 Agent 与编码专家保留各自的指令和工具集合，子 Agent 的能力仍受父 Run 权限约束。首期不把两个 Agent 的提示词和所有工具压平成一个 Agent。

## 3. 与现有 HyperAgent 机制的映射

| 设计部分 | HyperAgent 现有机制 | 首期处理 |
| --- | --- | --- |
| Profile 发现 | 发行目录、全局目录、项目目录及同名覆盖 | 放在发行 Agent 目录中，作为内置 Agent 自动发现 |
| Agent 指令 | `AGENT.md` frontmatter 和 Markdown 正文 | 描述编码角色、工作顺序、限制和交付格式 |
| 按需知识 | Agent bundled Skills | 提供仓库探索、实现与验证、代码审查等方法 |
| 模型 | Run 的模型 Profile 和 Agent model selection | 默认继承 Run 模型，不在包文件中放凭据 |
| 文件与命令 | 原生文件工具与 `execute` | 只申请编码任务所需工具，最终集合由 Run 权限过滤 |
| 专家委派 | Deep Agents `task` 与现有 Agent Profile snapshot | delegate 模式复用现有链路 |
| 运行与审计 | Run、Approval、工具事件、Timeline、取消和恢复 | 完全复用现有合同 |
| 子 Agent 并行工作区 | 当前没有通用隔离工作区合同 | 首期不并行启动多个写入者，后续另立工作区能力设计 |

Agent 资源模型已覆盖发行内置 Profile、用户覆盖项、依赖解析、内容哈希和 Run 快照。[Agent 资源模型与装配设计](HyperAgent-外部Agent资源模型与装配设计.md)

## 4. Profile 资源布局

建议资源布局如下：

```text
backend/app/agents/coding-agent/
├── AGENT.md
└── skills/
    ├── repository-exploration/
    │   └── SKILL.md
    ├── implementation-and-validation/
    │   └── SKILL.md
    └── code-review/
        └── SKILL.md
```

目录和文件名是方案建议，实施时应遵守现有 Agent manifest 与内置资源打包规则。

### 4.1 `AGENT.md` 职责

Profile 正文保持精炼，集中说明：

- 负责当前项目中的代码理解、缺陷修复、功能实现、有限范围重构和变更审查。
- 先调查再编辑，读取项目已有说明和适用的 `AGENTS.md`。
- 先确认改动边界，避免无关重构。
- 使用本次 Run 实际可用的工具，不声称使用未装配的工具或依赖。
- 运行与变更相符的验证，并区分通过、失败和未运行。
- 最终提供变更摘要、关键文件、实际验证结果和遗留问题。

Manifest 的 capability 声明是能力请求，不是授权凭据。编码专家不得提升父 Run 的文件、命令、网络或 MCP 权限。

### 4.2 Bundled Skills

首期建议三项 Skill：

1. **Repository exploration**：如何阅读仓库结构、查找实现入口、跟踪调用方并识别项目约束。
2. **Implementation and validation**：如何形成小而完整的改动，按仓库约定执行测试、构建或静态检查。
3. **Code review**：如何审查 diff、兼容性、错误路径、权限边界和验证覆盖。

每个 Skill 只在任务需要时加载。项目自带规则优先于通用 Skill 内容。比如仓库指定工程虚拟环境时，应使用该环境，不得把系统 Python 的结果当作项目验证结果。

## 5. 工具与权限

编码工作通常需要读取、搜索、修改项目文件以及执行验证命令。建议 Profile 申请下列工具：

| 工具 | 用途 | 约束 |
| --- | --- | --- |
| `ls`、`glob`、`grep`、`read_file` | 探索仓库和读取实现 | 受 Run 文件读取权限控制 |
| `write_file`、`edit_file` | 创建和修改代码 | 受 Run 文件写入权限和审批策略控制 |
| `delete` | 仅在任务确实要求清理文件时使用 | 可考虑首期不申请，缩小能力面 |
| `execute` | 运行测试、构建和其他开发命令 | 受 Run 执行权限和审批策略控制 |
| `write_todos` | 维护中大型任务的步骤 | 复用 Deep Agents 现有任务清单能力 |

首期不申请 `task` 给编码 Profile，因为现有 Agent manifest 明确不支持 Profile 内部递归委派。MCP 和 Web 能力也不默认加入。需要这些能力的任务应由 Run 明确装配并经过现有信任和权限检查。

HyperAgent 的文件 backend 可以限制文件工具访问范围，但本地 Shell 不是 OS 级沙箱。Controlled access 下的工具审批也不能把任意命令变成隔离执行。因此，对不可信仓库或需要强隔离的执行，后续应增加真正的 workspace execution backend，而不能依赖 Agent 指令或虚拟根目录代替隔离。

## 6. 两种运行模式

### 6.1 direct

用户直接选择 `coding-agent` 后，编码 Profile 是本次 Run 的主执行主体。它使用 HyperAgent 的 Run 状态机和批准链路，但主 Agent 的系统提示词、工具集合和调度逻辑不会自动合并进来。

Profile 依赖的工具需在本次 Run 中可用，并与项目权限策略求交。Profile 指令可以要求 Agent 采用某种工作方式，但不能让未授权工具变得可用。

### 6.2 delegate

用户在 delegate 模式允许主 Agent 调用 `coding-agent` 后，父 Agent 继续负责综合规划和结果整合。它通过现有 `task` 机制委派边界清楚的编码工作，子 Agent 返回结论、变更和验证信息。

当前委派模型只有一层，Agent Profile 不能再调用其他 Profile。首期继续沿用此限制。代码审查与测试先作为编码 Agent 自己的阶段和 Skills，不另外创建 reviewer/tester 子 Agent。

### 6.3 主 Agent 与编码专家的能力合并语义

能力层次应保持清楚：

- 父 Run 决定权限上限和可用能力池。
- 主 Agent 只使用本身装配的指令与工具。
- 编码 Agent 使用它自己的指令与获准工具子集。
- 父 Agent 可通过 `task` 请求编码专家工作并整合结果。

这形成协作能力上的组合，不是把所有工具和系统提示词展平到一个 Agent。该边界可让 direct 仍表示“专家成为本次主 Agent”，delegate 仍表示“主 Agent 调度专家”。

## 7. 编码工作流

编码 Agent 应执行可扫描、可验证的流程：

1. **澄清任务边界**：确认目标、预期行为和不应触及的范围。只有关键歧义会改变实现时才提问。
2. **调查代码**：阅读项目说明、相关代码和测试，识别真实入口、调用方和已有约束。
3. **评估影响**：根据仓库要求，在改动符号前完成 GitNexus impact；发现高风险时先向用户说明影响，再决定是否继续。查明相关文件中的本地规则。
4. **计划变更**：给出简短、可验证的实施步骤。小型修复无需冗长计划。
5. **实施改动**：复用现有组件、API 和代码风格，控制 diff 范围。
6. **验证改动**：运行适用的检查，检查 diff 和错误输出。没有执行的项目明确标为未运行。
7. **交付结果**：说明改动、文件、验证结果和未解决事项。只有成功的工具返回才能作为成功证据。

仓库级 Agent 指令包含“修改符号前做 impact”“提交前 detect changes”等要求。编码 Agent 的 Skill 应提醒它遵守这些要求；如果任务没有提交，提交前的检查不应被错误描述为已执行。

## 8. Run 快照与事件

沿用现有 Agent snapshot，记录 Profile 来源、版本、内容 hash、能力依赖和解析结果。排队后 Profile 更新不应改变已创建 Run 的执行内容，恢复和重试继续使用同一快照。

复用现有事件：

- `agent_loaded` 表示 Profile 装配，记录 Profile 标识、版本/hash、模式、工具数和依赖降级项。
- `task` 工具事件表示父 Agent 委派事实，并标明 `subagent_type`。
- 文件、Shell、MCP 和其他工具继续使用已有 `tool.started`、`tool.completed`、`tool.failed` 及 Approval 事件。
- 子 Agent 事件继续归属父 Run，使用现有 Timeline，不创建平行事件体系。

## 9. 阶段规划

### 阶段 0：收敛首期产品范围

- 将首期定义为当前项目内的本地编码任务。
- 明确 direct 和 delegate 都是支持入口。
- 明确首期不包含 Profile 嵌套委派、自动 PR、远程执行和后台 CI 监控。
- 确认编码 Agent 默认只在用户选择或本次 Run 明确允许委派时出现。

### 阶段 1：实现内置 Profile 和 Skills

- 新增发行内置 `coding-agent` Agent 包。
- 采用现有 manifest schema，不新增配置字段或独立注册系统。
- 加入 Profile 正文和三项 bundled Skills。
- 声明必要工具，控制首期工具范围。

### 阶段 2：接入 direct 与 delegate

- 让 Composer 可按现有 Agent 机制直接运行该 Profile。
- 让 delegate Run 可以将该 Profile 纳入可委派列表和冻结快照。
- 验证调用时 Profile、模型、工具及能力依赖解析正确。
- 复用现有取消、审批恢复、错误和 Timeline 流程。

### 阶段 3：验证实际编码任务

使用代表性任务验证不同复杂度，例如小缺陷修复、功能实现、受控重构和代码审查。比较 direct 与 delegate 在任务路由、上下文、修改质量、验证完整性、取消和审批上的表现。

先根据结果调整 Profile 和 Skills。只有证据表明是 Runtime 能力缺口时，才安排 Runtime 改造。

### 阶段 4：独立设计工作区隔离

若真实场景需要并行编码或保护主工作目录，新增可复用的 workspace/worktree 能力。需设计创建、基线记录、变更检查、取消清理、失败恢复、用户接管和合并路径。它应属于 Runtime/workspace 层，供其他 Agent 复用。

### 阶段 5：评估编码 Agent 内部委派

只有在单 Agent 流程已经验证仍有明显并行或职责隔离收益时，再扩展嵌套委派。扩展前必须设计：

- 可调用 Profile 白名单和最大层级。
- 总子任务数量、轮数或调用预算。
- 父子权限逐层收窄和模型配置继承。
- 并行任务的独立工作区和冲突处理。
- 事件归属、Timeline 展示、取消传播、审批恢复和重试语义。

该阶段是 Agent orchestration/runtime 能力，不应通过放宽 manifest 任意字段来实现。

### 阶段 6：评估软件交付集成

在本地编码闭环稳定后，再决定是否增加 Git 分支、PR 创建与审查、CI 状态读取和失败跟进。GitHub 凭证、仓库权限、写操作审批和长时后台任务都需要独立设计。

## 10. 首期验收条件

- 内置 Agent 能在 Agent Catalog 中被发现，遵守发行资源覆盖和 Run 快照语义。
- direct 模式下 Agent 能调查、修改和验证项目任务。
- delegate 模式下主 Agent 能调用它并综合其结果。
- 工具集合受到父 Run 授权与策略限制，Agent Profile 不能提升权限。
- Approval、取消、恢复、失败和 Timeline 继续使用现有 Run 合同。
- 结果能准确区分已通过、失败和未执行的验证。
- 首期不会并行让多个 Agent 写入同一个项目目录。
- 对本地 Shell 不构成沙箱的限制有清晰产品边界。

## 11. 风险与开放决策

### 11.1 默认是否允许自动委派

建议不自动扩大所有会话的委派集合。保持现有 Composer/Run snapshot 语义，由用户选择允许主 Agent 调用编码专家的 Run。direct 仍可单独选择。

### 11.2 是否默认申请删除工具

删除能力不是大部分实现任务的必需项。建议首期默认不申请 `delete`，清理需求可在任务确实需要时通过现有工具和权限流程处理。实施时需核对 manifest 声明与 Runtime 实际工具暴露能力。

### 11.3 是否默认启用 `write_todos`

当前 Deep Agents 运行时会装配任务清单能力。编码 Profile 可在工作流中使用，但不应要求每项小任务都写清单；由任务规模决定。

### 11.4 编码记忆

如果后续需要“记住项目架构与团队习惯”，首期应先使用仓库已有文档、`AGENTS.md` 和项目 Skills 作为可审查的上下文。跨 Run 的自由增长记忆需另行设计来源、过期、冲突和用户编辑机制，本方案不把它混进编码 Agent 首期。

## 12. 参考实现位置

- [Agent Profile 资源管理](../backend/app/agents.py)
- [Agent Profile manifest 规范](../backend/app/agents/capability-builder/skills/hyperagent-resource-authoring/references/agent-manifest.md)
- [Deep Agents Runtime 装配](../backend/app/runtime.py)
- [Run 与 Agent snapshot 装配](../backend/app/service.py)
- [M5 专家 Agent 详细设计](HydroAgent-M5-专家Agent详细设计.md)
- [M5 专家 Agent 实施计划](HydroAgent-M5-专家Agent实施计划.md)
- [能力扩展研发指南](HyperAgent-能力扩展研发指南.md)
