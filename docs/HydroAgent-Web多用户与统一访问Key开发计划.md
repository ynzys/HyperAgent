# HydroAgent Web 多用户与统一访问 Key 开发计划

> 基线设计：[Web 服务与统一访问 Key 总体设计（2026-10-26）](HydroAgent-Web服务与统一访问Key总体设计-2026-10-26.md)。2026-10-30 产品决策更新：客户端可以配合迁移，统一使用账号访问 Key；不再建设旧 App Key 的兼容产品。阶段可调整，但安全验收门槛不可跳过。

## 目标与开发约束

完成开放自助注册、账号私有资源、权限/资源可见、权限申请与管理员审批、用户自助 Key 管理以及用户注销/管理员删除的 Web 闭环。桌面启动、数据根、运行令牌和 API 行为保持回归兼容。

当前入口集中在 `backend/app/main.py`，模块级 `Store`、Runtime 和管理器按进程构造；`web_mode.py` 已提供 Web 独立目录和项目目录基础能力，但目前没有 Web 账号/session/安全 schema。实施时先提取可独立测试的身份、授权、数据库和路由模块，再渐进替换 Web 入口，避免一次性重构全部桌面 API。所有公开路由采用明确 allow-list；所有资源查询从第一条 Web 业务 API 起必须带账号/范围约束。

默认安全策略：邮箱验证后开放普通账号注册；注册账号获得明确配置的低额度 Web 默认能力，但不自动获得 API 资格或 Key；API/额外 Agent/额度由用户申请、管理员审批。初始 Agent、额度、并发和邮件服务配置在部署参数冻结前不得硬编码成运营承诺。

## 阶段与验收

| 阶段 | 交付内容 | 完成条件 |
|---|---|---|
| P0 基线与参数冻结 | 对齐新设计、路由 CSV、现状与兼容合同；确定 Web 默认 Agent/额度/并发、邮件验证供应方式、公开部署与管理员 MFA、删除保留期 | 所有入口、资源和旧接入有归属/授权策略；关键配置有明确来源和安全默认值 |
| P1 安全基础与账号生命周期 | Web 专属 schema migration、实例锁/启动 fail-closed、账号/邮箱验证/邀请/密码重置、session/CSRF/限速、登录登出；注册、停用、注销状态机与审计 | 验证未完成不能登录；令牌只存摘要且一次消费；session 撤销及时；桌面不运行 Web schema；认证/CSRF/限速测试通过 |
| P2 权限目录、资源归属和管理面 | account grants、资源 owner 关系、ScopedRepository/AuthorizationService、用户权限/资源只读视图、管理员账号与授权管理、权限变更申请/审批 | A/B 用户对列表/详情/搜索/计数/批量/下载/SSE 全隔离；界面显示与后端有效授权一致；变更未经批准不生效 |
| P3 Web 项目与聊天闭环 | 登录后创建/列出/归档/删除服务器项目；Web allow-list 路由、项目路径沙箱；会话、消息、Run、事件、附件、Approval、取消的账号上下文 | Web 用户可完成授权 Agent Run；路径穿越/symlink 与跨用户 ID 测试通过；无桌面高权限路由别名 |
| P4 统一服务访问 Key | `ha.` Key 签发/一次展示/哈希验证/范围限制/撤销/过期；客户端统一 Bearer 调用账号 Web API；关闭旧 App Key/API | 多 Key 同账号同额度；scope 只能收窄；无 Key 提权/管理面访问；旧入口 fail-closed |
| P5 执行准入、用量、可靠性与删除 | 统一网页/API/后台调度准入、配额预占、Idempotency、凭据解析、事件定向、审计/清理任务、注销恢复对账 | 执行旁路关闭；停用/撤销影响在规定时限传播；故障恢复不盲重放；注销清理可重试，备份恢复不复活账号/Key |
| P6 前端与发布验收 | 注册/邮箱验证/登录、我的权限与资源、申请审批、Key 管理、账户注销、管理员控制台；部署、迁移、备份恢复和桌面回归 | 浏览器端到端闭环、键盘/移动端与计算样式核验；后端测试、前端构建、git diff 检查；Linux Web 部署演练和独立安全复核通过 |

## 首个开发切片

