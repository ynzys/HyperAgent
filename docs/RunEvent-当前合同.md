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

`tool_interrupt` 是 Runtime Adapter 给 `RuntimeService` 的内部控制信号，不是新的公开持久事件。新 Run 遇到 DeepAgents native tool interrupt 时，服务层会：

1. 持久化 Approval；
2. 将 Run 标记为 `waiting_approval`；
3. 写入公开 `approval_required` 事件；
4. 在用户决策后写入公开 `approval_resolved` 事件。

历史数据库里可能已有旧的 `tool_interrupt` 事件；前端不应依赖它。后续真实工具 provider 应直接产出 `tool.started` / `tool.completed` / `tool.failed`。

## Approval 事件 payload v1

`approval_required` 与 `approval_resolved` 使用同一个公开 payload 外壳：

```json
{
  "version": "run_event.v1",
  "approval": { "...": "Approval public API object" },
  "tools": [
    { "index": 1, "name": "read_file" }
  ],
  "status": "pending",
  "decision": "approve"
}
```

- `approval` 保留完整公开 Approval 对象，用于生命周期恢复与按钮状态。
- `tools` 是前端 Timeline 优先消费的稳定工具摘要，不需要读取 `approval.action_payload.interrupt`。
- `decision` 只在 resolved 事件中出现。

## 当前限制

DeepAgents native tool path 当前能稳定产生 approval 事件，但并不保证每一次真实工具执行都会有完整 `tool.started/completed/failed` 三段事件。这个缺口留给后续 Capability / Tool provider 标准化阶段补齐。
