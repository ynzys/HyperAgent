# HydroAgent IM 接入设计

> 状态：S0–S3 已实现并通过本机自动化和真实飞书现场验收。S4a 图片、S4b 普通文件及 S4c 音频与视频附件均已完成并通过验收。S4c 暂不做严格媒体探测；音视频内容理解另行规划。
> 日期：2026-09-28。
> 范围：飞书、钉钉、企业微信的本机 IM 接入，以及与 HydroAgent 桌面端 Conversation 的共享协作体验。

## 1. 一句话

HydroAgent 的 IM 接入不是在 Runtime 内再造一套聊天系统，而是在 App 层把每个 IM 私聊或群聊作为一个可临时绑定的外部 endpoint，接入已有的 `Conversation -> Run -> Event` 主链路。

一个 Conversation 可以向多个已绑定的 endpoint 广播；一个 endpoint 在同一时刻只能将入站消息送入一个 Conversation。于是飞书、钉钉、企业微信和桌面端可以形成一条带来源和审计信息的共享协作时间线。

```mermaid
flowchart LR
    FS["飞书私聊 / 群"] --> GW["IM Gateway\nApp layer"]
    DT["钉钉私聊 / 群"] --> GW
    WC["企业微信私聊 / 群"] --> GW
    UI["HydroAgent Desktop"] --> APP["Conversation / Run service"]
    GW --> APP
    APP --> RT["DeepAgents / LangGraph Runtime"]
    APP --> GW
    GW --> FS
    GW --> DT
    GW --> WC
```

## 2. 已确认的产品规则

### 2.1 Endpoint

一个 IM endpoint 是具体机器人通道与具体对话对象的组合：

```text
endpoint = provider + bot_channel_id + subject_type + subject_id
```

| 字段 | 示例 | 说明 |
| --- | --- | --- |
| `provider` | `feishu`、`dingtalk`、`wecom` | IM 平台 |
| `bot_channel_id` | `feishu-prod-bot-a` | HydroAgent 中配置的具体机器人实例 |
| `subject_type` | `direct`、`group` | 私聊或群聊 |
| `subject_id` | 飞书 `open_id`、飞书 `chat_id` | 具体私聊用户或具体群 |

同一个群由不同机器人通道连接时，是不同 endpoint；其凭证、事件流、解除绑定状态和投递失败均互不影响。

endpoint 的唯一身份始终使用平台 ID；展示名称可由渠道 adapter 通过平台只读接口异步解析为用户名称或群名称，并在本地短期缓存。名称解析失败或权限不足时回退到 ID，不阻断入站消息；外部名称只用于展示和来源标记，不参与身份判断。

### 2.2 绑定与广播基数

绑定是 Runtime 进程内的易失状态，不是永久路由规则：

```text
一个 endpoint      -> 同一时刻至多一个 Conversation
一个 Conversation  -> 同一时刻零到多个 endpoint
```

- endpoint 首次发言、解绑后再次发言、或 App 重启后再次发言，均进入绑定引导，不自动恢复历史绑定。
- 一个 endpoint 不得同时向多个 Conversation 投递。这样避免上下文、Run、审批和回复归属不明确。
- 一个 Conversation 可以绑定多个 endpoint。其桌面端、IM 入站消息和 Agent 回复都向全部当前绑定 endpoint 广播，形成完整共享时间线。
- endpoint 解绑只移除该 endpoint；不会删除 Conversation、消息、Run 或其他 endpoint 的绑定。

### 2.2.1 桌面端实时绑定状态

桌面端的每一个 Conversation 条目都必须实时显示绑定状态，而不是只在打开详情后才发现消息会被广播：

| 绑定状态 | 会话列表展示 | 会话详情展示 |
| --- | --- | --- |
| 无 endpoint | 不显示渠道标记 | “未连接 IM”的空状态与“绑定 IM endpoint”操作 |
| 一个 endpoint | 渠道图标与精简标签，例如 `飞书 · 产品群` | 完整 endpoint 卡片：渠道、机器人、私聊/群、对象名称、连接状态和解绑操作 |
| 多个 endpoint | 渠道图标组 + 数量，例如 `飞书 + 钉钉 · 3` | 全部 endpoint 卡片、每个 endpoint 的投递/连接状态和单独解绑操作 |

绑定是易失态，但桌面端不能靠轮询猜测。IM Gateway 应提供：

```text
GET /im/conversations/{conversation_id}/bindings
GET /im/bindings?conversation_ids=...    # 批量读取多个会话快照
GET /im/events                         # 本机 SSE，只推送易失 IM 状态
```

首次加载与每次 SSE 重连都读取 bindings 快照；`/im/events` 推送 `binding.changed` 与 endpoint 健康状态变化。每个事件包含全局单调递增的 `sequence`、`instance_id`、`conversation_id` 和该 Conversation 的完整当前 bindings 快照；快照携带该 Conversation 单调递增的 `revision`。`revision` 与状态快照在 Registry 状态锁下生成，`sequence` 由 Hub 串行分配。Hub 使用容量为 1 的合并队列，允许丢弃较旧快照；前端以快照原子替换对应 Conversation 状态，并用 `revision` 丢弃旧响应。若发现 SSE 序号缺口或实例变化，前端通过一次批量快照请求重读当前会话列表状态；正常事件则直接应用事件快照。

App 重启后不存在可以可靠接收“reset”的旧 SSE 连接，因此不得依赖虚构的 `binding.reset` 事件清理 UI。新进程的快照天然为空；前端在 `/im/events` 断线、重连或 Gateway instance ID 变化时重新读取快照，从而移除过期标记。

IM 易失状态使用独立 SSE，不污染现有 `/events` 的 Run 生命周期合同。

### 2.2.2 桌面端主动绑定与解绑

桌面端是绑定管理控制台，具有以下权限：

- 在 Conversation 的详情工具栏和会话列表操作菜单中提供“绑定 IM endpoint”；
- 仅列出本进程中已发现、且**当前没有绑定任何 Conversation**的 endpoint；
- 选择 endpoint 后立即建立 `endpoint -> Conversation` 绑定，向 endpoint 发送“已由本机操作员加入共享会话”的通知和加入时上下文摘要；
- 若 endpoint 已绑定其他 Conversation，桌面端必须显示其当前绑定位置，并禁用绑定操作；用户只能先在原 Conversation 解绑，不能覆盖或迁移；
- 桌面端可从 endpoint 卡片单独解绑，或一次性解绑当前 Conversation 的全部 endpoint；
- 桌面端没有额外用户体系，能访问本机 HydroAgent 的操作员即具有绑定与解绑权限。

第一版的“已发现 endpoint”来自本进程中收到过事件的 IM 私聊用户或群。App 重启后发现缓存和绑定均清空；IM 对象再次发言后才会重新出现在桌面端候选列表。通讯录、群目录或主动搜索不是第一版范围。

### 2.3 完整共享时间线

绑定后的后续消息均为共享消息：

| 产生者 | 持久化到 Conversation | 广播目标 |
| --- | --- | --- |
| 已绑定 endpoint 的 IM 用户/群成员 | 是 | 桌面端 + 全部当前 endpoint |
| 桌面端本机操作员 | 是 | 桌面端 + 全部当前 endpoint |
| Agent 可见回复 | 是 | 桌面端 + 全部当前 endpoint |
| 审批、取消、重试 | 是，作为系统/Run 事件 | 桌面端 + 全部当前 endpoint |