先从 P1 开始，不接入真实公网注册或 Agent 业务路由。第一切片实现可独立测试的 Web 安全 schema/账户服务基础：单独 schema 版本表与迁移、规范化登录标识和密码摘要的账号数据结构、注册 token/session/审计表的约束；随后完成邮箱验证 token 的摘要存储与一次消费、最小 auth service 与测试。初期邮件发送采用可替换的受控接口/开发 sink，未配置生产邮件渠道时 Web 注册不得假报发送成功或允许未验证账号登录。

切片验收后再把身份中间件接入 Web app factory/lifespan；不在本切片开放既有 `main.py` 桌面路由。每个代码改动先按仓库约定运行 GitNexus impact，遇 HIGH/CRITICAL 先复核边界并向用户报告；提交前运行 detect_changes。

## 实施进度

- 文档基线已提交：`24bf700`。
- P0 现状盘点完成：Web 配置和项目目录工具已存在；Web 身份、账号所有权与安全 schema 尚不存在；`main.py` 使用模块级 Store/服务实例和现有桌面路由，因此 Web 业务 API 尚未开放。
- P1 Web auth HTTP 切片已接入 Web profile：CSRF 双提交与精确 Origin 校验、邮箱验证注册、登录/登出/me、Secure HttpOnly session cookie、限速、SMTP 投递和 fail-closed 启动配置。Web profile 仍仅放行健康、静态 UI 与 auth API；桌面 profile 不挂载 Web auth schema/路由。
- P1 密码重置切片已实现：重置请求不泄露邮箱是否存在，令牌摘要存储、24 小时过期与一次消费；成功更新密码后递增授权修订并撤销账号全部 session。
- P1 账号生命周期安全锁已实现：管理员可查看账号、停用/重新启用以及将账号转为 `deleting`；管理员操作同时要求管理员账号 session 与 Runtime 管理令牌。用户自助删除要求有效 session、当前密码和明确二次确认。停用/删除立即递增授权修订、撤销全部 session 与待处理动作 token，并写入无正文审计；最后一个有效管理员不能被停用或删除。
- `deleting` 当前表示“访问已锁定、等待清理”，不代表资源已物理删除。项目/附件/checkpoint/Key/后台委托清理、重试编排与备份恢复 tombstone 依赖后续 P2/P4/P5，完成这些工作前不可将注销闭环对外宣称为完成。
- Web 模式 legacy Agent App/管理/会话路由测试合同已调整为明确 404；旧启动测试显式提供生产 Origin/SMTP 配置。
- 管理员 SMTP 配置已接入 Web `.env` 持久化，授权码不回显；旧页面提交只读 `password_configured` 字段时保持兼容。管理员可执行 SMTP 连接/认证自检，注册发信失败会按授权、连接/TLS、服务端拒信给出安全分类提示。
- P1 已收口并提交 `fb13efc`（feat: complete web authentication lifecycle）：开放注册 → 邮箱验证 → 登录 → 退出 → Session/CSRF → 密码重置的状态机完整贯通；管理员首次初始化、用户自助删除、管理员停用/删除与最后管理员保护同时生效。
- 注册体验已按手测反馈修正：密码双行确认与前后端一致性校验、认证页长表单可滚动、初始化错误计时器竞态修复、认证请求超时放宽（普通 30s / 注册 60s）。
- 用户已完成真实 163 SMTP 发信与邮箱验证注册，P1 手测通过；管理员可直接在页面配置 SMTP 主机、端口、发件人和授权码（授权码不回显），并做连接/认证自检。
- 回归失败项已修正并提交 `30a29a0`、`5471b4d`：`test_delegate_permissions.py` 的审批轮询存在竞态，会误取上一条残留 `pending` 审批；现改为排除已处理审批 ID + 5 秒截止的条件等待，超时输出运行状态与审批快照。该用例连续 10 轮通过。
- 最近验证：全量后端回归 `1044 passed`（135s）；权限/委派定向 25 项通过；身份生命周期/auth 定向 21 项通过；Web 模式隔离 15 项通过；前端生产构建通过；`git diff --check` 通过。
- P2 首个权限目录切片已实现：Web schema v2 新增账号服务授权、项目 owner 关系和权限变更申请/审批；`/me/permissions` 与 `/me/permission-requests` 提供本人只读权限/项目目录及申请入口；管理员可查看/更新账号授权并审批申请。授权更新递增账号 `authz_revision` 并写入审计，项目 owner 查询按账号限定。
- P2 首个切片手测反馈修正：审批通过后现在会把结果真正写入账号授权（此前只改申请单状态，导致管理端仍显示未勾选）；管理员撤销授权后，历史 `approved` 申请不再阻塞再次申请——前端按钮与后端幂等判定都改为以「当前有效授权」为准，申请记录仅作审计历史；`/me/permissions` 新增 `effective` 字段；`service_grant` 审批不再隐式开启 API 资格；禁用态光标由 `wait` 改为 `not-allowed`，已获批按钮文案改为状态化。全量后端 1046 通过、前端 478 通过、构建通过。
- P2 手测第二轮修正：管理员自助申请后立即刷新审批列表（此前必须手动刷新页面）；账号授权管理改为下拉即自动载入（移除「读取授权」按钮）；Web schema v3 新增 `account_service_grants.service_enabled`，「服务权限」从隐式判定改为显式开关，管理界面提供独立勾选项并说明其含义（Agent 清单 / 月额度 / 并发上限），审批通过时按申请类型分别落库。全量后端 1046 通过、前端 478 通过、构建通过。
- P2 首个权限目录切片已提交 `eb4eca2`（feat: complete web permission catalog and admin authorization surface），9 files / +709 −14。包含 Web schema v3、服务权限显式开关、审批落地授权、有效授权优先于申请历史、`effective` 视图、管理员自助申请即时刷新、授权下拉即载入、权限开关联动与禁用态修正。
- P2 首个切片代码审查已提交 `bf2934b`（fix: close authorization dead ends and stabilize web schema migration）。审查发现并修复三项：
  1. **空范围服务权限死锁**：审批把 `service_enabled` 置真但 Agent/额度/并发全空，既无实际能力又因 `effective=true` 永久挡住重新申请。新增 `scope_is_meaningful()`，`service_enabled` 必须同时具备某一实际范围才算有效；审批与保存两条路径均拒绝空范围并返回明确错误。
  2. **申请列表顺序错误**：按时间正序返回而前端用 `.find` 取首条，重新申请后仍显示旧的「已拒绝」。改为最新在前。
  3. **迁移版本倒退**：`_migrate` 把 `version` 硬编码回 1 并提前 return，导致已有 v2/v3 库在下次加 schema v4 时会重跑 v3 的 `ALTER` 并启动失败。改为保留真实版本、逐级递进；已用「v2 降级再升级」场景验证。
