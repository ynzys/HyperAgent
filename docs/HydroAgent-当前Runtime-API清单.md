# HyperAgent 当前 Runtime API 清单

> 根据 `backend/app/main.py`、`backend/app/web_auth.py` 和 `frontend/src/api.ts` 整理。
> 桌面与 Web 分别使用本机运行时和账号 API。以下为常用路由，路径中的 `{id}` 表示对应资源的 ID。
>
> 本文只列**当前可用**的 HTTP/SSE 合同，不展开未来设计 API。设计文档中的目标接口一律不算当前合同，两者冲突时以本文与代码为准。

## 1. 鉴权与数据根

- 写令牌：所有写方法（POST/PUT/PATCH/DELETE）需要 `X-HyperAgent-Request-Token` 头，令牌来自 `GET /runtime/request-token`。Host 白名单默认 `127.0.0.1:{port}`、`localhost:{port}`，可用 `HYPERAGENT_ALLOWED_HOSTS` 追加。
- 桌面数据根由 `HYPERAGENT_DATA_DIR` 指定。安装版默认为 `%USERPROFILE%\.hyperagent`，开发版默认为 `%USERPROFILE%\.hyperagent-dev`。业务库为该目录下的 `foundation.sqlite3`。
- Web profile 由 `HYPERAGENT_MODE=web` 显式启用；独立路径分别为 `HYPERAGENT_WEB_DATA_DIR` 和 `HYPERAGENT_WEB_PROJECT_ROOT`，不能与桌面数据/项目目录重叠。Web 使用登录 session 或 `Authorization: Bearer ha.<key-id>.<secret>`，项目、会话、Run、附件和文件资源均按账号 owner 校验。
- Web 管理面只接受管理员 session、角色和 CSRF；普通服务 Key 不能访问用户管理、模型/MCP/Agent/Skill 配置接口。旧 `/agent/v1/*`、`/admin/agent-service-apps*` 和 `X-HyperAgent-App-Key` 入口在 Web profile 下 fail-closed；新客户端使用 `/api/web/v1/*`，详见[统一访问 Key 使用与客户端接入指南](HyperAgent-Web统一访问Key使用与客户端接入指南.md)。

## 2. 运行与系统

以下第 2–5 节默认描述桌面/本机 Runtime 路由；Web 多用户客户端应使用第 7 节的 `/api/web/v1/*` 合同，不能把桌面写令牌或本机路径 API 暴露给外部程序。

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
| POST | `/conversations/{id}/messages` | 发送 `content` 或 `attachment_ids`。可选 `capability_refs`、`agent_mode`（`direct` 或 `delegate`）、`explicit_agent`、`reasoning_level` 和 `use_model_default`。 |
| DELETE | `/conversations/{id}/attachments/{attachment_id}` | 删除所属会话中的草稿或已发送附件，保留已保存的项目副本。 |
| POST | `/conversations/{id}/context-usage` | 上下文估算（不调用 Provider）。 |
| POST | `/conversations/{id}/compact` | 手动压缩上下文。 |
| POST | `/approvals/{id}/decision` | 审批决策（approve/reject）。 |
| POST | `/runs/{id}/cancel` | 取消 Run（尽力而为）。 |
| GET | `/runs/{id}/events` | SSE 事件流；支持 `last-event-id` 头或 `after=` 参数续传；结束事件为 `event: end`。 |

SSE 事件 kind（完整语义与载荷见 [RunEvent 当前合同](RunEvent-当前合同.md)）：`runtime`、`run.status`、`assistant_delta`、`assistant_reasoning`、`assistant.segment`、`context_compacted`、`context_summary`、`tool.started`、`tool.completed`、`tool.failed`、`approval_required`、`approval_resolved`、`skill.loaded`、`capability.snapshot.updated`、`vision_input_rejected`、`model_usage`、`completed`、`error`、`cancelled`、`end`。

会话详情响应中的每个 Run 保留 `latest_usage` 作为最近一次模型调用用量，并提供可选的 `usage_summary` 作为整个 Run 的去重累计和 Agent 分组。累计值按维度标注完整性，任一调用缺少该维度时返回 `null`；旧服务或旧记录可没有 `usage_summary`。

## 5. 模型与资源

| 方法 | 路径 | 说明 |
|---|---|---|
| GET/POST | `/model-profiles` | Profile 列表 / 新建或更新（upsert，含 key 更新/清除）。 |
| GET | `/model-profiles/{id}/api-key` | 读明文 key（写令牌 + 本机 Host 白名单）。 |
| DELETE | `/model-profiles/{id}` | 删除 Profile。 |
| POST | `/model-profiles/{id}/default` | 设为默认。 |
| POST | `/model-profiles/models/preview` | 未保存连接发现模型。 |
| POST | `/model-profiles/models/detect-protocol` | 探测端点支持 `chat/completions` 还是 `responses`，不发模型请求、不消耗 token。 |
| GET/PUT | `/model-profiles/{id}/models` | 查询或保存模型目录，发现结果可包含 `provider_output_limit`。 |
| POST | `/model-profiles/{id}/models/refresh` | 刷新模型目录。 |
| PUT | `/model-profiles/{id}/model-capabilities` | 按 `model_id` 保存上下文、视觉、温度、推理及输出设置。输出字段的更新规则见下文。 |
| DELETE | `/model-profiles/{id}/model-capabilities?model_id=…` | 删除指定模型的能力记录。 |
| POST | `/model-profiles/{id}/model-capabilities/auto` | 提交 `model_id`，获取上下文窗口、视觉能力或模型输出上限。保留已配置的单次最大输出。 |
| GET | `/projects/{id}/tree` | 资源树（分页，offset）。 |
| GET/PUT | `/projects/{id}/resources/content` | 读/写文本资源（revision 乐观锁）。 |
| GET | `/projects/{id}/resources/blob` | 二进制资源字节。 |
| GET | `/projects/{id}/resources/preview/{path}` | HTML/图片预览（独立 origin）。 |
| POST | `/projects/{id}/resources/upload` | multipart 表单包含 `file` 和可选目录 `path`，默认项目根。单文件上限 500 MiB，重名返回 409。 |
| POST | `/projects/{id}/resources/rename`、`/open`、`/reveal` | 资源操作。 |
| DELETE | `/projects/{id}/resources` | 删除资源。 |
| POST | `/external/open` | 打开外部 URL。 |

