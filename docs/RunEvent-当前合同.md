# RunEvent 当前合同

> 复核日期：2026-09-18。本文只描述当前实现可依赖的公开 Run 事件合同；DeepAgents / LangGraph 原始事件结构不属于前端合同。

## 公开事件边界

`GET /runs/{id}/events` 通过 SSE 回放持久化事件。前端只消费这些稳定事件名：

| kind | 用途 | 是否进入会话正文 |
|---|---|---|
| `runtime` | Runtime 阶段提示 | 否 |
| `run.status` | 服务层持久化的运行阶段（当前为 `running`） | 否 |
| `assistant_delta` | 助手可见文本增量 | 是 |
| `assistant_reasoning` | 助手推理增量（走推理通道披露，不进入正文） | 否 |
| `assistant.segment` | 助手流式文本压缩后的正文段落 | 是（与 `assistant_delta` 同等） |
| `user.interjection` | 当前 Run 已领取的用户插话消息 ID | 否（消息正文保存在 Message 中） |
| `context_compacted` | 自动上下文压缩发生 | 否 |
| `context_summary` | 自动压缩摘要已记录 | 否 |
| `tool.started` | 工具调用开始 | 否 |
| `tool.completed` | 工具调用完成 | 否 |
| `tool.failed` | 工具调用失败 | 否 |
| `model_usage` | 一次模型调用结束后记录的供应商用量；每个 Run 可有多条，也可能没有 | 否 |
| `approval_required` | 需要用户审批 | 否 |
| `approval_resolved` | 审批已批准或拒绝 | 否 |
| `skill.loaded` | Skill 加载审计 | 否 |
| `capability.snapshot.updated` | 能力快照 revision 更新 | 否 |
| `vision_input_rejected` | 图片输入被拒绝并降级为纯文本 | 否 |
| `completed` | Run 正常完成 | 否 |
| `error` | Run 失败 | 否 |
| `cancelled` | Run 被取消 | 否 |
| `end` | SSE 回放结束帧，不入库 | 否 |

### `model_usage` payload

`model_usage` 描述单次模型调用，不代表整个 Run 的汇总。调用成功结束且适配器取得可识别的供应商 usage 时写入；多个主／子 Agent 调用分别记录，消费方可按 Run 汇总。事件直接持久化到 Run 事件日志，以便取消后仍能结算已完成调用的用量。

```json
{
  "source": "provider_usage",
  "model_call_id": "provider-model-call-id",
  "agent_role": "parent",
  "agent_name": "main-agent",
  "agent_call_id": null,
  "input_tokens": 1200,
  "output_tokens": 340,
  "total_tokens": 1540,
  "model_provider": "openai",
  "model_name": "example-model"
}
```

当前 Runtime 新写入的事件包含 `source`、`model_call_id`、`agent_role` 和 `total_tokens`；输入／输出拆分、Agent 名、委派调用 ID、Provider／模型名称及 Token detail 字段按运行时和供应商返回情况提供。`agent_role` 可为 `parent`、`child` 或 `other`，旧事件或无法判断归属时消费方按 `unknown` 显示。子 Agent 识别使用委派调用 ID、Agent 元数据和相对根 Agent 的名称判断。供应商未返回 usage、调用未正常结束或适配器无法识别字段时，不保证产生该事件；事件缺失不能解释为零 Token。该事件不进入助手正文，也不保证位于回复文本末尾。

会话详情中的 Run 可附带 `usage_summary`，按唯一 `model_call_id` 汇总整个 Run 的已记录调用，并按 Agent 归属分组。`latest_usage` 保持兼容，仍表示最近一次可识别调用的 Token 值。聚合维度只在所有纳入调用都提供该维度时返回数字，否则返回 `null`，避免把缺失计量当作零。`through_sequence` 是服务端快照已汇总到的事件序号，客户端用它合并之后到达的 SSE 用量事件。

## Run 状态事件

每次启动或审批后恢复执行，服务层在写入 `running` 状态后、调用 Adapter 前持久化 `run.status`：

```json
{ "version": "run_event.v1", "run_id": "run-id", "status": "running" }
```

该事件使用标准 SSE sequence，支持断线回放和 event-log 查询，不进入正文，也不是工具副作用。客户端只推进当前 Run 的 `queued/resolving/resuming/running` 状态，同时更新会话详情和列表缓存；不会覆盖待审批、终态或其他活动 Run。旧服务缺少该事件时，非空 `assistant_delta` / `assistant_reasoning` 可作相同的推进依据。回放不能用历史 `running` 事件恢复已结束或待审批的 Run；审批恢复仍以服务端详情同步为准。

## 用户插话事件

`user.interjection` 在当前 Run 领取一批待处理插话时写入，payload 只包含对应的 Message ID：

```json
{ "message_ids": ["message-id-1", "message-id-2"] }
```

