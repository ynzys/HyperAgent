# HyperAgent 当前实现与持久化边界

> 后续能力研发的执行顺序和阶段状态见 [能力扩展研发指南](HyperAgent-能力扩展研发指南.md)；本文只记录代码已经实现的事实和持久化边界。

> 本文描述当前工作区的桌面和 Web 实现。已发布内容按[发布记录](VERSIONING.md)核对。Web 客户端鉴权见[统一访问 Key 使用与客户端接入指南](HyperAgent-Web统一访问Key使用与客户端接入指南.md)。
>
> 用途：说明当前可运行系统的边界。其他设计文档描述目标架构或后续提案；两者冲突时，以本文件和代码为准。
>
> 后端在 `backend/pyproject.toml` 的可选依赖组中锁定 `deepagents==0.7.53`，由 Runtime 调用 `create_deep_agent`。

## 1. 当前运行拓扑

```mermaid
flowchart LR
    UI["React UI\nBrowser or Tauri WebView"] --> API["FastAPI + SSE\n127.0.0.1:8865"]
    API --> Store["Store\nfoundation.sqlite3"]
    API --> Service["RuntimeService"]
    Service --> Adapter["DeepAgents adapter"]
    Adapter --> Graph["LangGraph / Deep Agents"]
    Graph --> Checkpoint["runtime/langgraph.sqlite3"]
    UI --> Theme["WebView localStorage\nhyperagent-theme"]
    API --> Secrets[".env\nmodel API keys"]
```

桌面开发环境的 React 界面通过本机 HTTP/SSE 访问业务数据，桌面原生能力通过 Tauri 调用。Web 客户端访问服务端的 Web API。两者均由 Runtime 管理数据库和凭据。

### 1.1 Web 与嵌入式 Agent Service

- `HYPERAGENT_MODE=web` 显式启用 Web profile；Web 数据库根和服务端项目根分别由 `HYPERAGENT_WEB_DATA_DIR`、`HYPERAGENT_WEB_PROJECT_ROOT` 指定，两者必须互不重叠。监听地址/端口由 `HYPERAGENT_WEB_HOST`、`HYPERAGENT_WEB_PORT` 指定。当前 `scripts/start-web.ps1` 固定绑定 `127.0.0.1`，供本机开发试验使用。
- Web 账号使用 `/api/web/v1/auth/*` 的 Cookie session；程序客户端使用账号统一访问 Key（`Authorization: Bearer ha.<key-id>.<secret>`）。Key 只保存摘要，按 scope、Agent、项目、到期时间和当前账号授权求交，撤销/过期立即阻止后续请求。
- `/api/web/v1/*` 提供账号 owner-scoped 的项目、会话、Run、附件、文件资源和 Agent Service 合同。外部客户端通过 `PUT /projects/{project_id}/agent-service/integration` 同步自己的 Agent Profile 与项目 MCP，再通过 Agent Service session 路由创建外部会话；旧 `/agent/v1/*` App Key 入口在 Web profile 下 fail-closed。
- Web 项目目录、会话、附件和事件均按账号 owner 校验；桌面数据根、桌面写令牌和桌面 Runtime 路由保持独立。管理员配置模型、MCP、Agent、Skill 和账号授权，普通用户只使用已发布并获准的能力。
- Web mode 仍是单进程 SQLite 部署模型，已具备数据目录进程锁、账号清理/撤销恢复保护和管理员 MFA；公开部署仍需 Linux/HTTPS 演练与独立安全复核。

开发时后端监听 `127.0.0.1:8865`，前端/Tauri 开发服务使用 `127.0.0.1:7273`。发行版 Tauri 已包含 Python sidecar、Tauri updater 签名的更新包和自动升级链路；开发壳仍复用同一 HTTP/SSE API。

## 2. 本机持久化

桌面安装版默认使用 `%USERPROFILE%\.hyperagent`，源码开发版使用 `%USERPROFILE%\.hyperagent-dev`。通过 `HYPERAGENT_DATA_DIR` 可指定独立目录。开发版禁止使用安装版的默认数据目录。

