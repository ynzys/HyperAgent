# HydroAgent IM 主动发送与绑定设计

> 状态：S2 与 S3 已完成并通过本机自动化和真实飞书现场验收；S4a 图片分项已完成。S4b-1 桌面端文件附件扩展已实现，正等待用户手测；通过后才开始 S4b-2 IM 入站闭环。详见《HydroAgent IM 接入设计》。
>
> 范围：桌面端主动选择 IM 收件人、主动发送并建立绑定；定时任务复用同一条发送链路。

## 1. 目标与边界

当前入站发现和桌面端手动绑定的规则继续保留：收到 IM 消息后发现 endpoint，endpoint 同一时刻只能绑定一个 Conversation，一个 Conversation 可以绑定多个 endpoint。

本设计只增加主动发送入口：桌面端先选择机器人，再选择该机器人可触达的用户，发送成功后建立或迁移 endpoint 绑定。不引入 cc-desktop 的复杂 IM 会话选择流程，也不改变 IM 端绑定向导。

第一阶段同时支持飞书单聊和机器人所在群聊。群聊目录由所选机器人凭证查询；机器人未加入的群不会出现在候选列表中。

## 2. 身份模型

endpoint 的稳定身份为：

```text
provider + channel_id + subject_type + subject_id
```

具体含义：

| 场景 | endpoint 身份 |
| --- | --- |
| 飞书单聊 | `feishu + 机器人 channel_id + direct + open_id` |
| 飞书群聊 | `feishu + 机器人 channel_id + group + chat_id` |

因此，同一个飞书用户通过两个不同机器人发送消息时，是两个 endpoint；两个 endpoint 可以分别绑定到不同 Conversation，也可以同时绑定到同一个 Conversation 并同时收到广播。

`channel_id` 是 HydroAgent 的机器人实例标识，`app_id` 是平台应用标识。相同 `provider` 下 `app_id` 不得重复注册；不同 provider 可以使用相同字符串的 App ID。

## 3. 主动发现与发送流程

桌面端流程固定为：

```text
选择机器人 channel
  -> 查询该 channel 可触达的用户或群聊
  -> 选择用户或群聊
  -> 生成 endpoint
  -> 平台主动发送
  -> 发送成功后绑定到当前 Conversation
```

用户列表必须由所选 channel 的凭证和应用可见范围返回。桌面端只接收展示所需字段，例如 `subject_id`、名称、部门、头像和可用状态；绝不返回 App Secret。

主动发送使用平台稳定 ID（飞书为 `open_id`），名称只用于展示。平台拒绝发送时不得建立绑定，并向桌面端返回可读错误，例如应用不可见、用户不在可见范围或权限不足。

## 4. 绑定与静默转移

主动发送成功后，endpoint 归属当前 Conversation。

如果 endpoint 当前未绑定，直接建立 `joining -> active` 绑定。主动发送场景默认不补发 Conversation 历史摘要，避免定时任务或首次通知意外暴露历史内容。

如果 endpoint 已绑定旧 Conversation，执行静默转移：

1. 清除旧 Conversation 对该 endpoint 的运行态归属；
2. 推进 endpoint generation，使旧 Conversation 尚未发送的队列消息失效；
3. 将 endpoint 绑定到新 Conversation；
4. 为新旧 Conversation 发布完整快照，桌面端同步更新；
5. 保留旧 Conversation、消息、Run 和审计记录，不删除历史。

转移不需要 IM 用户确认。这里的“静默”表示不要求用户参与，不表示桌面端隐藏状态变化。

同一 endpoint 的转移必须串行化。绑定、转移、解绑和最终投递检查共享 endpoint 级别的互斥关系，避免旧会话和新会话同时向同一个用户发送。

## 5. 持久化收件人与运行态绑定

运行态绑定仍然是易失状态，重启后清空。为了支持定时任务，主动收件人不能只依赖发现缓存，需单独保存收件人目标：

```text
im_recipient_target
  provider
  channel_id
  subject_type
  subject_id
  display_name
  status
  last_verified_at
  last_error
```

收件人目标只表示“可以尝试向谁发送”，不等同于当前绑定。定时任务保存目标身份和目标 Conversation；执行时重新检查 channel 状态和收件人可达性，再走主动发送与静默转移流程。

