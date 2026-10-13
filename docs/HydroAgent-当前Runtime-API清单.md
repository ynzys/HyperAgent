# HydroAgent 当前 Runtime API 清单

> 事实来源：`backend/app/main.py` 路由与 `frontend/src/api.ts` 的实际消费。
> 复核日期：2026-10-13。当前版本带 `id:` 前缀与 `last-event-id`/`after` 续传的 SSE 事件流（见 [B3 修复]），并在 Web mode 下提供管理员管理的嵌入式 Agent Service 合同。
>
> 本文只列**当前可用**的 HTTP/SSE 合同，不展开未来设计 API。设计文档中的目标接口一律不算当前合同，两者冲突时以本文与代码为准。

## 1. 鉴权与数据根

- 写令牌：所有写方法（POST/PUT/PATCH/DELETE）需要 `X-HydroAgent-Request-Token` 头，令牌来自 `GET /runtime/request-token`。Host 白名单默认 `127.0.0.1:{port}`、`localhost:{port}`，可用 `HYDROAGENT_ALLOWED_HOSTS` 追加。
- 数据根：`HYDROAGENT_DATA_DIR`（默认 `%USERPROFILE%\.hydroagent`），业务库为该目录下的 `foundation.sqlite3`。
- Web profile 由 `HYDROAGENT_MODE=web` 显式启用；独立路径分别为 `HYDROAGENT_WEB_DATA_DIR` 和 `HYDROAGENT_WEB_PROJECT_ROOT`，不能与桌面数据/项目目录重叠。当前 `start-web.ps1` 固定监听 `127.0.0.1`，Web 模式目前没有用户登录或多用户资源归属校验。
- Web 管理员的 `/admin/agent-service-apps*` 使用 `X-HydroAgent-Request-Token`；外接应用的 `/agent/v1/*` 使用 `X-HydroAgent-App-Key`。后者只授予对应 app 的嵌入式会话范围，不是用户登录令牌。

## 2. 运行与系统

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 健康检查。 |
| GET | `/runtime/request-token` | 取写令牌（带 Origin 校验）。 |
| GET/PUT | `/context-settings` | 全局自动压缩阈值。 |
| GET/PUT | `/application-settings` | 默认 Web 地址与默认权限预设。 |
| GET | `/schedules` | 定时任务列表（含下次运行、接下来三次运行时间与需要介入的状态）。 |
| GET | `/schedules/preview?cron=&timezone=` | 保存前校验表达式并预览接下来三次运行时间。 |
| POST | `/schedules` | 新建定时任务；同时创建任务专属会话。 |
| PATCH/DELETE | `/schedules/{id}` | 修改（改表达式/时区/重新启用会重算下次运行）或删除任务。 |
| POST | `/schedules/{id}/run` | 立即运行一次，不改变既定计划。 |
| GET | `/schedules/{id}/runs?limit=` | 该任务聊天里最近几次运行（时间、状态、失败原因）。 |

## 3. 项目与会话

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/projects?state=` | 项目列表（active/archived/removed）。 |
| POST | `/projects/open` | 从本地目录注册项目。 |
| POST | `/projects/choose-folder` | 本机目录选择（浏览器 fallback）。 |
| GET | `/projects/{id}` | 项目 + 会话列表。 |
| PATCH | `/projects/{id}` | 重命名项目。 |
| POST | `/projects/{id}/archive`、`/restore`、`/remove`、`/restore-to-list` | 归档/恢复/移除/恢复回列表。 |
| POST | `/projects/{id}/open-directory` | 打开项目目录。 |
| DELETE | `/projects/{id}` | 删除项目（保留源目录）。 |
| PUT | `/projects/order` | 项目排序。 |
| GET/PUT | `/projects/{id}/permission-policy` | 读取/保存项目权限策略（preset 或完整策略）。 |
| GET | `/projects/{id}/conversations?state=` | 会话列表。 |
| PUT | `/projects/{id}/conversations/order` | 会话排序。 |
| POST | `/projects/{id}/conversations` | 创建会话。 |
| GET | `/conversations/{id}` | 会话详情（消息/运行/审批/产物）。 |
| GET | `/events` | 全局 SSE 推送流：Run 启动/终态时下发 `{kind, conversation_id, run_id, status, occurred_at}`，供打开的界面发现非本端发起的运行（定时任务）。每 15 秒一个 keep-alive 注释帧。 |
| PATCH | `/conversations/{id}` | 重命名会话。 |
| PATCH | `/conversations/{id}/model-profile` | 切换会话模型。 |
| POST | `/conversations/{id}/archive`、`/restore` | 归档/恢复会话。 |
| DELETE | `/conversations/{id}` | 删除会话。 |

## 4. 消息、Run 与 SSE

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/conversations/{id}/messages` | 发送消息，创建/加入 Run。 |
| POST | `/conversations/{id}/context-usage` | 上下文估算（不调用 Provider）。 |
| POST | `/conversations/{id}/compact` | 手动压缩上下文。 |
| POST | `/approvals/{id}/decision` | 审批决策（approve/reject）。 |
| POST | `/runs/{id}/cancel` | 取消 Run（尽力而为）。 |
| GET | `/runs/{id}/events` | SSE 事件流；支持 `last-event-id` 头或 `after=` 参数续传；结束事件为 `event: end`。 |