桌面端是完整控制台：额外显示工具过程、文件预览、Run 状态、投递结果、绑定管理和审计。IM 端得到用户可读的共享时间线与审批交互，不要求复刻桌面端的全部调试信息。

### 2.4 消息来源

消息角色仍沿用现有 `user` / `assistant` 合同，但 IM 入站消息必须额外携带不可伪造的来源元数据。

| 来源 | 桌面端标签 | 供 Agent 理解的来源上下文 |
| --- | --- | --- |
| 桌面端 | `本机操作员` | 普通用户输入 |
| IM 私聊 | `飞书 · 张三` | 平台、私聊用户 ID、显示名 |
| IM 群聊 | `钉钉 · 项目群 · 李四` | 平台、群 ID/名称、发言人 ID/显示名 |
| Agent | `HydroAgent` | 普通助手回复 |

群聊不能把所有 IM 发言伪装成同一个抽象用户。Agent 接收的本轮输入需要带发言人和群上下文，桌面端持久化的元数据也需要保留同样信息。

平台显示名、群名称和用户文本都属于不可信外部输入：显示时转义、长度限制；传给 Agent 时以固定字段边界标注为“来源元数据”，不赋予其系统指令含义。不得把平台昵称直接拼接进系统提示词或工具参数。

### 2.5 绑定引导

未绑定 endpoint 发送消息时，不执行 Agent，而是在 IM 内完成以下流程：

```text
选择项目
  ├─ 新建项目
  └─ 选择现有项目

选择会话
  ├─ 新建会话
  └─ 选择已有会话

确认绑定
  └─ endpoint <-> Conversation
```

- “新建项目”创建 HydroAgent 管理的本机工作区，例如 `%USERPROFILE%\.hydroagent\im-projects\<project-id>\`。它仍是普通 Project，桌面端可查看资源树并在其中受控执行。
- “选择已有会话”允许选择已绑定或未绑定的**活动** Conversation；选择已绑定会加入该共享会话，而非替换已有 endpoint。归档、移除、删除中的 Project 或 Conversation 不得作为绑定目标。
- 绑定成功后才处理后续业务消息；引导命令、按钮回调和选择消息不进入 Agent 上下文。
- 已绑定 endpoint 可发送整条消息为 `解绑` 或 `/hydro unbind` 发起解绑；不得用子串匹配，普通句子中的“解绑”仍按业务消息处理。
- 解绑必须二次确认：仅整条消息为 `确认解绑` 或 `/hydro confirm-unbind` 才执行，确认状态有效期 2 分钟；`取消` 或 `/hydro cancel` 放弃本次操作。
- 向 IM 发送的项目/会话选择值必须是短期、服务端签名的 opaque token；回调时重新校验 token、渠道身份、目标仍然存在且仍可绑定。不得信任平台客户端回传的原始 Project 或 Conversation ID。
- 渠道配置即渠道级信任授权：任何可与已启用机器人互动的 IM 身份均可浏览项目与会话并发起绑定。设置页必须清楚提示该风险。

### 2.6 加入、解绑与重启

- 新 endpoint 加入已有 Conversation 时，先进入 `joining` 状态，不补发原始历史，也不接收实时广播。
- App 先向该 endpoint 有序投递“已加入共享会话”说明和一条“加入时上下文”摘要；摘要明确标识为摘要，不伪装为原始聊天记录。
- 摘要成功投递后 endpoint 才切换为 `active` 并加入广播集合。摘要生成或投递失败不阻断绑定：先投递透明失败提示，再切换为 `active`；桌面端保留错误和重试入口。
- `joining` 期间该 endpoint 的后续业务消息返回“正在加入共享会话”的明确状态，不得绕过摘要直接启动 Run；由系统或其他 endpoint 产生的实时消息也必须排在摘要/失败提示之后。
- 解绑后不再向该 endpoint 投递任何新消息；正在执行的 Run 不被取消，桌面端和其他 endpoint 可继续看到结果。
- IM 端确认解绑只移除当前 endpoint 与 Conversation 的关联，不删除 Conversation、消息或 Run；解绑完成后该 endpoint 下一条消息重新进入绑定引导。当前群聊策略允许群内任意成员完成这一步。
- 默认情况下 App 重启会清空所有 `ActiveImBinding`。Conversation 的持久历史仍在；endpoint 下次发送消息时重新走绑定引导。设置页可开启“重启后恢复 IM 绑定”：开启后仅恢复本次进程结束时仍为 active、渠道仍存在且启用、Conversation 仍存在的绑定；启动恢复不重复发送加入摘要。关闭该设置时立即清空已保存绑定。
- 已解绑 endpoint 上尚未点击的审批卡片立即失效。平台回调除验签外，还必须确认 endpoint **当前仍绑定**审批所属 Conversation；否则拒绝为过期交互，绝不能继续恢复 Run。

### 2.7 审批

IM 端必须形成完整审批闭环，不能依赖桌面端介入：

1. RuntimeService 产生既有的 `approval_required` RunEvent；
2. IM Gateway 向所有当前 endpoint 发送审批卡片；
3. 平台交互回调携带 `approval_id`、决策和平台身份；
4. Gateway 校验回调签名、endpoint、会话类型和一次性状态；
5. Gateway 调用既有 `RuntimeService.decide_approval()`；
6. 所有端收到“已批准/已拒绝/已由其他人处理”的状态更新。

审批主体规则：

| 来源 | 可决策者 |
| --- | --- |
| IM 私聊 | 当前私聊的 IM 用户 |
| IM 群聊 | 当前群任意成员 |
| 桌面端 | 能访问本机 HydroAgent 的操作员 |

第一个成功提交的决策为最终结果；其他端的卡片必须更新为已处理。审计记录需要包含平台、endpoint、群或私聊标识、平台用户 ID/显示名、决策和时间。

## 3. 分层与依赖方向

### 3.1 结论

IM Gateway 属于 **App 层集成**，不属于 `runtime.py`。

```text
IM transport adapters
        ↓
App IM gateway / binding coordinator
        ↓
RuntimeService public operations
        ↓
RuntimeAdapter / DeepAgents / LangGraph
```

禁止的依赖：

- `runtime.py` 不导入飞书、钉钉、企业微信或 `harness_gateway`；
- RuntimeAdapter 不读取 IM 渠道配置、endpoint 或绑定状态；
- 业务绑定不写入 LangGraph checkpoint，也不向 IM 客户端泄漏内部 `thread_id`；
- 平台 SDK 不直接访问 `Store` 或直接伪造 RunEvent。

### 3.2 App 侧模块建议

```text
backend/app/im/
  __init__.py
  gateway.py           # 生命周期、入站路由、广播协调
  bindings.py          # ActiveImBinding 双向索引和状态机
  contracts.py         # 平台无关的 endpoint、消息、交互、投递合同
  ingress.py           # 桌面端、IM 与自动触发共用的 Conversation 入站协调
  bridge.py            # RuntimeService <-> IM 合同适配
  run_relay.py         # 每个 Run 的唯一可见事件消费与广播
  source.py            # 消息来源元数据、Agent 输入标注
  delivery.py          # 广播、投递结果、重试边界
  approvals.py         # 审批卡片、回调验证和首决策语义
  handoff_summary.py   # 加入共享会话时的通用上下文摘要
  transports/
    harness_gateway.py # harness-gateway 到平台无关合同的适配
    feishu.py          # 飞书交互卡片/回调扩展
    dingtalk.py        # 钉钉交互卡片/回调扩展
    wecom.py           # 企业微信交互卡片/回调扩展