### 模型输出字段的更新规则

桌面与 Web 管理员共用以下规则。以 `{"model_id":"example","manual_output_limit":65536,"max_output_tokens":32768}` 为例，端点未提供上限时，手动记录模型上限为 `65536`，每次普通对话最多请求 `32768` 个输出 token。

- PUT 省略输出字段会保留原值，显式传 `null` 清除对应设置。数值必须是正整数，`0` 无效。
- `provider_output_limit` 来自模型发现。已存在端点上限时，不能通过能力编辑接口修改或清除 `manual_output_limit`。
- 单次最大输出不能超过当前已知上限。若刷新后上限变小，保留原设置，后续请求按较小值发送。具体映射见[模型协议](design/model-provider-protocols.md#output-token-limits)。

## 6. 设计中 / 非当前合同

- 当前可用 API 见上文第 2-5 节；`GET /runs/{id}/events` 已支持 `last-event-id` 头与 `after=` 参数续传。
- 设计文档（如 `通用Agent能力运行时详细设计.md`）中的目标 API、typed event parser、capability/approval 扩展路由等均属未来合同，不作为当前实现依据。两者冲突时以本文与代码为准。

## 7. Web 账号、统一访问 Key 与 Agent Service（当前合同）

以下路由仅在 `HYPERAGENT_MODE=web` 可用。浏览器使用 `/api/web/v1/auth/*` 的 Cookie session；客户端使用 `/api/web/v1/*` 的 Bearer Key。新 Key 只在创建响应中展示一次，数据库只保存摘要。旧 `/agent/v1/*`、`/admin/agent-service-apps*` 和 `X-HyperAgent-App-Key` 入口不属于当前 Web 合同。

| 方法 | 路径 | 需要的认证/Scope | 说明 |
|---|---|---|---|
| GET | `/api/web/v1/auth/me/permissions` | Web session | 当前账号有效授权、项目和申请状态。 |
| GET/POST | `/api/web/v1/me/access-keys` | session；创建需 CSRF + 当前密码 | 查看或创建账号 Key；创建响应只返回一次明文。 |
| POST | `/api/web/v1/me/access-keys/{key_id}/revoke` | session + CSRF | 撤销本账号 Key。 |
| GET | `/api/web/v1/models/{profile_id}/catalog` | `catalog:read` | 查询账号获准使用的模型目录与能力。 |
| PUT/DELETE | `/api/web/v1/models/{profile_id}/capabilities` | 管理员 session + CSRF | 保存模型能力或通过 `model_id` 查询参数删除。 |
| POST | `/api/web/v1/models/{profile_id}/capabilities/auto` | 管理员 session + CSRF | 自动获取单个模型能力。 |
| POST | `/api/web/v1/models/{profile_id}/catalog/refresh` | 管理员 session + CSRF | 刷新模型目录。 |
| POST | `/api/web/v1/projects/{project_id}/resources/upload` | `workspace:write` | multipart 表单包含 `file` 和可选目录 `directory`。 |
| POST | `/api/web/v1/projects/{project_id}/resources/from-attachment` | `workspace:write` | JSON 包含 `conversation_id`、`attachment_id` 和可选目录 `directory`。 |
| DELETE | `/api/web/v1/conversations/{conversation_id}/attachments/{attachment_id}` | `attachments:write` | 删除本账号会话中的附件。 |
| GET | `/api/web/v1/projects` | `catalog:read` | 列出当前账号可见项目。 |
| POST | `/api/web/v1/projects/{project_id}/conversations` | `sessions:create` | 创建账号项目内会话。 |
| POST | `/api/web/v1/conversations/{conversation_id}/messages` | `runs:create` | 发送消息并创建 Run。 |
| GET | `/api/web/v1/runs/{run_id}/event-log` 或 `/events` | `runs:read` | 读取持久事件或实时 SSE。 |
| POST | `/api/web/v1/runs/{run_id}/cancel` | `runs:cancel` | 取消当前账号可见 Run。 |
| GET/PUT | `/api/web/v1/projects/{project_id}/agent-service/integration` | `catalog:read` / `agent-service:sync` | 查询或同步客户端 Agent Profile 与项目 MCP。 |
| GET/POST | `/api/web/v1/projects/{project_id}/agent-service/sessions` | `sessions:read` / `sessions:create` | 查询或创建外部 Agent Service 会话。 |

完整 scope、请求体和 Geotech 接入示例见[统一访问 Key 使用与客户端接入指南](HyperAgent-Web统一访问Key使用与客户端接入指南.md)。