| 位置 | 所有者与内容 | 当前结论 |
|---|---|---|
| `foundation.sqlite3` | 业务记录及当前运行/模型配置 | 当前唯一的业务 SQLite；Foundation 与 HyperDesktop 仍是逻辑分层，尚未物理拆库。 |
| `runtime/langgraph.sqlite3` | LangGraph 的 `checkpoints`、`writes` 等运行时状态 | LangGraph 管理的内部文件，不作为 App 查询合同。 |
| `.env` | Model Profile 引用的 API key | 只由本机 Runtime 读写；SQLite 不保存明文 key。 |
| WebView `localStorage` | `hyperagent-theme` | `dark`、`light`、`system` 三种外观偏好；默认 `dark`。 |

### 2.1 `foundation.sqlite3` 表与逻辑边界

| 逻辑责任 | 表 | 说明 |
|---|---|---|
| 项目与会话领域 | `projects`、`conversations`、`messages`、`runs`、`events`、`approvals`、`artifacts` | 运行、事件、审批和可见产物的业务记录。 |
| 运行时内部绑定 | `runtime_bindings` | 将 `conversation_id` 映射到内部 LangGraph `thread_id`；该值不会返回 UI API。 |
| 当前运行/模型配置 | `model_profiles`、`model_catalog`、`context_settings` | Profile、每个 Profile 下的模型能力、全局自动压缩阈值。它们由 `Store` 持久化并参与 Runtime，但尚未被验证为独立 App 或第二个 SDK 消费者可复用的稳定 schema。 |
| IM 投递 outbox | `im_delivery_receipts` | 保存 endpoint/payload 快照、generation、投递状态、尝试次数和退避时间；用于跨重启恢复投递，不等同于长期 IM 绑定。 |

因此，当前不是“只有一个数据库”：业务侧有 `foundation.sqlite3`，LangGraph 另有运行时 SQLite。也不是“Foundation 和 App 已物理分库”：当前仅有逻辑责任边界。

## 3. 已冻结的对外行为

### 项目、会话与删除

- Project 仍包含 `canonical_path`，用于本机目录打开、目录树和运行时工作目录。这是 v0 HyperDesktop 的本机语义，已冻结到 S6 迁移，不应扩展为新的通用 Foundation 合同。
- Archive 仅改变归档状态；Remove 仅从默认列表隐藏，数据可通过“恢复到列表”返回；Delete 会删除项目、会话及其关联业务记录，并清理对应 LangGraph checkpoint。
- Delete 不会删除用户的原始项目目录或目录内文件。
- Conversation 的 `thread_id` 仅留在 `runtime_bindings` 与 Runtime Adapter 内部，`GET /conversations/{id}` 不返回该字段。

### 内置 Agent 与公共能力

发行目录 `backend/app/agents/` 提供 `capability-builder`、`industry-intelligence`、`image-creator`、`video-creator` 和 `podcast-creator`。其中 [`video-creator`](视频生成使用指南.md) 使用已配置的视频模型。代码动画通过外部 Agent 扩展，发行包不提供专属渲染组件、项目管理页或配音配乐接口。既有用户项目目录不作清理。

