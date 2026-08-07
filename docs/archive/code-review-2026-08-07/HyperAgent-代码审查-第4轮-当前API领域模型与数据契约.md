# HyperAgent 代码审查：第 4 轮 — 当前 API、领域模型与数据契约

日期：2026-08-06

本轮只检查当前基准是否自洽：前后端 DTO/类型、领域模型、当前 SQLite schema、错误语义、空值与排序约定、幂等性，以及内部字段是否越过公开边界。

本轮不评估历史版本兼容、旧客户端支持或长期迁移策略。`Store.migrate()` 中看到的旧字段迁移、清理策略和开发数据保留问题，统一留到第 10 轮“新基准、兼容策略与清理收尾”处理。

## 1. 检查范围

主要对照文件：

- `backend/app/models.py`：Pydantic 领域模型、枚举、默认值、归一化规则。
- `backend/app/main.py`：FastAPI 请求模型、路由响应、HTTP 错误映射。
- `backend/app/store.py`：SQLite schema、row -> model 映射、排序、空值、幂等规则。
- `frontend/src/api.ts`：前端 TypeScript DTO 与 API 调用假设。
- 相关测试：`backend/tests/test_project_lifecycle.py`、`backend/tests/test_conversation_management.py`、`backend/tests/test_conversation_model_api.py`、`backend/tests/test_project_resources.py`、`backend/tests/test_store.py`、`frontend/src/__tests__/api.test.ts`、`frontend/src/__tests__/PreviewRail.test.tsx` 等。

辅助验证：

- `npx gitnexus status`：索引为当前提交 `54461ea`，未 stale。
- 临时数据目录 + `TestClient` 验证了若干错误语义，不使用真实本机数据。

## 2. 总体结论

当前数据契约总体是可工作的，特别是项目/Chat 列表、资源内容编辑、模型 Profile/Capability、排序和基本生命周期这几条主路径，都有较明确的模型和测试覆盖。

本轮发现 3 个需要处理的问题，其中 1 个是当前 API 契约与实现不一致导致的 500，另外 2 个是错误语义不自洽；还发现 1 个建议收敛的公开响应边界。它们都不是“大范围重构”问题，适合用小补丁和针对性测试解决。

## 3. 发现的问题

### C-1：`permission-policy` 显式字段契约会触发 500

优先级：P1  
置信度：高  
建议处理：当前修复

证据：

- `ProjectPermissionPolicyRequest` 注释声明接口“Accept either a preset name or explicit policy fields”，并且 `verify_at_least_one_source()` 允许只提供任意一个显式字段：`backend/app/main.py:217-236`。
- 但路由在没有 `preset` 时直接构造 `PermissionPolicy(execution_backend=body.execution_backend, filesystem_read=body.filesystem_read, filesystem_write=body.filesystem_write, execute=body.execute)`：`backend/app/main.py:375-386`。
- `PermissionPolicy` 的这些字段都有默认值，但显式传入 `None` 不等于省略；Pydantic 会校验失败：`backend/app/models.py:43-51`。
- 临时验证：`PUT /projects/{id}/permission-policy`，body 为 `{"filesystem_read":"allow"}`，返回 `500 Internal Server Error`。
- 现有测试只覆盖了 `preset` 和“四个显式字段全部提供”的成功路径：`backend/tests/test_project_lifecycle.py:92-125`，没有覆盖部分显式字段。

影响：

- 这是当前 API 自身的契约缺陷，不是历史兼容问题。
- 前端目前主要调用 `saveProjectPermissionPreset()`，所以 UI 主路径不会立即断；但 API 已明确暴露“显式 policy 字段”能力，任何调试、未来 UI 或第三方调用都可能收到 500。
- 500 会把客户端错误伪装成服务端故障，不利于诊断和自动恢复。

建议：

- 二选一收窄契约：
  - 若只支持完整显式 policy：请求模型应要求四个显式字段全部存在，缺字段返回 422/400。
  - 若支持部分更新：路由应从当前项目 policy 或默认 policy 合并未提供字段，再构造 `PermissionPolicy`。
- 加测试：部分显式字段、空 body、字段非法值、缺失项目。

### C-2：发送消息接口把不存在的 Chat 映射为 409

优先级：P2  
置信度：高  
建议处理：当前修复

证据：

