# HyperAgent 能力扩展研发指南

> 状态：当前实现基线（2026-08-04）

## 1. 目标与边界

HyperAgent 是 Deep Agents 的可视化本地运行 Harness，不重建其已有的编码 Agent 工具体系。

Deep Agents 负责：

- 原生文件、搜索、编辑和执行工具：`ls`、`read_file`、`glob`、`grep`、`write_file`、`edit_file`、`delete`、`execute`。
- `task` 子 Agent。
- LangGraph checkpoint、流式执行、上下文压缩与原生 HITL interrupt/resume。

HyperAgent 负责：

- Project、Conversation、Message、Run、Approval 的产品数据和持久化。
- 选择 Project 根目录、为每一个新 Run 冻结权限策略。
- 将 Deep Agents 的真实 interrupt 映射为 Approval、SSE 事件和 UI，并将用户决策恢复给同一个 LangGraph thread。
- 展示运行状态、工具审批和上下文使用情况；不向会话正文插入内部工具调用、推理内容或压缩摘要。

不再存在自定义 `workspace.*` 工具、`ToolRegistry`、`tool_ids` 请求字段或发送前的“能力附带”步骤。模型根据用户意图，在原生工具集中自行决定是否调用工具；普通聊天不会因为工具可用而自动调用工具。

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

消息接口只接受：

```json
{
  "content": "读取 README 并说明当前结构"
}
```

客户端不能附带工具标识，也不能通过请求参数取得更高权限。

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

### 后端选择

- `filesystem`：使用 `FilesystemBackend(root_dir=project_path, virtual_mode=True)`。文件工具限制在所选 Project 根目录中，且其文件权限直接使用 Deep Agents 的 `FilesystemPermission`。
- `local_shell`：使用 `LocalShellBackend(root_dir=project_path, virtual_mode=True)`。文件工具仍以 Project 为根；但 `execute` 是真实本机 Shell，运行账户就是当前 Windows 用户，命令可访问项目外的路径、启动程序或发起网络请求。

当前版本尚未接入远程或容器沙箱。沙箱后端是将来的可选 `execution_backend` 实现，不改变 Project 权限策略和原生 interrupt/resume 语义。

### 预设

| 预设 | 后端 | 文件 | 执行 |
| --- | --- | --- | --- |
| Chat only | 无工具后端 | 不可用 | 不可用 |
| Controlled access | `filesystem` | 读取、写入均 `interrupt` | `deny` |
| Project full access | `filesystem` | 读取、写入均 `allow` | `deny` |
| Full access | `local_shell` | 读取、写入均 `allow` | `allow` |

## 4. 审批与恢复

审批不是 Run 开始前的权限申请，也不是针对“能力组”的永久授权。只有模型实际发起且策略命中 `interrupt` 的原生工具调用时，Deep Agents 才暂停。

运行时将 `state.interrupts` 持久化为 `deepagents.tool-interrupt` Approval，记录工具名和参数摘要。用户在 UI 选择 Approve 或 Reject 后，RuntimeService 将对应数量的 `{ "type": "approve" }` 或 `{ "type": "reject" }` 决策放入：

```python
Command(resume={"decisions": [{"type": "approve"}]})
```

并交回同一 thread。拒绝只影响该次实际调用，不修改 Project 策略；批准也不产生永久白名单。

## 5. 已验证路径

- 普通消息仅发送 `content`，不会自动执行工具。
- 真实 `FilesystemBackend` 的 `read_file` 调用在 interrupt 后能够恢复并完成。
- 真实 `LocalShellBackend` 的 `execute` 调用在批准前不执行，批准恢复后才执行。
- 被设置为 `deny` 的工具不暴露给模型。
- 默认 `task` 子 Agent 获得相同的工具暴露和 interrupt 配置。
- 会话区过滤工具调用、`<think>` 内容以及恢复 checkpoint 时可能重放的压缩摘要；自动和手动上下文压缩本身保持可用。

## 6. 后续扩展

Skill 和 MCP 仍遵循按需加载：先根据用户任务匹配能力，再加载相应 `SKILL.md` 或 MCP schema。它们可以向 Deep Agents 提供额外工具，但必须复用同一 Run 权限快照、事件和 Approval 恢复链路，不能绕过原生工具或产品层审计。

引入沙箱时，应新增一个 Deep Agents 原生后端适配选项，而不是重新引入 `workspace.*` 包装工具。
