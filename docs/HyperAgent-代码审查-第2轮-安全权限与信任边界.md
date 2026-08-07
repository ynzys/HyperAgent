# HyperAgent 代码审查第 2 轮：安全、权限与信任边界

> 日期：2026-08-06
>
> 基线：`54461ea`
>
> 状态：只读审查结论。本轮不修改代码。

## 检查范围

本轮按《HyperAgent 代码审查维度计划》的第 2 轮执行，重点检查：

- 本地 Runtime API 写入保护、Host/CORS/预览源隔离。
- 项目资源路径穿越、外部打开、资源预览边界。
- Project permission policy 到 DeepAgents tool/approval 的授权链。
- API key 存储、读取、日志脱敏和外联模型发现边界。

实际核查文件包括 `backend/app/main.py`、`backend/app/runtime.py`、`backend/app/service.py`、`backend/app/model_catalog.py`、`backend/app/models.py`、`frontend/src/api.ts`、`frontend/src/Settings.tsx`、`frontend/src-tauri/src/lib.rs` 和相关测试。

## 已确认问题

### S-1 高危：Host/DNS rebinding 可绕过本地写令牌

- 位置：`backend/app/main.py:95-102`、`backend/app/main.py:334-336`
- 证据：`require_runtime_write_token` 只在 `request.url.hostname == "127.0.0.1"` 且方法为写操作时校验 `X-HyperAgent-Request-Token`。如果请求 Host 不是 `127.0.0.1`，写接口不会进入令牌校验。
- 实测：同一个 `PUT /application-settings`，`Host: 127.0.0.1` 且无令牌返回 403；`Host: evil.example` 且无令牌返回 200。
- 影响：服务虽然监听本机，但浏览器 DNS rebinding 或错误 Host 入口可把恶意页面变成同源本地 Runtime 调用者，从而绕过写令牌。后续可串联项目注册、文件写入、API key 明文读取、发起 Run/批准工具等能力，形成远高于普通 CSRF 的本地执行风险。
- 置信度：高，当前代码和 TestClient 复验一致。
- 建议：当前修复。服务端应先做 Host 白名单，只接受 `127.0.0.1`/预期本地端口和明确的预览 host；写令牌校验不应依赖 Host 是否为 `127.0.0.1`。同时为任意 Host 写入绕过补回归测试。

### S-2 中危：明文 API key 读取端点是 GET，未纳入令牌保护

- 位置：`backend/app/main.py:968-972`、`frontend/src/api.ts:183`、`frontend/src/Settings.tsx:293-315`
- 证据：`GET /model-profiles/{profile_id}/api-key` 直接返回 `.env` 中的明文 API key；当前令牌中间件只保护非 GET/HEAD/OPTIONS。前端在“复制/显示 API key”时调用该端点。
- 影响：在正常浏览器 CORS 与预览源隔离下，普通远程网页不应直接读到该响应；但它是敏感读取，不应与普通只读配置接口同级。结合 S-1 的 Host 绕过后，该端点会成为凭据泄露链条的一环。
- 置信度：高。
- 建议：随 S-1 一并修复。敏感读取应要求同一实例令牌，或改为受保护的 POST/专用本机 IPC；至少补一个无令牌读取 API key 被拒绝的测试。

### S-3 中危：模型发现会把 API key 发送到用户传入的任意 OpenAI-compatible base URL

- 位置：`backend/app/main.py:978-996`、`backend/app/model_catalog.py:65-82`
- 证据：模型发现将 `base_url` 归一化后拼接 `/models`，并携带 `Authorization: Bearer <api_key>` 发起请求。当前产品允许用户配置任意 OpenAI-compatible endpoint，这本身是功能需求；风险在于外联目标缺少安全提示和服务端边界说明。
- 影响：如果 S-1 允许恶意页面写入或调用模型发现，则可把已保存 API key 发送到攻击者控制的 endpoint。即便 S-1 修复后，用户主动配置非可信 endpoint 时也存在凭据交付风险。
- 置信度：中高。
- 建议：不作为阻塞漏洞单独修复，但应在 S-1 修复后补边界：加载已保存 key 进行发现时要求受保护请求；UI 对非 HTTPS 或本地/内网 endpoint 给出明确提示；文档说明 OpenAI-compatible URL 是信任边界。

## 已核查通过的边界

- 项目资源路径：`project_resource_path()` 使用 `resolve()` + `relative_to(root)`，相关测试覆盖 `../outside` 和 preview 逃逸。
- 预览 localhost 源：`restrict_local_preview_origin` 阻止 `localhost` 访问 Runtime API，只允许 preview resource；已有测试覆盖 token 和普通 API 均返回 404。
- 外部 URL 打开：`ExternalUrlRequest` 只允许绝对 `http`/`https`，拒绝 `file://`。
- 权限链：Project permission policy 会进入 Run snapshot；`chat_only` 移除工具，受控模式通过 DeepAgents permissions/interrupts 与本地 shell interrupt 映射实现审批。
- 审批恢复：`decide_approval()` 从服务端持久化的 DeepAgents interrupt 重建 native resume，客户端只提交 approve/reject，不直接提交工具参数。
- 密钥持久化：API key 不写 SQLite，profile 列表只返回 `configured` 和长度；错误消息脱敏已有测试覆盖。

## 测试缺口

- 无 Host 白名单/DNS rebinding 绕过的回归测试。
- 无敏感 GET 端点必须带实例令牌的测试。
- 无“恶意 Host + 读取 API key + 写资源/发起 Run”的端到端负面用例。

## 处理建议

S-1 是本轮唯一建议立即修复的安全项；S-2 应并入同一修复，因为它是同一信任边界下的敏感读取；S-3 先记录为边界提示和后续文档/UI 强化，不建议在本轮扩展成 endpoint allow-list 重构。