| 公共能力 | 当前行为 |
| --- | --- |
| 项目文件工具 | `write_file` 可新建或替换整个文件，`edit_file` 用于局部修改。两者按 Run 的有效写权限执行，见[文件写入规则](HyperAgent-能力扩展研发指南.md#文件写入)。 |
| 工作区导入 | 上传、粘贴和保存会话附件遇到同名文件时保留原文件。删除已发送的附件会清理附件及其提取缓存，工作区副本独立保留。 |
| 预览与运行组件 | 桌面原生音视频播放、FFmpeg 媒体检测、Windows 子 WebView 全屏隔离、浏览器组件下载和安装重试均由宿主提供。 |
| 会话历史 | 新分页与全量摘要按消息时间和同时间内的写入顺序读取。续读检查点保留稳定消息 ID，旧游标仍按原排序规则续读。 |

### 模型与上下文

- API key 存在 `.env`，Profile 只保存名称、URL、默认模型、协议、路由方式和 key 的环境变量名等元数据。
- `model_catalog` 的主键是 `(profile_id, model_id)`。同一 API URL 下的不同 Profile 不共享手工填写的 `context_window`。
- `context_window` 是模型能力元数据，可未知。未知时 UI 只显示估算 token，不给出伪精确的剩余容量或百分比。
- `context_settings.auto_compact_threshold` 是全局设置，默认 `0.85`。它不是每个模型的参数；一个 Run 入队时会把当时的阈值快照写入 `model_snapshot_json`，使排队 Run 不会被稍后设置修改。
- Composer 的上下文统计是本地保守估算，包含 BaseChat 系统提示、历史消息和当前草稿。它不是 Provider 返回的精确 token 账单。
- 桌面版用户和 Web 管理员可在“编辑连接 → 模型能力”按连接和模型设置单次最大输出。该值保存在 `model_catalog.max_output_tokens`，留空按 SDK 或供应商默认值处理。输出上限不参与上下文剩余额度计算，系统不再使用旧字段 `output_token_reserve`。
- 刷新模型列表或自动获取模型能力时，端点公布的上限保存在 `model_catalog.provider_output_limit`，界面只读。端点未公布时可填 `manual_output_limit`，留空表示未知，0 无效。端点值优先，之前保存的手动值保留作备用。
- 已知上限时，界面和保存接口都会拒绝超限设置。刷新发现更低的上限时，保留用户的单次输出设置，新请求按两者较小值发送。单次输出留空时沿用默认值。

- 数据库 schema v70 在 `model_catalog` 中补齐上述三个可空字段。它们按连接和模型独立持久化，升级不会替旧配置指定单次输出值。
- `read_conversation` 的历史摘要每次最多请求 `1024` 个输出 token。若单次最大输出或模型上限更低，则采用最低值，计费预留与实际请求一致。普通对话不受该摘要预算影响。协议字段见[模型输出参数](design/model-provider-protocols.md#output-token-limits)。

## 4. 本轮交付状态

| 范围 | 状态 | 已验证行为 |
|---|---|---|
| 桌面开发壳 | 已完成 | Tauri 开发窗口、原生目录选择、与浏览器复用同一 HTTP/SSE API。 |
| 项目与会话导航 | 已完成 | 嵌套会话、归档筛选、移除/恢复、删除、置顶与拖拽排序。 |
| 工作区布局 | 已完成 | 左侧项目与会话，中央聊天与输入区，右侧可收起资源预览。桌面端可在右侧打开终端标签页。 |
| 设置 | 已完成 | 模型配置、上下文阈值、外观设置、Skills、MCP、Web Access 和 Environment；左下角保留快速主题切换。 |
| 模型选择与上下文显示 | 已完成 | Composer 模型菜单、Profile/模型能力编辑（含手动增删模型 ID）、模型 ID 溢出 hover、上下文估算。 |
| UI 统一与本地化 | 已完成（`1ba6c0db`） | 全局字号 token、控件高度、圆角层级、开关主题状态、同类表单宽度、Lucide 图标和交互反馈已统一。 |
| 图片预览 | 已完成 | 缩放（滚轮/按钮/fit 模式）、拖拽平移、缩放徽章固定可见区右下角；无滚动条闪动。 |
| 前端应用协调层 | 已完成本轮拆分 | `App` 仅负责页面装配与跨域 wiring；纯状态、项目导航和 Run 生命周期分别位于 `app-state`、`useWorkspaceNavigation`、`useRunLifecycle`。 |
| 工具权限管理与原生工具挂载 | 已完成 | 项目有受控访问和完全访问两档。受控访问按策略审批，完全访问直接执行已获授权的工具。Web 项目禁用原生 Shell。 |
| Skill M2 扩展机制 | 已完成（`v0.1.6`） | 全局/项目目录发现、外部复制识别、本地/Git 安装、编辑、删除、Git 重新安装、目录打开、作用域选择、Run 按需加载与 `skill_sources.v1` 审计；Skill 资源使用实时安装目录，不创建每 Run 快照。 |
| Agent Profile M5a | 已完成基础闭环 | `AGENT.md` 发现/本地或 Git 安装、direct 单选、delegate 多选、显式 `@agent` 指定、Run 冻结 `profiles[]`、Timeline `agent_loaded`。委派时默认不插入 `general-purpose`，可在 Settings → Agents 打开。 |
| 终态助手正文保留 | 已完成（`v0.2.35`） | 超过保留窗口的终态 Run 将连续助手增量合并为保持原 Timeline 位置的 `assistant.segment`，不再删除助手正文。 |
| MCP M3 基础版 | 已完成（`v0.1.7`） | 全局/项目受信任 Server 管理、标准 JSON 导入、stdio/SSE/Streamable HTTP、发现目录、Composer 按需选择、Run 级 session、Approval、取消清理和 `mcp_loaded` / `source=mcp` Timeline 溯源；已完成真实 stdio 用户手测及 stdio/Streamable HTTP 自动化验证。 |
| 运行时复用/预热 | 部分完成 | 后端启动时预热 Runtime 依赖栈和 Agent 目录 catalog；Agent 目录安全检查与文件清单共用一次扫描快照，并基于快照计算内容指纹与资源数量。仍按 Run 构建 Agent、checkpointer 与 HTTP client，尚未实现 Runtime Registry 或池化。 |
| Web 多用户 profile | 已实现 P2–P6 | `HYPERAGENT_MODE=web` 使用独立数据/项目目录及启动脚本；账号登录、项目/会话/Run/附件 owner 隔离、服务授权、统一访问 Key、账号清理、撤销恢复保护和管理员 MFA 已实现。桌面启动与数据根不变；Linux/HTTPS 公开部署演练仍待完成。 |
| 统一访问 Key 与 Agent Service | 已实现 P4 | 新 Key 为 `ha.<key-id>.<secret>`，只保存摘要，支持 scope、Agent/项目收窄、到期、撤销和账号授权求交。客户端通过 `/api/web/v1/*` 的 Bearer Key 调用项目/会话/Run，并通过 Agent Service integration 路由同步项目级 Agent/MCP；旧 `/agent/v1/*` App Key 入口在 Web profile 下 fail-closed。 |
| 外接客户端数据 | 已实现 Web API 合同 | 客户端同步产生的 Agent Profile、MCP 配置、会话和 Run 归同步 Key 所属账号及目标项目；客户端凭据和 MCP Bearer 不返回到浏览器。 |
| `canonical_path` 迁移 | 暂缓至 S6 | 尚未引入 `WorkspaceRef` 或 `WorkspaceBackend`。 |
| 可分发桌面应用 | 第一阶段已完成 | 已包含 sidecar、安装包、Tauri updater 签名的更新包、发布下载页和自动升级；macOS 发行物另经 Apple Developer ID Application 签名与 notarization（含 DMG 单独公证，以及 updater 归档内 `.app` 的签名与票据校验），`release.yml` 在缺少签名凭据时直接失败而不产出未签名包。注意区分两类签名：Tauri updater 的 minisign 签名只保护更新包完整性，Apple 代码签名与公证才决定 Gatekeeper 是否放行。后续仍需继续完善跨版本迁移、失败回滚和更广泛的平台验收。已记录待评估项：将 PyInstaller Runtime Sidecar 从 `--onefile` 迁移到 `--onedir`，以实测冷启动收益决定是否承担 Tauri 资源布局、跨平台安装和整包更新验证的额外复杂度。 |
| 安全边界收拢（2026-08-07） | 已完成 | Host 白名单中间件（`HYPERAGENT_ALLOWED_HOSTS` 可配置派生，默认 `127.0.0.1:{port}`/`localhost:{port}`，非白名单 404）；写令牌对所有写方法无条件生效（不再按 hostname 放宽）；`GET /runtime/request-token` 带 Origin 校验；`GET /model-profiles/{id}/api-key` 纳入令牌保护；`store._profile_or_raise` 收敛为公共 `profile_or_raise`。 |
| API 错误语义（2026-08-07） | 已完成 | permission-policy 部分显式字段与当前/默认策略合并、空 body 422；send_message 的 KeyError→404/ValueError→400/RuntimeError→409；run_events 建流前预检 404；SavedProfileRequest 的 model 非空校验前移到 API 层。 |
| Run 状态恢复与 SSE 稳健（2026-08-07） | 已完成 | cancel 与 decide_approval 共用 lifecycle 锁；终态写入单调（旧恢复不能覆盖 CANCELLED/FAILED/SUCCEEDED）；SSE 事件带 `id:`、支持 `last-event-id` 头与 `after=` 续传；前端 onerror 不再即终态、finishRun try/finally、sequence 去重、ensureRunWatched 重订阅、JSON.parse/payload 防护。 |
| 运行时正确性（2026-08-07） | 已完成 | 移除全局 monkeypatch，改为一次安装 + ContextVar 传阈值的 wrapper（并发不互染）；`service.start` 同步段经 `asyncio.to_thread` 执行，任务派发保留在事件循环。 |
| DENY 执行期兜底（2026-08-07） | 已完成 | local_shell 后端包装为策略守卫子类：execute/filesystem read/write 的 DENY 在执行前返回拒绝结果，不触碰宿主；异步路径经协议层默认委托到 sync 覆盖同样生效。 |
| 容量与索引（2026-08-07） | 已完成 | context usage 不走完整 detail、只读估算所需消息（`conversation_user_assistant_messages`）；预计算 `system_tokens` 模块常量 + 算术求和消除重复 tokenize（`count_tokens_approximately` 可加性）；tree 同路径 mtime 短期缓存 sorted entries（256 条上限整表清空）；SQLite 补 5 个二级索引（messages/approvals/artifacts/conversations）；SSE 空轮询退避 0.05→0.5s。 |
| 质量门禁与可复现（2026-08-07） | 已完成 | 根级 `scripts/check.ps1`（backend pytest + frontend test/build）固化正确 cwd；README 验证命令改正；vitest setup 拦截未 mock fetch/EventSource；依赖固定为 lockfile 实际版本，typescript/vite 移入 devDependencies。 |
| 聊天区显示、Run 插话与消息暂存 | 已完成 | 助手正文按 GFM 渲染；每次模型调用的正文片段、推理、工具和已接收插话按 Run 事件顺序显示，Run 收起时仍保留插话及其前后正文片段，避免重复最终正文。桌面与 Web 支持按会话持久化暂存，Web 的队列模式按账号隔离，暂存消息可逐条编辑、删除和显式发布，也可切换为回车后直接发送；移动端不展示暂存管理，发送即通过已授权的消息入口尝试加入当前 Run。模型步骤之间及等待工具审批期间保持接收窗口开放，审批恢复后由原 Run 在后续模型边界领取插话；其他窗口关闭情形沿用普通新 Run 调度。Web 插入还要求当前 Run 计费账号与登录账号一致，普通用户仍受会话归属、服务授权和用量流程保护。暂存草稿独立持久化，不作为会话 Message 或 Run 写入；发送、编辑或删除失败时客户端重新读取服务端状态。工具目录响应仅在仍属于当前项目时更新界面。 |
| 聊天区显示：推理通道（2026-09-18） | 已完成 | 推理与可见正文在后端分流（`AssistantResponseFilter`），以 `assistant_reasoning` 事件落库并在前端合并成「已思考 / 思考中」折叠行，**推理不进入助手正文**；openai 兼容两种协议由 SSE 旁路（`backend/app/reasoning_tap.py`，只读线上字节、原样透传，仅包装同步 `httpx.Client`）恢复被客户端丢弃的字段，anthropic / gemini 走内容块兜底；终态 Run 的推理按 1 天回收（`prune_terminal_reasoning`）。 |
| 聊天区显示：流式、滚动与显示偏好（2026-09-18） | 已完成 | 长回复流式渲染只重解析不稳定的尾部（冻结已完成块，围栏与容器感知），并在正文达批处理阈值前先冲刷推理以保证流序；内容高度变化由 `ResizeObserver` 驱动，读者在底部时贴底、翻上去后保持阅读位置（含小数修正余量），点开某行时以被点控件为锚；底部悬浮「回到最新」按钮可一键到底并恢复跟随；设置 → 外观新增「对话显示」（标准 / 紧凑），紧凑下运行中不自动展开过程。 |
| 预览区与工具联动、网页能力默认（2026-09-18） | 已完成 | 工具改过文件后（`write` / `edit` / `shell`，以及无法分类的工具）预览区自行重读根目录与**已展开**的目录并保留展开状态，同时刷新未编辑的文件标签内容，绝不覆盖未保存的编辑；预览区关闭时只标失效、打开时重读；网页能力默认（`webSearchEnabled` / `webResearchEnabled`）作为设备偏好保存，可在设置 → 网页访问 → 「新会话默认」开关，新会话按此预置输入区能力。 |
| Tool 事件 payload 的 detail（2026-09-18） | 已完成 | 文件类工具额外携带有界 `detail`（模型给出的写入/替换内容或工具返回的读取预览），**shell 输出永不进入任何字段**；内容文本按文件语法脱敏（敏感词必须是键结尾、认证 scheme 被消费），参数摘要仍只进脱敏的 `input.summary`；`tool.started` 与 `tool.completed` 各自自包含地携带同一份 detail。合同见 [RunEvent 当前合同](RunEvent-当前合同.md)。 |
| 图片附件与视觉输入（2026-09-20） | 已完成 | 图片是消息的一等附件（仅 PNG / JPEG / WebP，20 MiB 与 20 MP 上限，服务端重编码并去除 EXIF），二进制只存 `~/.hyperagent/runtime/message-attachments/`，Run 与 checkpoint 仅保存轻量附件标记。视觉输入按三态执行：只有 `支持` 内联发送图片，且仅当端点把问题明确指为图片时才在同一次模型调用内降级重试一次；`不支持` 与 `未知` 不发起图片请求，改为文字说明，并把本轮引用交给**所有**已加载的 MCP 工具，由工具执行时读取原图。MCP 服务器失败与无法解析的引用都转成失败的 tool result 交回模型，不终止整轮。 |
| Run 状态事件与列表推进（2026-09-20） | 已完成 | 服务层在写入 `running` 状态之后、调用 Adapter 之前持久化 `run.status`（`{"version":"run_event.v1","run_id":…,"status":"running"}`），审批恢复时再发一次；走标准 SSE sequence，支持断线回放与 event-log 查询，不进入正文、不算工具副作用。客户端据此把 `queued` / `resolving` / `resuming` 推进为 `running`，不覆盖待审批、终态或其他活动 Run；缺少该事件的服务由非空 `assistant_delta` / `assistant_reasoning` 兜底推进。 |
| 路由后 grep 解析兜底（2026-09-20） | 已完成 | 挂载目录（`/skills/` 与 `/conversation_history/`）的 `grep` / `agrep` 若发生输出解析或解码异常，返回明确的搜索失败结果并记录异常堆栈，而不是伪装成「无匹配」或直接中止 Run；审批中断与取消等控制流异常仍原样传播。 |
| 空正文轮次不占位（2026-09-22） | 已完成 | 一轮结束时若没有可见正文——持久化的工具负载、只有推理块的回复、没有 `output` 步骤的传输信封，以及后端在 `completed` 事件上落库的空正文（`service._execute` 在没有收到任何助手增量时建库并直接标 `complete`）——`MessageView` 整行不渲染，不再留下只有机器人图标与时间戳的空行。仍在流式的轮次保留说话人行与「思考中」提示，带附件的用户轮次继续渲染角色行。 |
| 定时任务（2026-09-22，能力交互更新 2026-12-22） | 已完成 | 任务表 `schedules`（schema v16）+ 会话内调度循环（`app/schedules.py`，tick 30s，随应用 lifespan 启停）。目标时间用 IANA 时区求值、UTC 存储；漏跑只补最近一次（24 小时窗口，可按任务关闭），重叠默认跳过并记录原因，触发前用一次条件更新抢占（两个 Runtime 实例共用同一库也只发起一次），连续 3 次启动失败自动停用。任务是普通 Run，权限完全跟随项目，任务能力默认空，可保存网页能力、Agent、Skill、MCP 和桌面本地工具引用。绑定聊天的人工消息可以临时覆盖能力，覆盖保存在前端会话状态，不改任务配置；自动运行仍使用任务保存的集合。每个任务有专属会话（删除任务保留会话）。接口：`GET/POST /schedules`、`GET /schedules/preview`、`PATCH/DELETE /schedules/{id}`、`POST /schedules/{id}/run`。设计见 [定时任务设计说明](HyperAgent-定时任务设计说明.md)。 |

## 5. 审查结论与后续守门

本轮基线审查没有发现 P0/P1 的数据删除、跨 Profile 配置串用或公开 `thread_id` 泄漏问题；后端和前端已有对应的持久化、迁移、运行时和 UI 回归测试。

仍应在后续功能开始前保持以下约束：

1. 不把 `canonical_path` 扩展到新的通用 SDK/API 合同；其迁移与第二消费者检查统一放在 S6。
2. 不把 LangGraph checkpoint 表当作 App 数据模型，也不向 UI 返回 `thread_id`。
3. 运行时 Registry/池化必须作为独立设计项；它不改变持久化模型，且不能把被取消 Run 的资源提前归还到池中。
4. 保持页面装配与领域副作用分离：新的项目导航改动进入 `useWorkspaceNavigation`，Run/SSE 改动进入 `useRunLifecycle`，纯状态改动进入 `app-state`；不要重新把这些职责收回 `App`。
