# HydroAgent 结构化本地工具设计

状态：已实现。本文记录独立工具包和 Agent 随包工具的合同、运行时边界及桌面管理入口。当前实现以本文和 `skills/hyperagent-agent-authoring/references/manifest.md` 为准。

## 1. 目标

- Agent 可声明引用已安装的项目级或全局本地工具。
- Agent 包可携带工具包，随 Agent 一起安装、更新和移除。
- 工具以 JSON Schema 向模型描述参数，运行时严格验证参数。
- 两种来源最终转成现有 `ToolBinding` 并进入 `ToolBundle`、Run 事件、审批和取消生命周期。
- 本地工具只在项目运行时可用，并受项目 `execute` / `run_agent_script` 策略和工具审批约束。
- 旧版 Agent、旧 Run 快照、MCP Server 和现有内置工具保持原有行为。

## 2. 资源与运行时边界

```text
Independent Tool Manager ─┐
                          ├─> ToolPackage resolver ─> ToolBundle ─> DeepAgents
Agent package tools ──────┘                         └─> Run events / approval / cleanup
BuiltinToolCatalog ─────────────────────────────────┘
McpAdapter ──────────────────────────────────────────┘
```

`ToolBinding` 和 `ToolBundle` 是统一运行时注册与生命周期合同。`BuiltinToolCatalog` 继续负责应用源码中静态注册的 `builtin:*` 能力，不负责扫描或导入第三方 Python 模块。独立工具管理器只负责包目录、安装来源、校验和启用状态。AgentManager 继续负责 Agent 包及其资源声明。MCP 继续由 McpManager 与 McpAdapter 管理。

两个入口表达资源归属。独立工具安装到全局或项目工具目录，可由多个 Agent 引用。随 Agent 打包的工具属于该 Agent 的不可变资源。两者使用相同 `tool.json`、Schema 校验器和运行适配器。

## 3. 工具包格式

```text
<tool-id>/
  tool.json
  scripts/handler.py
```

`tool.json` 使用 `schema_version: 1`，包含稳定 ID、版本、描述和工具列表。每个工具定义名称、描述、`input_schema` 与包内 `.py` handler 路径。Schema 使用 JSON Schema Draft 2020-12，运行时拒绝远程 `$ref`、未知字段、重复名称和无效 schema。内部工具名使用包命名空间，传给模型时映射为不超过 64 个字符的稳定名称。

Handler 通过 stdin 接收 `{ "tool": "<name>", "arguments": { ... } }`，stdout 返回一个 JSON 值。诊断信息写入 stderr。Runner 使用参数数组和 `shell=False`，支持每个工具单独设置 1 至 1800 秒硬超时（默认 120 秒）、取消、1 MiB 输入限制、256 KiB stdout/stderr 限制和 64 层 JSON 嵌套限制，并在 Run 结束时清理子进程。Agent 随包工具的 handler 可通过产品前缀的 `PROJECT_ROOT` 和 `AGENT_ROOT` 环境变量读取本次项目工作区与冻结后的 Agent 包目录。

## 4. Agent 清单扩展

在 `schema_version: 2` 中增加可选字段，旧清单无需迁移：

```yaml
tools:
  external:
    requires: [project/video-renderer]
    prefers: []
  bundled:
    - tools/video-plan
```

独立工具引用含作用域前缀。`project/<id>` 只解析当前项目，`global/<id>` 解析共享目录。工具包安装、启用和信任都必须满足，Agent 声明不能绕过这些状态。`bundled` 路径必须位于 Agent 目录且包含有效 `tool.json` 和 handler。

Agent 入队时冻结工具引用、包版本和内容哈希。Run 启动时将包复制到 Run 专属临时目录并校验哈希，整个 Run 使用这份副本，避免排队期间或运行期间的包更新改变正在运行的代码。Run 结束后清理副本。缺失 required 工具拒绝启动，缺失 preferred 工具降级并进入 `optional_missing`。

## 5. 安全模型

- 本地工具代码与当前用户账号同权限运行，JSON Schema 本身不构成沙箱。
- 新安装和更新的工具包默认已信任并启用，用户可在 Tool Settings 中撤销信任或停用。既有工具包继续使用保存的启用与信任状态。
- Handler 在独立 Python 子进程中以当前用户权限运行，并继承 HyperAgent 进程环境变量。JSON Schema 与子进程隔离不构成安全沙箱，环境变量中的凭证也可被工具代码读取。只安装可信来源的代码。
- 所有自定义本地工具调用沿用现有受控执行策略，默认要求审批。Full Access 遵循现有项目权限策略。
- `execute` 或 Agent 脚本权限被拒绝时，不向模型暴露自定义本地工具。
- Web Runtime 不启动本地工具 handler。Web 用户继续使用经批准配置的远程 MCP。
- 工具包不得在安装或扫描时执行；安装只校验并复制文件。
- 在 Run 中只允许包内相对 handler 路径，拒绝 symlink、reparse point、路径穿越和非 Python handler。
- 输入按 Schema 验证；输出必须是合法 JSON，超过大小、深度或时限后返回稳定工具错误。
- 不记录输入/输出正文到管理审计。Run 工具事件沿用现有摘要脱敏与审批设施。

## 6. 管理与兼容

Settings 的“本地工具”页使用全局、项目、内置工具标签。全局和项目页管理独立工具包，支持本地目录、ZIP、Git 安装及查看 Schema、来源、哈希、启用/信任、刷新和删除。内置工具页只读，左侧列出工具、右侧显示详情，可按工具名称或能力标识筛选。Agent 页继续负责随包工具，不增加重复的工具副本。

Capability Builder 的资源管理权限按 Skill、Agent、MCP 和本地 Tool 分组；本地 Tool 包管理使用独立的 `builtin:tool-management`，不随 `builtin:agent-management` 授予。

桌面聊天框提供独立的本地工具选择器，搜索包名、工具名和描述，并按包切换当前对话的可用工具。选择会保留到用户取消，后续每个 Run 都记录所选工具包和内容哈希。仅展示已安装、已信任且已启用的工具包。内置工具在设置页用于查询，不能在该页修改或删除；运行时是否可用仍取决于 Agent 能力声明和策略。MCP 仍使用服务器选择器，内置网络能力仍使用功能开关。

Runtime 只在 Agent 明确引用工具或用户显式选择工具时装配。普通聊天、旧版 Agent、MCP 和现有内置能力的默认工具集合不变。旧 Run 快照缺少新字段时解析为空集合。

## 7. 验收

- 旧 Agent 清单与既有 Agent、MCP、Builtin、BaseChat 测试保持通过。
- 无效 Schema、远程引用、越界 handler、重复工具名、未信任包均在工具调用前拒绝。
- 取消、超时、过大输出和 Run 终态会清理子进程。
- 两种工具来源具有相同模型 Schema、命名空间、ToolBundle source、审批语义和事件记录。
- 受控权限拒绝时不出现本地工具，Full Access 现有行为不变。