- 审查遗留项（明确延期，非遗漏）：管理员接口的 Runtime 管理令牌校验在 `admin_token=None` 时整体跳过，仅依赖 session role。当前为开发期简化，与管理员 MFA 一并在 P0/P9 决策中处理，不单独修改。
- 最近验证（`bf2934b` 后）：全量后端 1047 passed（`test_publisher_process` 单次因文件锁偶发失败，复跑通过）；前端 478 passed（48 files）；生产构建通过；`git diff --check` 通过。
- P2 权限申请历史策略：数据库保留所有 `approved` / `rejected` / `cancelled` 记录作为审计历史；用户只能看到自己的申请历史，管理员当前审批队列只显示 `pending`。拒绝记录不阻止重新申请，当前有效授权优先决定是否可再申请。重复拒绝可能让用户视图出现多条相同类型的历史记录，后续前端应按权限类型收敛为最新状态，并把完整历史放入可展开的申请记录/审计视图。
- P3a 首个后端切片进行中：新增 `/api/web/v1/projects` 项目列表/创建、项目详情、改名、归档/恢复、项目会话目录/创建、会话详情，以及 Run 事件日志/SSE/取消；每个查询和副作用先经 `web_project_owners` 验证当前账号，非本人资源统一返回 404。创建仅接收项目名称，由服务端在 Web 项目根创建目录并绑定当前账号；管理员可通过 `/api/web/v1/admin/projects/{project_id}/owner` 转移归属，写入审计并立即改变双方可见范围。SSE 在等待和发送事件前重新核验 Session 与归属。项目、会话、Run、Approval、Artifact 响应使用显式字段投影，不返回 canonical path、MCP/能力快照、Approval 动作载荷或 Artifact locator。历史项目没有明确 owner 时不自动回填。
- P3a Web API 门禁回归已修复：此前 Web profile 中项目 API 即使命中路径白名单，写请求仍会被静态资源分支默认 404；管理员项目归属路径也未进入允许路径。现在白名单内的 `/projects`、`/conversations`、`/runs` 和管理员项目归属路由明确交给路由处理，其余 Web API 仍 fail-closed。定向门禁与 P3 路由测试 18 项通过。
- P3a 项目资源读写已接入：Web 工作区项目树、资源元数据、文本内容、二进制资源和 HTML 预览请求改走 Web Catalog API；文本保存、改名、删除和向指定目录上传文件也已开放，要求账号 Session 与 CSRF，并限制在本人 Web 项目根目录。会话附件管理还可将当前会话附件显式复制到所属项目的指定目录。写入使用原子替换、保留文本编码/换行、检查 2 MiB 上限和 expected revision，上传与复制拒绝同名覆盖，写操作拒绝符号链接路径；改名不允许目录穿越，删除不允许项目根。文件预览仍有 `nosniff`、私有不缓存策略和 sandbox CSP，路径/响应只返回项目内相对路径。前端复用现有编辑器并在 Web 模式走独立 Catalog API，桌面 Runtime 链路不变。新增隔离、并发冲突、越界、symlink、同名冲突和响应脱敏回归测试。
- P3a 工作区只读依赖补齐：Agent 目录在 Web 模式改走 `/api/web/v1/agents`，管理员可查看目录，普通账号必须拥有服务授权且只返回授权 Agent；项目级目录参数同时验证项目 owner。上下文用量改走 Web Catalog API 并先核对会话所属项目；Web 门禁只精确放行 Agent 目录路由，未知 `/agents/...` 路由仍拒绝。会话详情路由的 owner 检查与响应已恢复在正确的 handler 中。
- P3b Web 文本消息/Run 准入已接入：`POST /api/web/v1/conversations/{id}/messages` 单独走 RuntimeService，不复用桌面/IM ingress；创建前校验 Session、CSRF、会话 owner、服务授权及 Agent/模型 allow-list。Run ledger 以事务原子预留并发槽、当月订阅费用额度和余额；启动失败释放预留，Run 与预留绑定后按实际输入/输出 Token 用量幂等结算，启动及后台恢复流程会对账未结算终态与过期的未绑定预留。月订阅按自然月计算且不结转，超出部分扣长期余额；余额不足的实际超额记为欠费，欠费账号不能继续启动 Run。月 Token 数限额已取消，schema v18 升级会清零旧字段。完整计费行为见[Web 多用户完整手测用例集的计费用例](HydroAgent-Web多用户完整手测用例集.md#12-额度并发和异常恢复)。
- P3c Web 附件 API 已接入 Web Catalog：图片/普通文件/音视频上传、项目图片快照、草稿删除和 Blob 读取使用账号 Session；写操作校验 CSRF。上传、删除先验证 Conversation owner；项目图片快照同时验证 Project owner 与 Conversation → Project 关系；Blob 通过 Attachment → Conversation → Project 归属链校验。保留现有格式验证、病毒扫描、单文件大小/会话与全局存储上限及私有缓存/`nosniff` 响应头；桌面端继续走既有 Runtime 附件路由。新增两账号隔离、项目/会话错配、上传/快照/读取/删除回归测试。后端全量 1079 passed，前端全量 498 passed，Web 构建和 `git diff --check` 通过。
- P3 模型连接设置已接入 Web Catalog API：管理员可在复用的设置页维护 Profile、API Key、默认模型、模型发现与能力；密钥留在 Runtime `.env`，Web API 不回显密钥，普通用户只读看到授权模型，且创建/切换会话和启动 Run 都在后端再次校验模型授权。账号没有获批模型时不能启动模型会话。附件 API、额度预占/结算、项目/会话生命周期与排序、项目资源保存/改名/删除、会话压缩与审批 API 均已实现；双账号浏览器端到端验证仍待完成。
- P2 权限目录与资源隔离已经接入 `WebAuthorizationService`，并在 2026-10-30 完成 170 条路由的当前行为/身份/owner/测试证据审计、A/B 访问验证和桌面数据根回归；尚未完成（不得对外宣称整体多用户集成）：旧资源操作的 Web API、统一服务 Key、Linux 公网部署演练与独立安全复核。附件接口与 Run quota ledger 已实现，仍需包含在后续端到端验收中。

## 剩余工作重排（2026-10-30）

后续以“先证明所有 Web 入口都在正确的权限边界内，再补齐聊天能力，最后开放凭据和部署”为顺序。P2 全路由隔离是发布门槛，不能因 P3 已有项目/聊天 API 而视为自动完成。

| 顺序 | 切片 | 实施内容 | 验收门槛 |
|---|---|---|---|
| 1 | P2 路由隔离审计与收口 | 对路由清单逐条补充当前 Web 行为、权限主体、实现位置和测试引用；将路由归为 Web 用户私有、管理员服务配置或明确禁用。对未明确放行的桌面路由维持 fail-closed；修复审计发现的缺失 owner check 或响应投影。 | 170 条路由均有当前行为与证据；用户 A 对用户 B 的列表、详情、搜索/计数、批量、下载、SSE、取消和审批均拒绝；匿名/普通用户不能访问管理员配置；桌面路由行为回归通过。 |
| 2 | P3 Web 附件、生命周期与剩余资源 API | 已完成附件上传/快照/删除/Blob，项目和会话生命周期/排序，以及受限项目资源保存/改名/删除；继续逐项决定并实现会话压缩与审批操作。验证 Conversation 与 Project owner，确保 attachment ID 不能跨账号或跨会话复用；保留现有文件验证、病毒扫描、大小限制和安全响应头。 | 两账号对所有开放操作执行 A/B 矩阵；不开放的操作持续 404；无主资源返回 404；无效类型/扫描器不可用时 fail closed；桌面附件与资源接口回归通过。 |
| 3 | P3 用量与费用原子结算（已实现） | 持久化 Run 预留原子占用并发槽、订阅费用额度与余额；Run 终态按输入/输出 Token 和各自单价结算；启动失败释放预留；崩溃恢复可对账。月 Token 数不再作为限制。 | 并发竞争下不超发；订阅按月清零、余额长期保留；余额不足的超额记为欠费并阻止后续准入；不会重复扣费或永久占槽。 |
| 4 | P3 多用户端到端验收 | 用两个普通账号和管理员走完整工作流：登录、授权、建项目、选模型/Agent、附件、流式 Run、过程折叠、审批/取消、刷新恢复、归档/删除；同时检查 UI 状态与后端有效授权。 | 浏览器端 A/B 完整验证；跨账号猜测 project/conversation/run/attachment ID 均无数据泄漏；Web 与桌面使用分离数据根完成回归。 |
| 5 | P4 统一服务访问 Key | 实现用户 Key 的创建/一次展示/哈希存储/范围收窄/到期/撤销；客户端统一改用 Bearer 调用账号 Web API；旧 `ha1` App Key 与 `/agent/v1` 关闭。 | 多 Key 共享账号授权和额度；Scope 只能收窄；撤销/过期及时生效；旧入口 fail-closed。 |
| 6 | P5 生命周期与可靠性 | 完成账号删除的异步清理和 tombstone、附件/项目/Checkpoint/Key 级联策略、用量对账与审计保留；明确单进程 SQLite 的部署约束和故障恢复流程。 | 删除任务可重试且不复活账号；备份恢复后已撤销 Session/Key 不恢复；并发/用量/审计可对账；多 worker 误配置会 fail closed。 |
| 7 | P6 管理员 MFA 与发布验收 | 决策并实现管理员 MFA；完成 Linux 部署、HTTPS 同源代理、Cookie/安全头、迁移和备份恢复演练；安排独立安全复核。 | 桌面与 Web 发布互不影响；公开部署通过端到端和安全复核；P2/P3 门槛全部通过后再对外宣称多用户集成完成。 |

**当前状态：P2 路由隔离验收、P3 Web 项目/聊天闭环和 P4 统一服务访问 Key 已完成；P3/P4 的浏览器端到端验收已由 geotech 客户端实际调用验证，双普通账号完整矩阵仍保留为发布前复核项。** 路由清单 170 行均补充当前 Web 行为、身份边界、owner 边界及测试证据；新增测试逐行确认 HTTP method/path 命中清单指定的 FastAPI handler，并逐条验证管理员旧 Runtime 接口拒绝普通账号、旧项目/会话/资源/附件/审批 Runtime 路由对匿名、普通用户和管理员均 fail-closed。当前可用的 `/api/web/v1` 项目/会话/Run API 经 `WebAuthorizationService` 沿 Project → Conversation → Run 父链检查 owner；列表、详情、生命周期排序、项目资源读写/Blob/预览、Run SSE/取消及服务授权都有隔离或越界测试。桌面 Runtime 路由继续 fail-closed，不得视为已集成。

- P3 剩余操作切片已接入 Web Catalog：会话详情仅投影脱敏的审批工具摘要；`/api/web/v1/approvals/{id}/decision` 通过 Approval → Run → Conversation → Project 校验 owner、要求 CSRF，并返回安全审批/Run DTO；`/api/web/v1/conversations/{id}/compact` 要求 owner、服务授权和已授权模型，按账号串行使用原子并发/费用预留，压缩用量按可获得的 Token 用量结算，失败释放预留。旧桌面 Runtime 路由和桌面 API 调用保持原样。计费使用统一输入/输出价格，不按模型配置；管理员在独立后台页面设置价格、订阅额度和余额，普通用户在独立用量页面查看用量、欠费和账单。浏览器端到端计费验收见[完整手测用例集](HydroAgent-Web多用户完整手测用例集.md#12-额度并发和异常恢复)。

审计发现并修复两项 Web 泄露：公开 `/health` 曾回传数据库/数据根/日志路径及 IM 诊断，现 Web 仅返回 `{"ok": true}`，桌面诊断响应保留；MCP settings/config 的 `reveal_sensitive=true` 曾在 Web 管理会话回显密钥，现 Web 返回 404，桌面 Runtime-token 读取合同不变。新增真实子进程验证 Web 与桌面启动使用独立 `foundation.sqlite3` 根、Web 初始化不改写桌面数据库；新增项目创建 owner 绑定与第二账号不可见测试。完整后端回归 **1075 passed**，`git diff --check` 通过。GitNexus impact 对 Python 路由 handler 返回 UNKNOWN/partial，未发现 HIGH/CRITICAL 风险结论；因此通过 handler 路由匹配、HTTP 权限矩阵和全量测试核验。

P2 路由隔离、P3 Web Catalog 与聊天闭环、P4 统一服务访问 Key、P5 执行准入与可靠性已完成；P5 收口包含可重试的账号清理任务与 tombstone、用量预留对账、审计保留、单进程 SQLite 启动门禁，以及独立撤销日志保护备份恢复后的 Session/Key 失效。旧 Runtime 资源操作继续不可从 Web 使用，安全替代的 Web Catalog 生命周期、排序、文件操作、会话压缩与审批 API 已开放；管理员 MFA、公网部署与独立安全复核属于 P6。工作树中的 `AGENTS.md`、`CLAUDE.md` 含有本地既有改动，不属于本切片。

- P6 首个发布安全切片已实现：Web 响应统一附加 `nosniff`、严格 Referrer Policy、Permissions Policy、基础 CSP 和 `frame-ancestors`；生产 Web 额外附加 HSTS，桌面响应保持原样，项目预览响应保留独立的 sandbox/CSP 合同。Linux systemd/HTTPS 演练和独立安全复核仍是 P6 后续切片。

- P4 统一服务访问 Key 已收口：新签发格式为 `ha.<key-id>.<secret>`，仅一次展示、哈希存储、Bearer 认证、scope/项目/Agent 限制、到期与撤销均已实现；同账号多个 Key 共用账号授权和额度，单个 Key 撤销不影响其他 Key。客户端已统一改用账号 Bearer Key；Web 旧 `/agent/v1/*` 和 `/admin/agent-service-apps/*` 入口 fail-closed，账号设置不再提供独立“应用接入”Key 管理。已签发的 `ha2` 账号 Key 在撤销/过期前保持可用，旧 App 数据保留但不再认证或自动归属。P4 路由合同、Key 生命周期和客户端调用测试已通过。
- 工作区文件写入已补齐：Web 工作区文件树右键支持“上传文件到此目录”，会话附件管理支持“保存到工作区”，两者都写入当前账号所属项目并拒绝同名覆盖。macOS 和 Windows 桌面版支持在文件树目录或空白处右键选择“粘贴文件”，也可在文件树中按 `⌘V` 或 `Ctrl+V` 粘贴到选定目录或项目根目录。剪贴板没有文件时菜单项禁用。工作区写入路由使用独立 `workspace:write` Access Key scope，旧 Key 需要在设置中显式勾选该权限后才能通过 Bearer 调用，Session/CSRF 写入仍按原账号权限校验。写入成功后刷新文件树，并高亮新文件；Web/App 的会话附件复制能力复用同一 Catalog API，桌面粘贴走本地 Runtime 文件操作。
- P5 已收口：Web schema v10 新增账号清理任务、tombstone 和审计时间索引。注销立即锁定账号、撤销 Session/动作 Token，并记录待处理任务和项目 ID；单进程 Web worker 以租约方式领取任务，清理项目的 Foundation/Checkpoint/附件数据后再原子删除账号侧授权、Key、费用预留、项目归属和排序记录，保留不可复活的 login/email tombstone。任务失败会记录错误并按退避重试；已完成任务可幂等重放。worker 同时周期性扫描各账号的 Run 与用量事件，结算终态遗留费用预留、释放未绑定请求，避免进程重启后并发槽或资金预留永久占用，并按保留期批量清理普通审计事件、保留账号删除证据。Web 启动现在持有数据目录级 OS 进程锁，误配置第二个服务进程会 fail closed；Session/Key 撤销摘要写入 Web 数据目录之外的追加日志，恢复旧 SQLite 备份后仍拒绝已撤销凭据。后端全量回归 **1094 passed**。
- P6 管理员 MFA 切片已实现：Web schema v11 增加管理员 MFA 状态、加密 TOTP secret、一次性恢复码摘要和登录 challenge；TOTP 加密密钥使用 Web 数据目录之外的原子创建文件，恢复 SQLite 备份时必须保留该密钥文件。管理员账号页可用当前密码启用 MFA、确认验证器验证码、查看一次性恢复码并停用 MFA；管理员登录先返回 5 分钟一次性 challenge，再通过 TOTP 或未使用的恢复码建立 Session，普通用户登录链路不变。错误/损坏恢复码数据 fail closed，启用 MFA 会撤销该管理员现有 Session 并要求重新登录。前端 MFA 登录/管理流程、后端迁移/路由/恢复码/挑战登录测试和前端生产构建已通过；P6 剩余 Linux 部署、HTTPS 同源代理、备份恢复演练及独立安全复核待完成。

## 验证策略

- 后端一律使用 `backend\.venv\Scripts\python.exe -m pytest backend\tests ...`。
- 每阶段增加有意义的安全用例：匿名/未验证/停用、A/B 越权、无效 CSRF、token 重放、Key scope、旧入口 fail-closed、注销恢复。
- 路由合同从 `docs/design/web-multi-user-route-inventory-2026-10-25.csv` 逐项跟踪，维护状态和测试引用。
- UI 阶段按仓库 AGENTS.md 检查聊天、侧栏、设置、Skills、MCP、预览和移动端实际计算样式，并通过前端构建。
- Web 与桌面使用分离数据根进行迁移/启动测试；正式公网开放前做 Linux systemd + HTTPS 同源反向代理演练及独立安全复核。

## 主要风险和停止条件

- 账号 owner 关系若无法从历史数据确定，隔离该资源并等待明确归属，不按首个注册者或创建管理员猜测。
- `main.py` 当前模块级单例使入口拆分有较大回归面；先建立独立 ServiceContainer/allow-list，再逐步迁移路由。
- 当前共享 SQLite 与单进程状态不支持直接多 worker 横向扩容；Web 数据目录已通过 OS 进程锁拒绝误配置多个服务进程。
- 邮件验证、管理员 MFA、清理/备份保留、初始 Agent/额度属于开放运营前置参数。缺省不安全时服务启动或注册必须 fail-closed。
- 任何阶段出现未覆盖的资源 ID 入口、跨账号内容/元数据泄露、Key/模型 secret 回显或删除后可恢复访问，均阻断该阶段发布。