用户消息正文和附件仍以 Message 为准，不复制进事件 payload。该事件不区分桌面、Web 或移动端来源。各端发送入口先尝试进入当前 Run；接收窗口关闭时由普通消息入口调度新 Run，Web 还需匹配当前账号与 Run 的计费归属。桌面与 Web 的暂存草稿只有显式发布后才进入消息/Run 流程，Web 队列模式按账号隔离；移动端直接发送。事件的 Run sequence 用于让时间线把插话与该 Run 的助手正文片段按发生顺序排列。Run 收起后，若存在已应用插话，紧凑视图仍显示插话以及其前后正文片段；展开过程时由完整时间线呈现同一批内容，避免另行重复显示最终助手正文。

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

真实工具执行由 Runtime 受控生产者转换为公开 Run 事件，payload 只放稳定摘要：**shell 输出与参数原文都不进入 payload**（参数只以脱敏摘要出现）。文件类工具是唯一的例外，见下。

**`detail` 例外（2026-09-18 起）**：文件类工具会额外携带 `detail`，让 Chat 能画出真实卡片；它是**有界、按类型**的，且不来自磁盘读取。

- 上限：单字段 4000 字符、40 行（读取预览 12 行），超出时置 `truncated: true`，不静默截断。
- 覆盖范围：`write` / `create` / `edit` / `str_replace_editor` 的内容来自**模型自己给出的参数**；`read_file` 的 `preview` 来自工具返回值。
- `tool.started` 与 `tool.completed` **各自自包含**：两者都携带同一份 `detail`（写/改类完全一致，读类专业在 completed 阶段补齐 `preview`），这样单看其中任一条事件都能画出卡片；代价是同一内容存两份。
- **shell 输出不进入 payload**：命令输出可能包含任何机器上的内容，没有任何模式能可靠脱敏，因此 `execute` / `bash` / `pwsh` 等只发布 `{"kind":"shell","output_lines":N,"exit_code":N|null}` 这类结构信息。
- 搜索类（`grep` / `glob` / `fs_search` / `ls`）只发布 `{"kind":"search","pattern":...,"matches":N}`。`matches` 是**工具输出的非空行数**，不是"匹配到 N 个"这种结论：对 `grep` 是匹配行数，对 `glob` / `fs_search` 是结果行数，对 `ls` 就是目录输出行数（`ls` 没有 `pattern`，字段为 `null`）。Chat 侧因此按工具名给出对应说法（匹配 / 结果 / 输出行），不要把它渲染成统一的 "matches"。
- 参数摘要仍只进 `input.summary`（脱敏 + 截断）。`detail` 携带的是**模型自己给出的文件内容或工具返回的读取预览**，因此它对内容文本同样套用脱敏（凭据赋值、已知 token 形态、Bearer 头），且要求敏感词是键的结尾，避免把 `tokenCount = 3` 这类普通代码误伤。shell 输出仍然永不进入任何字段。

`detail` 形状：

```json
{ "kind": "write", "path": "/notes.md", "added": ["line"], "added_lines": 1, "truncated": false }
{ "kind": "edit", "path": "a.tsx", "removed": ["old"], "added": ["new"], "truncated": false }
{ "kind": "read", "path": "/README.md", "preview": ["line"], "lines": 1, "truncated": false }
{ "kind": "shell", "output_lines": 3, "exit_code": 0 }
{ "kind": "search", "pattern": "needle", "matches": 2 }
```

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

## `assistant.segment` payload v1

`assistant.segment` 是 `assistant_delta` 的**存储压缩形态**，由 `Store.prune_terminal_assistant_deltas` 为已终态且超过保留期的 Run 生成：

- 按 `sequence` 顺序扫描该 Run 的事件，把**相邻连续**的 `assistant_delta` 合并成一段；
- 段内文本按顺序拼接，写入段内**第一条**事件（`kind` 原地改为 `assistant.segment`），其余行删除；
- 拼接结果为空时整段删除，不产生 `assistant.segment`；
- 被工具事件等非 delta 事件隔开的文本会形成**多个段**，因此段与工具行之间的先后顺序被完整保留。

```json
{
  "text": "concatenated assistant text",
  "compacted": true
}
```

- 前端把 `assistant.segment` 视为**必须可解析的公开事件**：它已加入 `RUN_EVENT_SOURCE_KINDS`，无法解析的事件帧会被整帧丢弃，那等于把压缩后的正文又丢一次。
- 渲染差异：`assistant_delta` 是瞬态流，不进 Run 事件时间线（`RunTimeline` 的 `userVisibleTimelineEvents` 显式过滤）；`assistant.segment` 是持久正文，会作为一条时间线行显示，标签为「助手回复正文（已压缩）」，与工具行按 `sequence` 同序。
- 进行中的 Run 不会产生 `assistant.segment`，流式路径仍只消费 `assistant_delta`；压缩只发生在 Run 终态且超过保留期之后。
- 该事件不计入 `side_effect_event_count`，压缩不会改变 Run 是否展示工具痕迹。

## 当前限制

DeepAgents native tool path 优先使用 LangChain callbacks 产出 `tool.started` / `tool.completed` / `tool.failed`。带 interrupt 的首次审批请求仍只产生 approval 事件；工具三段事件表示审批通过后的真实执行，或无需 interrupt 的真实工具执行。

如果某个 provider/runtime 路径没有提供可靠 callback，不应合成假的 terminal 事件；宁可缺失工具三段日志，也不要把审批请求误标记为工具已执行。