删除或停用 channel 时，目标记录保留为不可用历史或随配置策略清理，但不得继续发送；当前绑定必须按 channel 清理并推进 generation。

## 6. 建议的服务契约

具体 URL 可按现有 API 风格落地，但语义保持以下边界：

当前 MVP 已落地飞书用户和群聊实现：

```text
GET  /im/channels/feishu/{channel_id}/recipients?subject_type=all|direct|group
POST /im/conversations/{conversation_id}/im/proactive-bind
```

收件人查询使用所选机器人的凭证，从飞书组织目录和群聊目录分页读取可见用户/群聊；当前每次最多返回 100 个目标，收件人持久化留到后续阶段。

### 查询主动收件人

```text
GET /im/channels/{provider}/{channel_id}/recipients?subject_type=all|direct|group
```

参数支持搜索词和分页。返回所选 channel 可触达的用户/群目标，不返回密钥。

### 主动发送并绑定

```text
POST /im/conversations/{conversation_id}/im/proactive-bind
```

请求至少包含：

```json
{
  "provider": "feishu",
  "channel_id": "bot-a",
  "subject_type": "group",
  "subject_id": "oc_xxx",
  "display_name": "产品群",
  "text": "可选的首条消息"
}
```

服务端必须在发送成功后返回 endpoint、当前 binding、是否发生转移和投递结果。失败响应不得留下 active 绑定。

## 7. 桌面端交互

绑定入口分成两类：

- “绑定已发现 endpoint”：沿用现有面板，只显示当前进程发现的目标；
- “主动发送并绑定”：先选机器人，再按“用户/群聊”筛选、搜索并选择收件人，明确显示机器人名称、收件人名称和目标类型。

已绑定到其他 Conversation 的主动目标仍允许选择，因为主动发送场景需要支持无人值守转移；确认页显示“发送成功后将切换该机器人与该用户的当前会话”。自动化任务调用同一服务契约，不依赖桌面端页面状态。

## 8. 安全与失败处理

- 收件人查询和发送始终绑定到明确的 `channel_id`，禁止跨机器人复用用户列表或凭证。
- 只保存 App ID、channel 配置引用和收件人稳定 ID；App Secret 继续放在本地密钥存储。
- 收件人查询失败不影响已有绑定和历史目标；发送失败不改变旧绑定。
- 发送成功但绑定提交失败时，记录明确的待收敛状态并允许重试；不得伪装成已绑定。
- 旧 generation 的排队事件必须标记为 `skipped_unbound`，不能投递给已经转移的用户。

## 9. 实现顺序与验收

1. 增加按 channel 查询飞书可触达用户和群聊的 transport/API 能力。
2. 增加主动收件人目标模型和最小持久化结构。
3. 在 BindingRegistry 增加原子“绑定或静默转移”操作。
4. 增加桌面端机器人选择、用户搜索、发送并绑定界面。
5. 让定时任务引用持久化收件人目标并复用主动发送服务。

至少覆盖以下测试：

- 同一用户在不同机器人下生成不同 endpoint；
- 两个不同机器人 endpoint 可同时绑定同一 Conversation；
- 同一机器人 + 用户从旧 Conversation 静默转移到新 Conversation；
- 转移后旧 generation 的消息不再投递；
- 发送失败不改变旧绑定；
- 重启后收件人目标仍可用于定时任务，运行态绑定按现有规则清空。

## 10. 与 S3 审批闭环的交接

本设计在 S2 阶段冻结为主动发送与绑定基线。S3 不修改主动绑定的 endpoint 身份、静默转移、generation 校验或失败不改旧绑定的规则；审批卡片必须复用这些现有状态：

- 卡片回调先校验 endpoint 当前仍绑定目标 Conversation，再进入统一 `Approval` 决策；解绑后的旧卡片必须拒绝。
- 主动发送产生的 `joining` / `active` 状态和投递回执继续由 S2 的 Gateway 管理，S3 只增加审批交互类型和审计字段。
- S3 的真实验收应覆盖“桌面端主动绑定后发送审批”“审批期间主动转移/解绑”“卡片更新失败”的组合场景，确保不会把旧 generation 的审批结果投递到新 Conversation。