```

`main.py` 只创建 Gateway 并在 FastAPI lifespan 中调用 `start()` / `stop()`，与当前 `ScheduleScheduler` 并列；它不承载消息处理细节。

IM adapter 只负责受认证地下载平台媒体并提交通用附件摄取请求；附件验证、扫描、存储、Agent 输入和跨平台上传属于扩展后的 `backend/app/attachments/`，不能在各平台 adapter 复制实现。

所有能创建用户输入或 Run 的入口必须经由同一 App 层协调器，不能各自直接调用 `RuntimeService.start()`：

```text
桌面 POST /conversations/{id}/messages ─┐
IM inbound                              ├─> ConversationIngress -> RuntimeService
定时任务 / 后续自动触发                    ┘
```

`ConversationIngress` 在用户消息持久化后发布 `conversation.message.accepted`，并为其 `run_id` 注册唯一的 `RunRelay`。IM Gateway 订阅该应用内事件：若 Conversation 当前有 bindings，便把桌面、IM 或自动触发来源的可见消息和 Run 输出放入同一有序 fan-out 流。没有 bindings 时不产生 IM 投递。

因此，桌面端绑定 endpoint 后的主动发言、Agent 回复，以及运行中的队列 Run 转为执行后产生的输出，都不会遗漏；反过来，解绑后新事件不会再投递给旧 endpoint。

### 3.3 平台无关端口

`harness-gateway` 提供统一的 `InboundMessage` / `MessageEvent` / `BaseChannel`，但 HydroAgent 不应在业务核心中暴露这些第三方类型。App 内部先定义小而稳定的端口：

```python
class ImTransport(Protocol):
    async def start(self, handler: InboundHandler) -> None: ...
    async def stop(self) -> None: ...
    async def deliver(self, endpoint: ImEndpoint, message: OutboundImMessage) -> DeliveryResult: ...
    async def present_interaction(
        self, endpoint: ImEndpoint, interaction: ImInteraction
    ) -> DeliveryResult: ...


class ConversationBridge(Protocol):
    async def receive_user_message(
        self, conversation_id: str, message: InboundImMessage
    ) -> StartedRun: ...
    async def stream(self, run_id: str) -> AsyncIterator[RuntimeEvent]: ...
    async def decide_approval(
        self, approval_id: str, decision: ApprovalDecision
    ) -> None: ...
```

- `HarnessGatewayTransport` 实现 `ImTransport`，负责把第三方统一模型翻译为 `InboundImMessage` 和 `OutboundImMessage`。
- `ConversationBridge` 是 `RuntimeService` 的很薄的 App 内适配，封装 `start()`、`events()` 和 `decide_approval()`；`ConversationIngress` 使用它，IM 与桌面端都不触及 RuntimeAdapter。
- `ConversationBridge.receive_user_message()` 必须返回已持久化的 `message_id`、`run_id` 和 `queued`，不直接替 Gateway 广播。`RuntimeService.start()` 可能把后续输入合并到同一 queued Run，因此 Ingress 与 Gateway 必须识别并复用同一个 `run_id`。
- 飞书、钉钉、企业微信的特有卡片、回调和签名验证实现留在对应 transport；业务层仅处理标准 `ImInteraction`。

## 4. 数据与状态所有权

### 4.1 持久化

| 数据 | 所有者 | 存储建议 | 原因 |
| --- | --- | --- | --- |
| 渠道配置、启用状态、secret reference | App | `foundation.sqlite3` 过渡期的 App-owned 表；secret 在 `.env` | App 产品配置，不是 Runtime |
| Project、Conversation、Message、Run、Approval、Artifact | 现有 Foundation/App 业务合同 | 现有表 | 不复制第二套 IM 会话/运行模型 |
| 通用附件描述、扫描状态、派生预览 | Attachment 业务合同 | 持久化 | 跨平台输入、投递、审计和 Agent 输入共享同一份安全事实 |
| IM 消息来源、发言人、原始平台 message ID | Message 的扩展来源记录 | 持久化 | 断开绑定后仍需可追溯；也是跨平台入站幂等键的依据 |
| 桌面端来源、自动触发来源 | Message 的扩展来源记录 | 持久化 | 共享时间线不能把定时或桌面操作伪装为 IM 用户 |
| 审批决策者与平台审计 | Approval 的 IM 审计记录 | 持久化 | 首决策、事后审计和问题排查 |
| 上下文摘要快照 | App | 持久化且按 Conversation version 标识 | 新 endpoint 加入时可复用且可重试 |

渠道凭证（例如飞书 `app_secret`、钉钉 `app_secret`、企业微信 bot secret）只存放在 `.env` 或未来的 SecretProvider；数据库只保存环境变量引用和无秘密配置。

### 4.2 易失状态

```python
@dataclass(frozen=True)
class ActiveImBinding:
    endpoint: ImEndpoint
    conversation_id: str
    generation: int
    state: Literal["joining", "active"]
    bound_at: datetime
```

`BindingRegistry` 维护以下两个内存索引，并在单一 asyncio 锁下原子修改：

```text
endpoint_key -> conversation_id
conversation_id -> set[endpoint_key]
```

绑定、解绑与入站 endpoint 解析都必须在同一 asyncio 锁下线性化：先拿到锁的一方决定消息归属。已在解绑前被接受的消息可以完成持久化，但任何尚未实际发送的出站投递都必须在发送前复核 binding generation；解绑或重新绑定后的旧 generation 一律跳过，防止旧 Conversation 的排队输出泄漏到新 Conversation。

这保证一个 endpoint 只有一个当前入口，同时允许 Conversation 向多个 endpoint 广播。重启恢复由独立的显式设置控制，不改变运行期绑定状态机。

每次绑定、解绑或 endpoint 健康状态变化后，`BindingRegistry` 向 `ImStatusHub` 发布该 Conversation 的完整 `BindingSnapshot`。`ImStatusHub` 是 `/im/events` 的唯一生产者；它只描述当前进程状态，不承担 Run 或消息正文事件的传输职责。

绑定引导中的多步选择也是有 TTL 的易失状态，键为 endpoint key；超时后要求重新开始，不能把过期选择误用于后续消息。

### 4.3 消息与投递

平台重试、长连接重放和卡片重复回调都可能让同一 IM 事件重复到达。Gateway 必须以 `(endpoint_key, platform_message_id)` 为幂等键，在创建 Message、启动/加入 Run 或广播前先原子占位；重复入站只返回已有处理结果，绝不追加第二条 Conversation 消息。该幂等键不能只存在于进程内，否则断线重连后的平台重放仍会制造重复历史。

一条业务消息先写入既有 Conversation，随后进入该 Conversation 的**单一有序 fan-out 流**。每个 endpoint 的出站投递也使用单消费者队列，确保同一 endpoint 看到的源消息、助手增量、审批状态严格按 Conversation 顺序发送。每份投递携带目标 endpoint 的 binding generation，并在真正发送前再次校验；不再匹配时记为 `skipped_unbound`，绝不投到解绑或新绑定后的 endpoint。投递失败不回滚消息、不取消 Run、也不影响其他 endpoint；桌面端显示每个目标的 `delivered` / `failed` / `skipped_unbound` 结果。

每个 `run_id` 在 Gateway 内只能有一个 `RunRelay` 消费 `ConversationBridge.stream(run_id)`；同一 Conversation 的多个入站消息若加入同一个 queued Run，只能附加其源消息，不能各自订阅并重复广播相同的助手事件。`RunRelay` 对既有持久事件从 sequence 0 回放，随后持续消费到终态；它只广播公开可见正文、审批和终态提示，绝不把 reasoning、原始工具输入或私密 Runtime payload 发送到 IM。

绑定恢复只恢复关联关系；已经进入 IM 投递阶段的消息由持久 outbox 保存 endpoint 与 payload 快照，并在 App 重启后尝试补投递。outbox 不会重新创建长期绑定，也不会发送加入摘要。平台接受消息后本地进程在写回 delivered 前崩溃时，恢复属于 at-least-once，不能宣称平台侧绝对 exactly-once。

### 4.4 通用附件

IM 首期支持图片、通用文件、音频和视频。现有 `MessageAttachment` / `AttachmentService` 仅支持规范化 PNG/JPEG/WebP 图片，必须演进为通用附件合同；不能将当前图片字段生硬复用于其他类别。

```text
AttachmentDescriptor
  id, conversation_id, message_id
  original_name, detected_media_type, category
  byte_size, sha256, storage_key
  image_width?, image_height?, duration_ms?
  scan_status, scan_engine?, scanned_at?, rejection_reason?
  created_at