- `send_message()` 将 `KeyError`、`RuntimeError`、`ValueError` 全部映射成 409：`backend/app/main.py:855-861`。
- `RuntimeService.start()` 进入时先读取 runtime binding：`backend/app/service.py:150-158`；不存在的 conversation 会触发 `Store.binding()` 的 `KeyError("Runtime binding not found")`：`backend/app/store.py:1505-1509`。
- 临时验证：`POST /conversations/missing/messages` 返回 `409 {"detail":"'Runtime binding not found'"}`。
- 其他相邻接口对 `KeyError` 通常映射为 404，例如审批、取消、创建/读取/修改 Chat：`backend/app/main.py:760-852`。

影响：

- 404 与 409 的语义被混淆：不存在是定位失败，冲突是当前状态不能执行。
- 前端 `api.request()` 只抛出 `detail` 文本：`frontend/src/api.ts:90-101`，错误分类丢失后，UI/日志只能看到“Runtime binding not found”，很难判断是 Chat 不存在、内部绑定损坏，还是状态冲突。
- 现有测试覆盖了“已归档 Chat 不能发消息返回 409”：`backend/tests/test_conversation_management.py:43-78`，但没有覆盖 missing conversation 的发送语义。

建议：

- 在 `send_message()` 中拆分异常映射：
  - `KeyError` -> 404；
  - `RuntimeError` -> 409；
  - `ValueError` -> 400，或明确证明它只代表运行态冲突后保留 409。
- 增加 `POST /conversations/missing/messages` 的回归测试。
- 若“conversation 存在但 runtime binding 缺失”被视为数据损坏，应给出不同于普通 404 的内部错误或可恢复错误，不要让客户端误判为用户操作冲突。

### C-3：SSE 事件接口对不存在的 Run 先返回 200，再异常结束

优先级：P2  
置信度：中高  
建议处理：当前修复或记录待办

证据：

- `run_events()` 不在创建 `StreamingResponse` 前校验 run 是否存在：`backend/app/main.py:875-881`。
- `RuntimeService.events()` 在生成器内部调用 `self.store.run(run_id)` 判断终态：`backend/app/service.py:562-572`。
- `Store.run()` 对不存在的 run 抛出 `KeyError("Run not found")`：`backend/app/store.py:1180-1184`。
- 临时验证：`GET /runs/missing/events` 返回 `200`，`content-type: text/event-stream`，响应体为空；因为异常发生在 streaming generator 内部，HTTP 状态已经无法改成 404。

影响：

- API 错误语义不自洽：同样是 missing run，`POST /runs/missing/cancel` 已测试为 404：`backend/tests/test_run_cancellation.py:501-515`。
- EventSource 客户端会把它看成连接异常或自然结束，而不是明确的资源不存在。
- 当前前端只用后端返回的 run id 创建 EventSource：`frontend/src/api.ts:195-204`，因此主路径风险有限；但断线恢复、旧缓存或手工调试会变得难诊断。

建议：

- 在 `run_events()` 返回 `StreamingResponse` 前先 `store.run(run_id)`；`KeyError` 映射 404。
- 保留生成器内的状态轮询，但不要把“资源不存在”推迟到流开始之后。
- 增加 missing run 的 SSE 回归测试。

### C-4：`ConversationDetail.runs` 暴露内部运行快照，前端契约却基本不消费

优先级：P3  
置信度：中  
建议处理：记录待办，和安全整改一起收敛响应 DTO

证据：

- 后端 `Run` 模型包含 `model_snapshot`、`capability_snapshot`、`permission_policy`、`error_code`、`started_at`、`finished_at` 等内部运行字段：`backend/app/models.py:327-340`。
- `ConversationDetail` 直接返回 `runs: list[Run]`：`backend/app/models.py:363-368`；`GET /conversations/{conversation_id}` 直接返回 `store.conversation_detail()`：`backend/app/main.py:772-777`。
- `RuntimeService._snapshot()` 会把 profile 的非密钥字段写入 run snapshot，包括 base_url、api_key_env、transport/proxy 设置、时间戳等：`backend/app/service.py:296-305`。
- 前端 `Run` 类型只声明并使用 `id`、`trigger_message_id`、`status`、`sequence`、`error_message`、`capability_snapshot`、`permission_policy` 的一小部分：`frontend/src/api.ts:13`；前端搜索未发现 `model_snapshot` 消费。

影响：

- 这不是第 2 轮那种“明文密钥泄露”级别问题；`api_key` 没有进入 run snapshot。
- 但它把运行内部快照当作公开 detail 响应的一部分，和前端 DTO 的实际消费范围不一致。
- 后续如果 snapshot 增加工具配置、路径、供应商参数或调试信息，容易在无意识中扩大公开响应面。

