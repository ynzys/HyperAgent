# RunEvent 当前合同

> 复核日期：2026-08-10。本文只描述当前实现可依赖的公开 Run 事件合同；DeepAgents / LangGraph 原始事件结构不属于前端合同。

## 公开事件边界

`GET /runs/{id}/events` 通过 SSE 回放持久化事件。前端只消费这些稳定事件名：

| kind | 用途 | 是否进入会话正文 |
|---|---|---|
| `runtime` | Runtime 阶段提示 | 否 |
| `assistant_delta` | 助手可见文本增量 | 是 |
| `context_compacted` | 自动上下文压缩发生 | 否 |
| `context_summary` | 自动压缩摘要已记录 | 否 |
| `tool.started` | 工具调用开始 | 否 |
| `tool.completed` | 工具调用完成 | 否 |
| `tool.failed` | 工具调用失败 | 否 |
| `approval_required` | 需要用户审批 | 否 |
| `approval_resolved` | 审批已批准或拒绝 | 否 |
| `capability.snapshot.updated` | 能力快照 revision 更新 | 否 |
| `completed` | Run 正常完成 | 否 |
| `error` | Run 失败 | 否 |
| `cancelled` | Run 被取消 | 否 |
| `end` | SSE 回放结束帧，不入库 | 否 |

## 内部事件边界

`tool_interrupt` 是 Runtime Adapter 给 `RuntimeService` 的内部控制信号，不是新的公开持久事件。

新 Run 遇到 DeepAgents native tool interrupt 时，服务层会：

1. 持久化 Approval；
2. 将 Run 标记为 `waiting_approval`；
3. 写入公开 `approval_required` 事件；
4. 在用户决策后写入公开 `approval_resolved` 事件。

历史数据库里可能已有旧的 `tool_interrupt` 事件；前端不应依赖它。

## Approval 事件 payload v1

`approval_required` 与 `approval_resolved` 使用同一个公开 payload 外壳：

```json
{
  "version": "run_event.v1",
  "approval": { "...": "Approval public API object" },
  "tools": [
    {
      "index": 1,
      "name": "read_file",
      "summary": "read_file path=/README.md",
      "details": [
        { "label": "path", "value": "/README.md" }
      ]
    }
  ],
  "status": "pending",
  "decision": "approve"
}
```

- `approval` 保留完整公开 Approval 对象，用于生命周期恢复与按钮状态；其中 `action_payload.interrupt` 仍保存原始 DeepAgents interrupt，用于 resume。
- `approval.action_payload.tool_summaries` 保存与 `tools` 同形状的安全摘要，用于刷新页面后继续展示审批明细。
- `tools` 是前端 Timeline 优先消费的稳定工具摘要，不需要读取 `approval.action_payload.interrupt`。`summary/details` 只包含工具名、路径、offset、limit、glob pattern、command 等安全可读字段，并做长度截断。
- `decision` 只在 resolved 事件中出现。

## Tool 事件 payload v1

真实工具执行由 Runtime 受控生产者转换为公开 Run 事件，payload 只放稳定摘要，不暴露原始参数、文件内容或密钥。

`tool.started`：

```json
{
  "version": "run_event.v1",
  "tool": { "name": "read_file", "source": "deepagents.native" },
  "call": { "id": "langchain-tool-run-id", "index": 1 },
  "input": { "summary": "object keys: file_path" }
}
```

`tool.completed`：

```json
{
  "version": "run_event.v1",
  "tool": { "name": "read_file", "source": "deepagents.native" },
  "call": { "id": "langchain-tool-run-id", "index": 1 },
  "duration_ms": 12.3,
  "output": { "summary": "object keys: path, truncated" }
}
```

`tool.failed`：

```json
{
  "version": "run_event.v1",
  "tool": { "name": "execute", "source": "deepagents.native" },
  "call": { "id": "langchain-tool-run-id", "index": 2 },
  "duration_ms": 4.8,
  "error": { "code": "RuntimeError", "message": "permission denied" }
}
```

## 当前限制

DeepAgents native tool path 优先使用 LangChain callbacks 产出 `tool.started` / `tool.completed` / `tool.failed`。带 interrupt 的首次审批请求仍只产生 approval 事件；工具三段事件表示审批通过后的真实执行，或无需 interrupt 的真实工具执行。

如果某个 provider/runtime 路径没有提供可靠 callback，不应合成假的 terminal 事件；宁可缺失工具三段日志，也不要把审批请求误标记为工具已执行。