```

- `category` 是 `image`、`audio`、`video` 或 `file`；图片特有的宽高、媒体特有的时长均为可空字段。
- `detected_media_type` 基于内容探测而非平台声明、文件扩展名或 URL；显示名称会清理路径分隔符、控制字符与超长文本。
- 原始二进制只保存在 Runtime 数据根受控附件目录，按 `storage_key` 访问；不得写入 Project 工作区、SQLite、RunEvent 或日志。
- 数据库迁移必须保持既有图片附件和既有 API 描述符可读。公开 DTO 从“仅图片”演进到通用附件时采用 additive 字段，不允许破坏旧客户端。

#### 摄取、扫描与配额

```mermaid
flowchart LR
    P["IM authenticated media URL / bytes"] --> D["Platform adapter download"]
    D --> Q["bounded temporary quarantine"]
    Q --> V["type probe + size limits"]
    V --> S["AttachmentScanner"]
    S -->|clean| A["controlled attachment store"]
    S -->|rejected / unavailable| R["reject or quarantine"]
    A --> I["ConversationIngress"]
    I --> B["broadcast + Run"]
```

1. adapter 只能使用所属平台 SDK 的认证下载能力；不得让 Runtime 或浏览器对平台提供的任意 URL 发起无认证下载，避免 SSRF 和凭证泄露。
2. 下载使用流式、临时隔离目录、每文件/每消息/全局总量限制和超时；超过上限立即中止并删除临时文件。
3. `AttachmentScanner` 是通用端口，返回 `clean`、`infected`、`rejected`、`unavailable` 或 `error`。图片先经过现有解码、像素限制和重编码去 EXIF；音频/视频验证容器与时长上限；普通文件只做受限内容探测，**不自动执行、解压或解析宏**。
4. 通用文件、音频和视频在 scanner 不可用、超时或错误时 fail closed：保持隔离并拒绝摄取，绝不以“扫描未知”状态发送给 Agent 或其他 endpoint。具体 antivirus 实现（例如本机 ClamAV daemon）位于 `AttachmentScanner` adapter，不能散落在渠道代码。
5. 一条带附件的 IM 消息在全部附件为 `clean` 前不得进入 Conversation、广播或触发 Run；任一附件失败则整条提交失败，并向来源 endpoint 返回明确原因。这样 Agent 不会在用户以为附件已提供时得到不完整输入。
6. 平台 message ID 幂等记录应覆盖 `pending_scan`、`accepted`、`rejected` 等阶段，确保平台重试不会重复下载、扫描、建 Message 或启动 Run。

首期采用以下**宽松但有界**的默认上限，设置页可以降低但不得突破这些上限；三个平台必须一致执行，不能退回平台默认值：

| 约束 | 默认上限 |
| --- | ---: |
| 单个附件 | 100 MiB |
| 单条消息所有附件合计 | 200 MiB |
| 每个 Conversation 已接受附件总量 | 2 GiB |
| 全局附件库 + 隔离临时区总量 | 10 GiB |
| 单个音频或视频时长 | 暂不强制校验 |
| 单个 scanner 调用 | 180 秒 |

隔离临时区的正在下载、扫描或失败待清理的文件也计入 10 GiB 全局总量；容量不足时在开始下载前拒绝，不允许临时目录绕过配额。清理只删除已过期的未接受隔离文件或已被业务删除的受控附件，绝不删除仍被 Conversation 引用的附件。

#### Agent 输入与跨端投递

- Agent 只接收 `clean` 附件的 descriptor 和受控附件引用，永远不接收平台下载 URL 或未扫描字节。
- 图片沿用现有视觉策略：仅当模型明确支持视觉输入时以内联方式发送；否则提供安全的附件说明与受控读取入口。
- 文件、音频和视频不假装成为模型原生输入。它们由通用只读附件工具按权限策略读取、提取或检查；模型能力、解析器或工具不支持时，Agent 明确说明限制，不能编造内容。
- 附件工具只访问附件存储，不获得 Project 任意路径或网络 URL；附件不得自动写入项目工作区，更不得自动执行。
- 广播到其他 endpoint 时从受控附件存储重新上传。目标平台不支持该类别或超出其限制时，投递记为 `failed` 并向目标发送简短、带来源的不可投递说明；不得静默丢弃或发送未扫描的原始 URL。

## 5. 入站与出站流程

### 5.1 已绑定 endpoint 的入站消息

```mermaid
sequenceDiagram
    participant P as IM platform
    participant T as Transport adapter
    participant G as IM Gateway
    participant B as BindingRegistry
    participant I as ConversationIngress
    participant S as RuntimeService
    participant D as Delivery coordinator
    participant E as Bound endpoints

    P->>T: inbound event
    T->>G: InboundImMessage
    G->>B: resolve(endpoint)
    B-->>G: conversation_id
    G->>I: submit(conversation_id, annotated content)
    I->>S: start(conversation_id, annotated content)
    S-->>I: message_id, run_id, queued
    I-->>G: message_id, run_id, queued
    G->>D: enqueue source message
    D->>E: send source-labelled message
    G->>S: events(run_id)
    S-->>G: assistant_delta / approval / completed
    G->>D: broadcast user-visible event
    D->>E: agent reply / approval card / terminal state
```

入站消息的广播与 Agent Run 都归属同一 Conversation，但不共享“同时执行”的假设。现有 `RuntimeService` 会序列化同一 Conversation 的 Run；Gateway 仅将消息按持久化顺序投递，并且不会自行并发执行多个 Agent Run。

`RuntimeService.start()` 返回时 Run 已可能开始产生持久事件，因此 Ingress 必须先将源消息放入 Conversation 的有序 fan-out 流，再注册从持久事件序列零位置回放的 RunRelay。这样即使模型先产生增量，外部 endpoint 也不会先看到助手回复再看到触发它的用户消息。

### 5.2 未绑定 endpoint

```mermaid
sequenceDiagram
    participant P as IM platform
    participant G as IM Gateway
    participant W as Binding wizard
    participant C as Project/Conversation services

    P->>G: first message
    G->>W: begin / resume wizard
    W-->>P: project chooser
    P->>W: project choice
    W-->>P: conversation chooser
    P->>W: conversation choice
    W->>C: create/select Project and Conversation
    W->>G: bind endpoint
    G-->>P: binding confirmation + handoff summary