建议：

- 建立显式 `RunSummary`/`RunDetail` 响应 DTO，只返回前端当前需要的字段。
- 如果 `capability_snapshot` 或 `permission_policy` 是 UI 必需字段，应命名为明确的公开字段；否则放到单独 debug/diagnostic 路由。
- 这项可以和第 2 轮的密钥响应整改一起做，不建议为了它单独大改领域模型。

## 4. 明确检查后暂不建议修改的点

### 前端 `Project` 类型少于后端字段

后端 `Project` 包含 `created_at`、`last_opened_at`：`backend/app/models.py:294-302`，前端 `Project` 未声明这些字段：`frontend/src/api.ts:8`。

当前不建议修改。理由：

- 前端没有消费这些字段。
- TypeScript 结构类型允许响应对象包含额外字段。
- 当前排序不依赖 `last_opened_at`，而由 `list_order` 控制：`backend/app/store.py:405-433`。

除非后续 UI 要展示最近打开时间，否则不需要为了“类型完全等长”改动。

### 前端 `Conversation` 类型没有 `created_at` / `archived_at`

后端公开的是 `ConversationSummary`，只包含 `updated_at` 和 `active_run_status`，不包含 `created_at` / `archived_at`：`backend/app/models.py:305-313`。

当前不建议修改。理由：

- 当前 Chat 列表排序由 `list_order, id` 控制：`backend/app/store.py:524-537`。
- 归档筛选由 `lifecycle_state` 控制，前端不需要知道 `archived_at`。
- 测试已覆盖 active/archived 列表过滤：`backend/tests/test_conversation_management.py:43-78`。

### 资源内容契约基本自洽

资源读取使用 query path，保存使用 body path；两者都经 `project_resource_path()` 做项目内解析：`backend/app/main.py:566-577`、`backend/app/main.py:611-661`。

当前不建议统一为单一传参形式。理由：

- GET 用 query、PUT 用 body 符合常见 HTTP 使用习惯。
- 路径逃逸、stale revision、UTF-8 大小限制已有测试覆盖：`backend/tests/test_project_resources.py:19-50`、`backend/tests/test_project_resources.py:137-151`。
- 当前更高价值的问题在错误语义和公开响应边界。

### 排序约定基本清晰

项目列表按状态过滤后 `ORDER BY list_order, id`：`backend/app/store.py:405-433`；Chat 列表按项目和生命周期过滤后 `ORDER BY list_order, id`：`backend/app/store.py:524-583`。

当前不建议改成 `updated_at` 或 `last_opened_at` 排序。理由：

- 用户可拖拽排序时，`list_order` 是更稳定的用户意图。
- 现有测试已覆盖项目排序和 Chat 排序按列表状态隔离：`backend/tests/test_project_lifecycle.py`、`backend/tests/test_store.py`。

### 模型 Capability 删除的幂等性是合理的

`delete_model_capability()` 明确注释为 unknown ID 幂等，并返回刷新后的 catalog：`backend/app/store.py:1485-1497`；路由再返回 `model_catalog_response()`：`backend/app/main.py:1054-1063`。

当前不建议把 unknown model id 改成 404。这里的幂等删除更适合前端“移除本地能力覆盖”的操作体验。

## 5. 测试缺口

建议补充以下聚焦测试，不需要扩大成完整 API contract 测试矩阵：

1. `PUT /projects/{id}/permission-policy`
   - 部分显式字段应返回预期结果或预期 4xx；
   - 空 body 返回 422/400；
   - 非法字段值返回 422；
   - missing project 返回 404。
2. `POST /conversations/{missing}/messages`
   - missing conversation 返回 404；
   - archived conversation 仍返回 409；
   - 空内容仍由 Pydantic 返回 422。
3. `GET /runs/{missing}/events`
   - 建立 stream 前返回 404；
   - 已结束 run 仍发送历史事件并正常 `end`。
4. `GET /conversations/{id}`
   - 若收敛 `RunSummary`，增加响应字段白名单测试，防止内部 snapshot 再次无意外露。

## 6. 建议处理顺序

1. 先修 C-1：这是唯一已验证会变成 500 的当前契约问题。
2. 再修 C-2 和 C-3：统一 missing resource 的 404 语义。
3. C-4 与第 2 轮安全问题一起设计 DTO 收敛，不急于单独重构。

这轮没有发现需要大规模拆分、重建 schema 或提前展开迁移策略的问题。涉及清理旧字段、重建基准、删除开发数据的判断，保留到第 10 轮。
