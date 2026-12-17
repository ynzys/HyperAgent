# HyperAgent 结构化 Tool 包保留与低频使用方案

状态：方案讨论稿，尚未实施。

## 背景与目标

HyperAgent 当前支持 schema v2 `tool.json` 格式。工具包用 JSON Schema 描述模型可调用的具名工具，再把结构化输入交给固定 CLI 命令执行。它支持独立安装的全局/项目工具包，也支持随 Agent 包安装的结构化工具目录。

本方案建议保留该格式及现有兼容能力，同时降低它在新 Agent、新集成和日常使用中的默认优先级。目标是避免不必要地扩展 HyperAgent 专用格式，同时继续支持已有工具包和确有需要的本地结构化 CLI 场景。

## 保留范围

以下功能继续有效：

- Tool Settings 中注册普通 CLI，以及管理注册项的信任、启用、查看和删除。
- Agent 引用已注册的 CLI。
- Agent 包内通过 `tools.bundled` 引用直接 CLI 文件。安装 Agent 时，CLI 文件随 Agent 包复制。
- schema v2 `tool.json` 结构化工具包，包括独立安装和 Agent 内嵌形式。
- MCP、Skill、Agent 自带脚本、`execute` 和现有内置能力。
- `BuiltinToolCatalog`、`ToolBundle` 及现有内置能力管理机制。

本方案不安排格式迁移、包删除、API 移除或 manifest 字段弃用。已有配置和已安装包继续按当前逻辑工作。

## 后续采用原则

- 外部服务或需要跨 Agent、跨项目复用的结构化接口，优先使用 MCP。
- 简单本地命令优先使用已注册 CLI 或 Agent 自带 CLI。
- 只有在本地 CLI 确实需要具名操作、JSON Schema 参数约束，且 MCP Server 的部署成本不合适时，才新建 `tool.json` 包。
- Capability Builder 可以保留 Tool 包管理能力，但不应在通用 Agent 示例或默认方案中主动推荐它。用户明确需要本地结构化工具时再采用。
- 不为低频格式增加新的安装来源、manifest 字段或专属运行路径。遇到新需求时先确认现有 MCP、CLI、脚本或 Skill 能否满足。

## 不使用时的系统影响

### Run 时的运行开销

普通 Run 不会因为格式受支持就启动 Tool 包中的 CLI。结构化包只有在用户选择它，或 Agent 声明并解析到它时，才会进入 Run 的工具装配和调用链。

Tool Settings 刷新工具目录时仍会扫描已安装条目、解析 manifest 并检查信任和启用状态。Agent 目录解析也会验证 `tools.bundled` 中的结构化目录。因此，安装包数量增加时，目录读取和校验会产生少量开销，即使某次 Run 没有调用这些包。

Capability Builder 当前声明 `builtin:tool-management`。运行该 Agent 时，它会获得 Tool 包管理工具定义，即使当次任务不需要创建或安装 Tool 包。普通聊天和未启用该能力的 Agent 不会因此获得同一组管理工具。

### 长期维护成本

保留格式意味着继续维护 `tool.json` 解析、JSON Schema 校验、固定 CLI runner、安装与信任状态、Tool Settings、API、Capability Builder 指引和相应测试。低频使用不会自动消除这些兼容和安全维护责任。

HyperAgent Tool 包对 CLI 输入做结构化校验，但不会创建操作系统沙箱。被信任并执行的代码仍以 HyperAgent 当前用户权限运行。低频使用减少常态运行影响，不会减少工具包本身的权限边界。

### 保留带来的收益

- 已安装包和已有 Agent manifest 不需要迁移，兼容性风险低。
- 本地 CLI 可以获得具名工具和结构化参数，Agent 不必完全依赖 `args: string[]` 和 CLI 帮助文本。
- 对单机、单项目且不希望部署 MCP Server 的小型集成，仍可使用现有包格式。
- 将来若出现明确需求，可以继续使用已有实现，无需重新设计本地 CLI 描述协议。

### 低频采用的代价

- 系统仍需保留一套专有格式和管理界面，整体概念数量不会因“不常用”而减少。
- 工具包和 Agent manifest 可能长期存在两种工具声明方式，维护者需要持续理解两者差异。
- 没有实际使用经验时，格式的文档、测试和安全边界仍需维护，难以通过真实案例检验易用性。
- 新作者可能看到 Tool Settings 或 Capability Builder 的入口后，把它误认为默认扩展路径。

## 建议的使用控制

1. 保持当前格式解析和执行行为，不做破坏性改动。
2. 在新 Agent 模板、普通 Agent 作者指南和自动生成示例中，将 MCP、普通 CLI、脚本和 Skill 放在优先位置。
3. Tool 包创建指南保留为高级用法，并明确它适用的场景及同 MCP、CLI 的边界。
4. Capability Builder 保留 `builtin:tool-management` 及其现有功能，不在本方案中调整内置能力接口。
5. 通过实际安装与使用情况观察它是否带来持续价值。只有未来决定删除时，才单独设计存量盘点和迁移方案。

## 实现位置与现状参考

- `backend/app/tool_packages.py` 同时实现普通 CLI 注册和结构化包解析、安装、状态管理及执行。
- `backend/app/agents.py` 解析 `tools.external` 和 `tools.bundled`，并验证结构化 Tool 目录或直接 CLI 文件。
- `backend/app/service.py` 解析 Agent 资源并为 Run 装配 CLI、结构化 Tool、MCP 和内置工具。
- `backend/app/main.py`、`backend/app/resource_management.py` 和 `frontend/src/ToolSettings.tsx` 提供管理 API、Agent 管理工具和设置界面。
- Capability Builder 的 Agent 指引、Skill 指引、结构化工具包指南、相关设计文档和测试共同描述当前格式。