SSE 事件 kind（完整语义与载荷见 [RunEvent 当前合同](RunEvent-当前合同.md)）：`runtime`、`run.status`、`assistant_delta`、`assistant_reasoning`、`assistant.segment`、`context_compacted`、`context_summary`、`tool.started`、`tool.completed`、`tool.failed`、`approval_required`、`approval_resolved`、`skill.loaded`、`capability.snapshot.updated`、`vision_input_rejected`、`model_usage`、`completed`、`error`、`cancelled`、`end`。

## 5. 模型与资源

| 方法 | 路径 | 说明 |
|---|---|---|
| GET/POST | `/model-profiles` | Profile 列表 / 新建或更新（upsert，含 key 更新/清除）。 |
| GET | `/model-profiles/{id}/api-key` | 读明文 key（写令牌 + 本机 Host 白名单）。 |
| DELETE | `/model-profiles/{id}` | 删除 Profile。 |
| POST | `/model-profiles/{id}/default` | 设为默认。 |
| POST | `/model-profiles/models/preview` | 未保存连接发现模型。 |
| POST | `/model-profiles/models/detect-protocol` | 探测端点支持 `chat/completions` 还是 `responses`，不发模型请求、不消耗 token。 |
| GET | `/model-profiles/{id}/models` | 已缓存模型目录。 |
| POST | `/model-profiles/{id}/models/refresh` | 刷新模型目录。 |
| PUT/DELETE | `/model-profiles/{id}/model-capabilities` | 保存/删除模型能力（`context_window`、`vision_state`：`supported` / `unsupported` / `unknown`），来源记为 `manual`；`unknown` 以 `vision_source=unknown` 存储。 |
| POST | `/model-profiles/{id}/model-capabilities/auto` | 用该端点公布的上下文窗口覆盖单个模型，来源恢复为 `provider`。 |
| GET | `/projects/{id}/tree` | 资源树（分页，offset）。 |
| GET/PUT | `/projects/{id}/resources/content` | 读/写文本资源（revision 乐观锁）。 |
| GET | `/projects/{id}/resources/blob` | 二进制资源字节。 |
| GET | `/projects/{id}/resources/preview/{path}` | HTML/图片预览（独立 origin）。 |
| POST | `/projects/{id}/resources/rename`、`/open`、`/reveal` | 资源操作。 |
| DELETE | `/projects/{id}/resources` | 删除资源。 |
| POST | `/external/open` | 打开外部 URL。 |

## 6. 设计中 / 非当前合同

- 当前可用 API 见上文第 2-5 节；`GET /runs/{id}/events` 已支持 `last-event-id` 头与 `after=` 参数续传。
- 设计文档（如 `通用Agent能力运行时详细设计.md`）中的目标 API、typed event parser、capability/approval 扩展路由等均属未来合同，不作为当前实现依据。两者冲突时以本文与代码为准。

## 7. Web 管理与嵌入式 Agent Service（当前合同）

以下路由仅在 `HYDROAGENT_MODE=web` 可用。`/admin/agent-service-apps*` 路由均要求 `X-HydroAgent-Request-Token`；`/agent/v1/*` 路由均要求有效的 `X-HydroAgent-App-Key: ha1.<app_id>.<secret>`。完整 app key 仅在注册/轮换响应中返回一次，数据库只保存其 SHA-256 摘要和 UI 用前缀。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/admin/agent-service-apps` | 列出已登记应用及状态、前缀、时间信息；不返回完整密钥。 |
| GET/PUT | `/admin/agent-service-apps/visibility` | 读取/保存 `show_projects`；控制 Web 管理工程树是否显示外接应用创建的工程。仅隐藏列表，不删数据或撤销授权。 |
| POST | `/admin/agent-service-apps` | `{ "name": "..." }` 注册应用，自动生成 `app_id` 并立即签发密钥；响应包含 `{ "app", "api_key" }`。 |
| POST | `/admin/agent-service-apps/{app_id}/credential` | 轮换并返回一次新密钥；旧密钥立即失效。 |
| POST | `/admin/agent-service-apps/{app_id}/revoke` | 撤销密钥并禁用后续 app 请求。 |
| DELETE | `/admin/agent-service-apps/{app_id}` | 软删除应用、撤销密钥；历史会话记录保留。 |
| POST | `/agent/v1/sessions` | 按 `external_key` 为当前 app 创建或恢复会话；`agent_name` 当前只支持 `specialized-geotech-assistant`，`context` 可带业务上下文。每个 app 共享一个稳定服务端 Project，每个 external key 对应一个 Conversation。 |
| GET | `/agent/v1/sessions?external_key_prefix=` | 列出当前密钥所属 app 的会话，可按外部 key 前缀过滤。 |
| GET/DELETE | `/agent/v1/sessions/{session_id}` | 读取当前 app 所属会话详情 / 删除该会话。跨 app 查询统一返回 404。 |
| POST | `/agent/v1/sessions/{session_id}/messages` | 给当前 app 所属会话发消息并创建 Agent Run；响应含 `session_id`、`message_id`、Run 摘要和 `queued`。 |
| GET | `/agent/v1/runs/{run_id}` | 查询当前 app 所拥有会话内的 Run；跨 app Run 返回 404。 |

外接项目显示开关持久化于 Web data dir 的 `agent-service-management.json`。该能力仅为 app 凭证隔离，不提供 Web 用户身份、用户级资源授权或多租户边界；目前 Web 服务只用于 loopback 开发验证。