```

飞书优先使用交互卡片；其他平台若不支持等价控件，则使用分页编号列表、按钮或明确命令完成同一状态机。无论平台表现形式如何，选择行为必须统一走服务端校验。

## 6. 广播、顺序和来源展示

### 6.1 广播规则

对于绑定到 Conversation `C` 的 endpoint 集合 `E(C)`：

```text
任意 e ∈ E(C) 的用户消息  -> 广播到 E(C)
桌面端用户消息              -> 广播到 E(C)
Agent 可见回复              -> 广播到 E(C)
审批状态                    -> 广播到 E(C)
```

广播内容不能抹去来源。跨平台投递至少应渲染为：

```text
钉钉 · 项目群 · 王某：
请总结今天的进度
```

来自当前 endpoint 自身的用户消息可由平台去重或以“已同步”状态呈现，避免机器人把用户刚发的内容机械回显一遍；这一优化不得让其他 endpoint 少收到消息。去重只影响 UI 呈现，不能跳过有序 fan-out 账本或改变其他 endpoint 的消息顺序。

### 6.2 不冒充用户

桌面端发言以 `本机操作员` 来源广播，不能被渲染为任一 IM 用户。Agent 回复以 `HydroAgent` 来源广播。任何平台 adapter 都不得根据文本内容猜测或篡改来源。

## 7. 审批卡片与回调

### 7.1 适配层职责

`harness-gateway` 已提供跨平台消息、附件、限流、去重和基础流式输出合同，但其现有 HITL 路径是文本/命令形式。HydroAgent 需要在各平台 adapter 额外实现：

- 审批卡片的发送与更新；
- 卡片回调解析、平台签名或长连接事件验证；
- 由平台 actor 映射到 endpoint 中的私聊用户或群成员；
- 幂等键与 `approval_id` 一次性消费检查；
- 卡片不支持时的安全文本命令降级。

卡片只展示既有 `approval_required` payload 中已经脱敏的工具摘要，绝不将原始 interrupt payload、密钥、shell 输出或未脱敏参数发送到 IM。

### 7.2 原子性

`RuntimeService.decide_approval()` 已有生命周期锁和 pending 状态检查。Gateway 不实现第二套审批状态机；它只做平台身份/签名验证后调用该服务，并将服务端的最终结果广播出去。

## 8. 平台与依赖策略

### 8.1 采用 harness-gateway

首期直接使用 `harness-gateway`，不搬运 Octop 的 `infra/gateway` 业务代码：

| 层 | 处理方式 |
| --- | --- |
| `harness-gateway` | 直接依赖，复用 `BaseChannel`、`ChannelManager`、标准消息/附件模型、渠道长连接与基础投递 |
| Octop gateway / processor / thread registry | 仅参考思路，不移植；它们耦合 `orcakit-harness-agent`、Octop repo、i18n 和 dashboard |
| HydroAgent IM Gateway | 新建，使用 `RuntimeService` 和 HydroAgent 的 Project/Conversation/Run/Approval 合同 |

首期接受全量 `harness-gateway` 安装。它本体约 0.65 MiB，主要体积来自飞书官方 `lark-oapi`（约 46.7 MiB）；飞书也是未来最深度的平台，完整官方 SDK 可复用到文档、云盘、日历、任务和审批等独立能力。待三渠道真机闭环并测量 PyInstaller 发行包后，再决定是否维护仅含三渠道的精简 fork。

### 8.2 能力边界

| 平台 | 首期目标 | 后续定位 |
| --- | --- | --- |
| 飞书 | 长连接入站、文本/附件、审批卡片、主动推送、完整共享会话 | 主渠道；可独立扩展文档、云盘、日历、任务、审批、通讯录等 App capability |
| 钉钉 | 标准 IM 入站/出站、附件、审批交互或安全降级、主动推送 | 标准 IM 渠道 |
| 企业微信 | 标准 IM 入站/出站、附件、流式回复、审批交互或安全降级、主动推送 | 标准 IM 渠道 |

飞书办公能力未来也必须作为独立 App capability 按需授权；不能因为 `lark-oapi` 已安装，就默认开放给 Agent 或 IM 用户。

## 9. 通用摘要服务

“加入时上下文摘要”应被实现为通用的 `ConversationHandoffSummaryService`，而不是写在飞书或 IM processor 中：

- 输入：Conversation 的受控历史与版本；
- 输出：有范围标识、生成时间和版本的摘要快照；
- 不使用工具、不暴露 secret、不改写原消息；
- 缓存同一历史版本的结果；
- 失败时给透明提示，不阻塞绑定；
- 将来可服务于桌面端共享、导出和跨设备交接。

它可能调用模型，但不能把摘要请求伪装成用户消息或污染原 Conversation 的助手正文。若需要扩展 RuntimeAdapter，应以“通用摘要端口”设计，IM 模块不直接耦合 DeepAgents。

## 10. 分阶段实施与验证门槛

**不采用“一股脑完成后再测试”。** 每阶段只增加一个可控维度，所有渠道默认关闭；只有通过本阶段的自动化、桌面端和真机门槛，才允许进入下一阶段。任一阶段失败只关闭对应 feature flag，不影响已有桌面聊天、Run、审批或已启用的渠道。

### S0：合同、迁移与纯内存状态机

实现范围：

1. 新增 `app/im/contracts.py`、`bindings.py`、`ImStatusHub`，但不安装平台 SDK、不启动任何外部连接。
2. 新增 additive 数据迁移：渠道配置、消息来源、平台 message ID 幂等记录、审批 IM 审计字段；保持旧图片附件和旧 API 可读。
3. 完成 `BindingRegistry` 的双向索引、generation、`joining` / `active` 状态、TTL wizard 和重启清空。
4. 增加 bindings 快照 API、独立 IM SSE，以及会话列表/详情的只读绑定状态 UI。

验收门槛：

- 单元/属性测试覆盖“一 endpoint 至多一 Conversation”“一 Conversation 多 endpoint”“解绑与重新绑定跳过旧 generation”“SSE 断线重连以快照收敛”。
- SQLite migration 从当前发布版数据库升级成功；现有 Conversation、Message、Run、Approval 和图片附件回归测试全部通过。
- 不启用任何真实渠道时，HydroAgent 的启动、桌面聊天和定时任务行为与改造前一致。

S0 阶段边界（历史）：S0 不启用渠道 transport、统一 Ingress、出站 relay、桌面端用户绑定控制或真实平台 SDK；S1 在此基础上引入本地 fake transport 和共享投递链路。S0 的原始门槛不等于真实渠道真机验收，后者从 S2 开始执行。

### S1：统一 Ingress、Relay 与本地假渠道

实现范围：

1. 引入 `ConversationIngress` 和每 Run 唯一的 `RunRelay`；桌面 HTTP、IM 和定时任务统一通过 Ingress。
2. 实现有序 fan-out、持久入站幂等、投递状态和 generation 复核。
3. 使用仅测试可见的 `FakeImTransport`，驱动绑定、解绑、桌面消息、IM 消息、队列 Run 和 Agent 事件；不连接飞书/钉钉/企业微信。
4. 完成桌面端主动绑定、单独解绑和全部解绑；候选 endpoint 由 Fake transport 提供。
5. 在 S0 的 schema v17 上新增 v18 迁移，扩展入站结果关联字段并增加投递回执表。

验证门槛（状态：通过）：

- [x] 同一 IM message ID 重放不产生第二条 Message、Run、广播或审批卡片。
- [x] 多个输入加入同一 queued Run 时，每条源消息仅广播一次，助手回复也仅广播一次。
- [x] 桌面端输入和定时触发的可见回复在绑定会话中均可被 fake endpoint 收到。
- [x] 加入摘要先于任何实时消息；解绑、重新绑定和投递失败不会误投旧 endpoint。
- [x] 后端测试 + 前端组件/浏览器测试验证列表实时标记、详情状态和解绑交互。

实现与验收记录：

- schema 当前版本为 18：S0 的 v17 到 S1 的 v18 是连续迁移，不是预留版本；`test_schema_v17_adds_delivery_receipts_and_inbound_result_columns` 的 v17 指被升级的起始版本。
- 后端全量测试 723 passed；前端全量测试 438 passed；前端生产构建通过（有既有 bundle size 提示）。
- 使用临时数据目录和本地 Fake endpoints 完成浏览器验收：单/多绑定列表标记、绑定位置与禁用状态、单独/全部解绑均通过；失败提示由 Playwright 临时 route 模拟 `join_status=failed` 响应验证，真实 Fake transport 的失败语义由后端测试覆盖。桌面与窄屏布局没有横向溢出，未发送真实平台消息。
- 浏览器控制台只观察到 `/favicon.ico` 404；运行时 API 请求与 S1 操作未报错。真实渠道、打包桌面端和真机回归归入 S2+。

### S2：飞书文本共享会话（已完成）

实现范围：

1. 安装 `harness-gateway` 与飞书依赖，接入飞书长连接、认证、重连、入站去重和文本出站。
2. 实现飞书私聊、群聊的绑定向导；支持新建 IM 管理项目、选择活动项目/会话、加入已有共享会话，以及桌面端绑定已发现 endpoint 或从飞书目录主动发送并绑定用户/群聊。
3. 在设置页配置本机飞书 App ID/App Secret、机器人实例和渠道启用状态；App Secret 仅保存在 Runtime 本机 `.env`，SQLite 保存 secret reference，通用环境变量设置不回传该凭证。
4. 设置页明确提示启用渠道的信任风险：机器人可交互身份能够发起会话绑定，并读取/参与所选 Conversation、接收上下文摘要和触发 Agent Run。
5. 实现来源标签、文本广播、Agent 可见回复聚合、加入摘要、解绑和桌面端实时状态；IM 入站来源元数据同时出现在桌面消息和 Agent 输入上下文中，持久化消息正文保持原样。

实现与验收记录（阶段结论：已完成并测试通过）：

- 新增 `/im/channels` 飞书配置 API 与 Settings 配置页；保存/启用/停用/删除、凭证保留与替换、配置状态、发现聊天数量和风险提示均有自动化覆盖。
- 桌面端主动绑定支持按机器人查询可触达的飞书用户和群聊；收件人类型、群聊名称和群 endpoint 会沿用同一 `subject_type` 绑定合同。
- `harness-gateway 0.9.9` FeishuChannel、ChannelManager、ChannelSubject、消息回调、主动文本投递和重连钩子已对照已安装 wheel 的实际 API 核验；S2 只接受纯文本，混合文本与媒体的消息明确拒绝，附件能力留到 S4。
- 针对多机器人运行，已隔离 `lark-oapi` 的模块级 WebSocket loop，并复用跨机器人名称缓存，避免第二个机器人覆盖第一个机器人的接收事件循环或重复冷查询。
- 群消息的发言人 ID 会随来源元数据持久化、显示在桌面并传入带“非指令”边界的 Agent 上下文；正文不注入标记。
- 本机自动化验证：后端全量 782 passed；审批相关专项（IM Gateway、Feishu transport、API 合同）65 passed；Python 编译检查和 `git diff --check` 通过。前端全量 446 passed、生产构建通过的 S2 基线保持不变。
- 自动化已覆盖消息去重、绑定向导 TTL、重启清空、投递失败回执、多机器人 loop/cache 保护和主动绑定失败重试；本机 Fake transport 与浏览器验收覆盖单聊/群聊绑定、桌面端主动绑定、绑定位置、解绑、失败提示和窄屏布局。
- S2 阶段原始测试结果：后端全量 769 passed（IM 目标测试 48 passed），前端全量 446 passed，前端生产构建通过；S3 增量实现后的当前后端基线见上方 782 passed 结果。

验证门槛：

- 至少一组飞书私聊、一个飞书群和桌面端绑定到同一 Conversation，三端后续文本、来源标签和 Agent 回复顺序一致。
- 重复事件、绑定向导超时、IM 管理项目创建、桌面端主动绑定和失败投递状态已通过自动化或本机验收；真实飞书现场回归在 S3 开始前补齐并记录结果。
- 任意失败投递在桌面端显示真实失败，不能被标为送达。

### S3：飞书审批闭环（核心实现已完成，待真实环境关闭）

目标：在不复制 Runtime 审批模型的前提下，把现有 `Approval` 接入飞书私聊和群聊，形成“IM 发起、IM 决策、桌面端同步”的完整闭环。S3 复用 S2 的 endpoint、绑定、Ingress、Relay、来源审计和投递回执，不新增第二套会话或 Run 状态机。

实现范围：

1. 增加飞书审批卡片、回调验签、平台身份解析、卡片更新和安全文本降级；卡片只携带短期 opaque token，不暴露内部 `thread_id` 或可直接执行的 Runtime 参数。
2. 将私聊用户、群成员和桌面端决策接到同一个既有 `Approval`，统一记录决策者、endpoint、平台用户、时间和最终结果。
3. 对解绑 endpoint 的旧卡片、重复点击和并发多端点击实施严格拒绝/幂等处理；首个合法决策获胜，其余端收到“已处理”状态。
4. 补齐审批卡片投递、更新失败、超时和文本降级的可见投递回执，并保持桌面端时间线与 IM 状态一致。

当前实现：

- `ApprovalInteractionRegistry` 生成带 HMAC 的短期 opaque token，token 绑定 Runtime instance、endpoint generation 和 approval，并在消费时一次性失效。
- `ImGateway` 为每个活跃 endpoint 生成独立批准/拒绝动作，统一复用既有 `decide_approval()`；解绑、代际变化、过期、重放和 Runtime 重启后的旧 token 均拒绝。
- Feishu transport 注册 card action callback，使用 SDK 的 `verification_token` / `encrypt_key`，发送 `interactive` 卡片；首次决策同时返回批准/拒绝 toast 和无操作按钮的终态卡片。不支持交互或卡片发送失败时保留文本降级和真实失败回执。
- Settings/API 增加 verification token 与 encrypt key 的配置状态，空值更新会保留已有凭证，不回显凭证内容。
- 本机专项验证：审批相关专项 65 passed，后端全量 782 passed；前端相关测试 34 项通过，生产构建通过。真实飞书现场已完成私聊、群聊、并发、重连、重启恢复、解绑旧卡片和失败投递验证。

S3 已完成验收：

- 已补齐桌面端或任一 endpoint 抢先决策时的主动卡片更新为“已批准/已拒绝”，并验证卡片更新失败时不影响 Runtime 决策结果。
- 已增加双击、并发 endpoint、桌面端抢先、无 `message_id`、卡片更新和审批已完成后晚登记卡片的自动化覆盖；双端同时点击已验证只有一个决策生效且卡片状态最终一致。
- 真实飞书私聊、群聊、桌面端共享会话、双 endpoint 并发点击、断线重连、审批中 Runtime 重启、解绑旧卡片和失败投递均已完成。

建议执行顺序：

1. 盘点现有 `Approval` / `approval_required` / `decide_approval()` 合同，先固定平台无关的 `ImInteraction` 和审计字段。
2. 实现飞书卡片渲染、回调验签与 endpoint 当前绑定校验，再接入统一决策入口。已完成。
3. 实现首决策幂等、并发竞争、卡片批量更新、持久化恢复、失败重试与安全文本降级。已完成。
4. 自动化、浏览器和真实飞书验收已完成，进入 S4 附件分项。

进入条件：

- S2 的后端、前端测试和生产构建基线保持通过。
- S2 现场回归至少完成一组飞书私聊、一组飞书群聊和桌面端共享会话，并记录断线重连、重启重绑和真实失败投递结果。
- S3 不改变 S2 的纯文本边界；图片、文件、音视频仍统一留在 S4。

验证门槛：

- 私聊和群聊均可在 IM 内批准/拒绝并恢复或终止正确的 Run。
- 双击、不同 endpoint 并发操作与桌面端抢先操作只有一个决策成功；其他卡片显示已处理，包含审批完成后才登记的晚到卡片。
- endpoint 解绑后点击旧卡片被拒绝，绝不恢复 Run。
- 审批卡片投递失败或平台不支持交互时，IM 与桌面端均显示明确的失败/降级状态；不得把失败标为已送达。
- 后端全量测试、前端相关测试、构建和真实飞书 S3 回归均通过，允许进入 S4。

### S4：通用附件分项闭环

S4 是一个功能阶段，但按附件类别分项推进；任一类别必须完整通过隔离、扫描、Agent 输入和跨端投递测试后才对真实渠道启用。

| 分项 | 实现范围 | 验证门槛 |
| --- | --- | --- |
| S4a 图片 | **已完成**：飞书单图片入站、受控存储、视觉输入策略、EXIF 清理、跨 endpoint 重传与来源标记；缓存与异常边界已修复 | 自动化通过；真实飞书私聊和群聊测试通过；文件、音频、视频和多图片仍明确拒绝 |
| S4b 文件 | **已完成**：桌面端附件和飞书 IM 入站闭环、受控存储、跨 endpoint 转发及失败回执 | 自动化通过；用户确认本阶段完成；文件仍明确标记为 AI 暂不支持读取 |
| S4c 音频与视频 | **已完成**：桌面与飞书音视频附件接收、受控播放、基础扩展名识别、扫描和跨 endpoint 转发 | 自动化、配额/扫描边界、失败状态及真实私聊/群聊验收均通过 |

每一项都必须验证单文件 100 MiB、单消息 200 MiB、单会话 2 GiB、全局 10 GiB 和 180 秒扫描超时；未完成的类别在 UI 与 IM 中明确显示“不支持”，不得半开放。

#### S4 当前进度（2026-09-28）

- 已开始 S4a 图片：飞书入站允许一张图片，可带文字或不带文字；通过现有隔离存储、PNG/JPEG/WebP 类型校验、10 MiB/20 MP 限制、EXIF 清理后，作为 Conversation 附件进入既有 Run/视觉链路。
- 已接入跨 endpoint 图片重传：共享会话的其他飞书 endpoint 收到 `message.accepted` 时从正式附件存储重新读取并发送图片；附件不可读时不伪造已送达状态，来源标签与图片同条消息保留。
- 飞书 SDK 原始媒体缓存位于应用状态目录 `runtime/gateway-media/feishu/<channel_id>/`；入站处理结束后清理，启动时及运行期间清理超过 1 小时的残留。正式会话附件存放在 `runtime/message-attachments/`。
- 图片校验覆盖 PNG/JPEG/WebP、10 MiB、20 MP、EXIF 清理及 Pillow 解压炸弹异常；重复内存缓存已移除。
- 自动化测试和真实飞书私聊、群聊手测均已通过，S4a 关闭。文件、音频、视频和多图片继续明确拒绝，等待各自阶段实现。

#### S4b 文件分项目标（已完成）

S4b 分两个有先后门槛的部分，避免桌面与 IM 入站同时变更附件边界：

1. **S4b-1 桌面端附件扩展（已完成）**：先支持桌面上传、隔离存储、内容校验、扫描、会话展示以及显式系统应用打开。首期格式为 TXT、Markdown、CSV、JSON、HTML、PDF、DOCX、XLSX、PPTX；现阶段文件已接收但 AI 不读取内容。HTML 交给用户选择的系统应用打开，禁止在应用 WebView 内联预览。
2. **S4b-2 IM 入站闭环（已完成）**：通过平台认证接口将文件落到 Runtime 数据根的隔离区；附件验证、扫描、存储和配额规则复用桌面端实现。只有扫描结果为 `clean` 才能绑定进 Conversation；感染、拒绝、超时、错误或 scanner 不可用一律 fail closed，不创建 Run、不广播附件。
3. 文件消息在桌面端明确标记“已接收，AI 暂不能读取内容”。S4b 不提供文件内容解析；PDF、Office、文本等格式的 AI 读取/提取另立后续阶段，不授予模型任意 Project 路径或网络访问。
4. 支持已扫描文件向其他 endpoint 重新上传；目标平台不支持或投递失败时，准确记录失败并向用户显示带来源的提示，不转发平台原始 URL。文件上传异常必须形成失败回执，不能被 SDK 吞掉后误报送达。
5. 复用 100 MiB 单文件、200 MiB 单消息、2 GiB 单 Conversation、10 GiB 持久附件与临时缓存总量和 180 秒 scanner 上限。S4b 自动化与阶段验收完成后关闭。

#### S4b-1 当前进度（2026-09-27）

- 桌面端选择器、附件上传草稿、会话文件卡片及系统应用打开入口已实现；文件会标记“已接收，AI 暂不能读取内容”。
- 已实现允许格式与实际内容校验、100 MiB 单文件限制、Office ZIP 结构/展开大小检查、Windows Defender 与 ClamAV 扫描适配、扫描失败关闭、200 MiB 单消息和 2 GiB Conversation/10 GiB 全局配额；二进制放在应用 Runtime 附件目录。
- HTML/PDF/Office 通过下载或显式系统打开，WebView 不内联渲染；普通文件不会进入模型视觉输入或图片 MCP。
- 自动化与浏览器 computed-style 验证已通过；用户已完成桌面端手测，进入 S4b-2。

#### S4b-2 当前进度（2026-09-27，已完成）

- 飞书入站支持一条消息携带文字和一个普通文件；音频、视频、图片与文件混发、多文件仍明确拒绝。
- 文件由 harness-gateway 通过平台认证分块限额下载并缓存到 Runtime `gateway-media` 隔离目录；下载超过 100 MiB 即停止，临时缓存与已存附件共用 10 GiB 上限，处理结束后清理。再复用文件名清理、格式/Office ZIP 校验、扫描和附件配额逻辑。
- 只有文件通过校验和 scanner 后，才创建正式附件并通过 `ConversationIngress` 绑定到 Message/Run；失败、超时、scanner 不可用均不创建会话消息或 Run。
- 桌面端或 IM 入站产生的文件会由共享会话其他飞书 endpoint 从受控附件存储重新上传为 `FileContent`；上传、附件读取或目标投递失败会进入 `failed` 投递回执，不伪造成功。
- 后端虚拟环境全量测试 `802 passed`；用户确认 S4b-2 阶段验收完成，S4b 关闭。

#### S4c 音频与视频附件（已完成）

目标是先完成音视频附件在桌面端与飞书之间的安全收发闭环，再单独规划 AI 内容理解能力。

- 桌面端支持音频和视频的附件卡片及受控预览/播放或系统打开；当前按支持的扩展名识别类型，暂不校验真实容器/媒体流/时长。
- 飞书入站通过认证下载并执行流式大小限制、隔离、扫描和配额检查；仅 `clean` 媒体进入 Conversation。首期每条消息最多一个音频或视频，可带文字；多附件及音视频混发明确拒绝。
- 已扫描媒体可从受控存储重新上传到共享 Conversation 的其他 endpoint；失败、不支持、媒体缺失均准确显示失败状态，不发送平台 URL。
- 沿用单文件 100 MiB、单消息 200 MiB、单 Conversation 2 GiB、附件库与临时缓存总量 10 GiB 及 180 秒 scanner 超时边界；扫描不可用/错误仍 fail closed。暂不执行真实容器和时长校验。
- 自动化覆盖支持扩展名、大小/总量边界、扫描失败、临时缓存清理和跨 endpoint 投递失败；后端虚拟环境全量测试 `813 passed`。Windows 发行环境已确认可使用 `C:\Program Files\Windows Defender\MpCmdRun.exe` 扫描，未安装 ClamAV；用户已完成真实飞书私聊/群聊音视频验收，S4c 关闭。
- 音频转录、视频理解以及 PDF/Office/文本内容提取不在 S4c 内；作为后续独立阶段设计，不把未解析的附件内容交给模型猜测。

#### S4c 当前实现进度（2026-09-28，已完成）

- 桌面端已允许常见音视频扩展名上传；聊天消息使用浏览器原生 audio/video 控件播放，附件 blob 端点支持 inline 和 HTTP Range。媒体仍不进入模型理解。
- 媒体验证暂不依赖外部探测器：按支持的扩展名识别音视频类型，并保留非空、100 MiB、既有扫描器和 2 GiB Conversation/10 GiB 全局配额限制；暂不校验真实容器、媒体流或时长，损坏文件可能在播放时失败。
- 飞书入站允许单个音频或视频与文字同行；已扫描媒体沿用受控附件存储，并由共享会话转发到其他 endpoint。多附件及混合图片/文件/音视频继续拒绝。
- 媒体基础验证专项测试覆盖无需外部探测器、支持扩展名及文件大小边界；后端全量自动化 `813 passed`，发行环境扫描器检查通过，用户已完成真实飞书私聊/群聊及 AVI/MOV/MKV、OPUS/OGG 转发验收。S4c 已关闭。

### S5：钉钉与企业微信

钉钉和企业微信各自独立完成一个小阶段，不合并到同一个大改动：

1. 基于同一 `ImTransport` 接入长连接、文本入站/出站、绑定向导和来源标签。
2. 复用 S1–S4 的 bindings、Ingress、Relay、附件与审计；禁止复制业务 processor。
3. 落实各平台审批交互；没有等价卡片能力时，先交付已验证的安全文本降级。
4. 完成与飞书交叉绑定到同一 Conversation 的真机验证。

验证门槛：

- 每个平台单独完成私聊、群聊、解绑、审批、附件各类别和断线重连测试。
- 钉钉 endpoint 发言可按顺序广播到飞书 endpoint，反向同样成立；桌面端能显示所有投递结果。

### S6：可靠性与产品化

实现范围：

1. **第一批已完成基础版**：引入持久投递 outbox、跨重启恢复与明确的投递幂等键；后台退避重试、健康治理和发行测量仍按可靠性分批设计推进。
2. **第二批已完成基础版**：增加后台重试唤醒、指数退避、结构化投递日志、`/im/deliveries/metrics` 和 `/health` 投递摘要；更细的 endpoint 健康、平台限流分类仍待真实渠道错误码验证。
3. **第三批已完成诊断基础版**：`/health` 暴露 schema 版本和 outbox 摘要，启动会记录恢复数量；PyInstaller 包体、冷启动、内存、磁盘配额和 SDK 许可证测量待真实发行构建产物后执行。
4. 独立规划飞书办公能力的 capability，不和 IM Gateway 混合。

验证门槛：

- 进程在投递中断、平台限流、网络断开、重复回调和恢复后，消息没有重复或跨 Conversation 泄漏。
- 发行包真机安装、升级和卸载后的渠道凭证、附件清理和功能开关行为均符合预期。

## 11. 验收标准

- 一个 endpoint 无法同时绑定两个 Conversation；违反时得到明确错误而不是静默覆盖。
- 一个 Conversation 绑定多个 endpoint 后，任一端的后续用户消息、桌面消息和 Agent 回复均按顺序送达全部绑定端，并带可读来源。
- 平台对同一 IM message ID 的重复投递不会产生第二条 Message、第二个 Run、第二次广播或第二份审批卡片。
- 多条消息加入同一 queued Run 时，每条源消息只广播一次，助手 RunEvent 只由一个 RunRelay 广播一次；桌面端发起的 Run 也具备相同广播语义。
- 所有类别附件都先在隔离区完成类型探测、配额校验和扫描；未通过、超时或 scanner 不可用的附件不进入 Conversation、不触发 Run、不广播原始字节或 URL。
- 已接受的文件、音频和视频仅能通过受控只读附件工具访问；不会自动执行、写入项目工作区或伪装为模型已理解的内容。
- 会话列表和会话详情在 endpoint 绑定、解绑、健康变化或 App 重启清空绑定时实时更新，绝不显示过期的绑定标记。
- 桌面端只能主动绑定未绑定 endpoint；它可解除一个或全部 endpoint，但不能覆盖已绑定 endpoint 的原 Conversation。
- 私聊、群聊、桌面端的审批都调用同一个 Approval；第一个有效决策获胜，其他端状态一致。
- 加入 endpoint 的摘要/失败提示一定先于该 endpoint 的首条实时共享消息；`joining` endpoint 不能提前启动 Run 或接收广播。
- 解绑、重启或投递失败不造成消息被误投递到旧 endpoint；解绑或重新绑定后的排队消息以 binding generation 校验跳过，桌面端明确显示真实投递状态。
- 不修改 `runtime.py` 来引入平台 SDK 或绑定逻辑；运行时只看到既有 Conversation、Run、Attachment、Approval 和通用摘要端口。
- 飞书、钉钉、企业微信至少各完成一次真实入站、出站和解绑验证；跨平台共享 Conversation 完成真机验证。

## 12. 第一版非目标

- 多租户账号体系、按个人细粒度授权、跨设备身份同步；
- endpoint 到多个 Conversation 的“向内广播”；
- 未开启设置时自动恢复重启前临时绑定；
- 重启后的离线投递保证；
- IM 端完整复刻桌面工具日志、文件预览或项目资源管理；
- 通过 IM 将 Agent 冒充为任一真实 IM 用户；
- 因飞书 SDK 已安装而默认启用飞书文档、日历、云盘等办公能力。
