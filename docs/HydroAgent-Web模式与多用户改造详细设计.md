# HydroAgent Web 模式与多用户改造详细设计

> 状态：历史 Web 启动与部署设计基线（2026-10-09）。账号、访问 Key、权限和交付顺序已由 [Web 服务与统一访问 Key 总体设计（2026-10-26）](HydroAgent-Web服务与统一访问Key总体设计-2026-10-26.md) 取代；本文保留为背景参考。
>
> 本文根据“通过 HTTP 复用现有 HydroAgent Python 后端、暂不拆分桌面执行主链路”的决策，取代《HydroAgent Runtime Package 与实验性 Web App 实施计划》作为 Web 交付顺序的依据。SDK/App 边界规划保留为长期架构参考；已完成的 Runtime SDK 合同、独立 Runtime 和桌面 adapter 保留为实验，不是 Web 第一版的依赖。

## 1. 目标和明确范围

交付一个独立启动、独立构建的 HydroAgent Web 模式：浏览器 React 客户端通过 HTTP/HTTPS 访问 Python 服务端；服务端运行现有 Agent、模型 Provider、Run/Event/Approval、附件和项目资源能力。桌面模式继续由 Tauri 启动，现有桌面 API、数据、配置、安装包和本地项目体验保持原行为。

本次按**单个服务实例、多个用户**设计，不设计多个组织/客户的租户边界。用户之间的项目、对话、运行、附件、个人配置必须隔离；首版模型 Provider 配置和 API Key 是服务级配置，由服务管理员维护，所有获准用户共享，不允许普通用户读取或修改 Key。专有 Agent 由服务提供方部署和管理。

Web 模式允许用户创建服务端项目，但客户端永远不能提交任意服务器路径。项目只能位于管理员配置的 Web 项目根目录之下。

首版不要求：

- 用户自带模型 Key 或每用户独立模型 Profile；
- 多租户/组织/团队管理；
- 将 HydroAgent 后端抽成可独立发行 SDK；
- 把桌面 RuntimeService 的主执行路径切换到新 Runtime SDK；
- 多实例、分布式任务队列或远程 Worker；
- 开放 Shell、任意 MCP Server 或主机目录访问。

## 2. 复用判断

可复用的主体是现有 Python 业务后端及 React 功能，而不是桌面启动器和全部桌面产品功能。

| 能力 | Web 复用方式 | 必要调整 |
|---|---|---|
| Provider 调用、RuntimeService、Run 状态、Event/SSE、Approval、取消 | 复用同一 Python 进程和实现 | Web 模式使用服务级模型配置；限制工具能力 |
| Agent、Skill、MCP、附件和项目资源 | 复用现有服务 | 项目 root 改为服务端受限目录；默认禁用用户自装 MCP/危险能力 |
| React 聊天、运行状态、设置组件 | 复用组件与 API client | 构建独立 Web 入口；按运行模式隐藏 Tauri 专属入口 |
| Tauri sidecar、原生文件夹选择、打开本地目录、原生预览窗口、桌面更新 | Web 不启动、不调用 | 提供 Web 替代交互或隐藏 |
| Store、Store 单例、LocalEnvStore、进程环境变量 | 单服务进程内可继续运行 | 关键读写加用户授权/归属检查；服务级配置保持管理员专用 |
| SDK Runtime 包与 DesktopRuntimeAdapter | 暂不用于 Web 请求链路 | 保留源码和独立测试；不因此改动桌面运行路径 |

整体复用评估：单实例多用户 Web 的执行内核和大量功能可复用；真正新增的重点是 Web 安全边界和用户数据归属，不是重新实现 Agent 框架。不能把当前桌面 HTTP API 原样对公网开放，因为当前 Store 是进程级共享，Runtime 写令牌也不是用户身份系统。

## 3. 目标运行结构

```text
Browser
  └── React Web build
       └── HTTPS / same-origin HTTP API + SSE
            └── HydroAgent Python Web Server
                 ├── Authentication / current-user dependency
                 ├── Web API routes (allow-listed)
                 ├── Existing RuntimeService + Provider execution
                 ├── Existing Store with user ownership checks
                 ├── Service-level LocalEnvStore (.env; admin only)
                 └── Configured Web project root

Desktop Tauri ── existing local sidecar/API path (unchanged)
```

Web UI 与 API 建议同源部署，避免首版引入复杂 CORS。开发时 Vite proxy 到 Python API；生产可由 Python 托管 Web build 或由反向代理统一提供 UI/API。Web 模式启动脚本只启动 Web 配置下的 Python 服务和 Web 前端/静态资源，不启动 Tauri。

Web/桌面使用显式运行模式（例如 `HYDROAGENT_MODE=web`）选择配置。不要根据 Host、Origin 或 User-Agent 推断模式。桌面默认仍按既有配置启动；如果 Web Server 和桌面在同机并行运行，必须使用不同 `DATA_DIR`、监听端口和 `WEB_PROJECT_ROOT`，不可共用同一个 SQLite 数据库进程或运行目录。

## 4. Web 用户与数据归属

### 4.1 用户模型

用户是本服务内的登录主体，首版可以由管理员预先创建/邀请，不做公开自助注册。每个请求从已验证的会话中取得不可由客户端覆盖的 `user_id`。API body、query、header 中即使带有 `user_id`，也不能用于授权决策。

认证方案建议首版使用服务端会话 Cookie：密码使用成熟的抗暴力哈希（Argon2id 或 bcrypt）保存；Cookie 设置 `HttpOnly`、`Secure`（HTTPS 部署）、`SameSite=Lax/Strict`；修改状态的请求校验 CSRF token 或严格同源 Origin。登录、注销、改密、会话过期和失败限速必须有测试。若实验只在可信内网，可由反向代理认证，但后端仍须验证可信身份头仅来自受信任代理；不能把当前 Runtime 写令牌当成登录凭据。

### 4.2 用户私有数据

以下数据必须按所有权隔离：

- Project 及其服务端目录；
- Conversation、Message、Run、Approval、Run event；
- 附件、上传临时文件、生成资源和预览内容；
- 用户偏好、个人默认项，以及未来产生的个人状态。

首版共享服务级数据：

- Model Profile 与 Provider Key；
- 服务级 Agent 定义、受信任 Skill 和 Web 工具配置；
- 全局运行参数和管理员设置。

共享模型配置仅向普通用户返回安全视图（名称、Provider、可用状态），绝不返回 Key、环境变量名、Key 长度、内部路径或可用于取回 Key 的接口。用户只可从允许列表选择模型。

### 4.3 数据库隔离实施方式

推荐第一版继续使用一个 Web 专属 SQLite Store，在用户相关根表增加 `owner_user_id`，并在访问层统一执行 owner 校验。不要沿用桌面 Store 的“全局可见项目列表”语义，也不要把 `user_id` 只放在前端状态。

迁移前盘点每个 API 的数据入口，特别是以 `conversation_id`、`run_id`、`approval_id`、`attachment_id`、`project_id` 直接查询的路由。统一的 Web access service 应先查询资源并验证所有权，再允许调用原有 Service。所有 SSE 订阅、取消和 Approval 决策同样需要验证资源归属。

实验性早期替代方案可以“一用户一个 Store/RuntimeService”，物理隔离简单但要维护多个连接和 Service 生命周期，并且当前模块级全局 `store`/`service`/`local_env` 不支持这种模式。除非单一 SQLite 增加 owner 字段会造成无法接受的桌面兼容风险，否则不推荐首版采用每用户独立 Store；桌面和 Web 本来就应使用独立数据根。

### 4.4 服务端项目目录

新增 Web 专用创建接口，语义为 `create project` 而不是 `open path`：

```http
POST /web/projects
{ "name": "研究项目" }
```

服务端从登录会话取 owner，生成不可猜测 project ID 和安全目录名，在 `WEB_PROJECT_ROOT` 下创建目录并登记项目。路径必须 resolve 后仍位于配置根目录内；拒绝绝对路径、分隔符、`.`/`..`、设备名、符号链接逃逸和重名竞态。删除项目时只允许删除该用户拥有且位于 root 内的目录。

Web `/projects/open`、`/projects/choose-folder`、`open-directory`、`reveal` 等桌面路径/原生操作路由不暴露在 Web API。其他资源 API 只接受相对项目路径，并在 resolve 后检查仍然位于该项目 root 内。

## 5. `.env` 与模型 Key 设计

现有 `LocalEnvStore` 位于服务状态根下的 `.env`，启动时将值加载进 Python `os.environ`，Model Profile 保存 `api_key_env` 名称，Provider 执行时再按变量名读取。这是**进程级服务凭据**，不是用户凭据。

### Web 首版策略

- Web `.env` 放在 `WEB_DATA_DIR`/状态根，必须在 `WEB_PROJECT_ROOT` 之外；文件权限按部署 OS 限制，仅服务账号可读写，并由部署备份策略保护；
- 生产环境可由进程环境变量或 Secret Manager 注入；`.env` 作为本地/实验部署后端，不作为 Web 上传文件或项目配置文件；
- 只有管理员可通过独立管理 API/部署流程配置 Key。首版更推荐部署时注入，不提供普通 Web 用户可以调用的 Key 读回接口；
- 普通用户 API 不返回 `api_key_env`、密钥长度、密钥值、运行写令牌或环境变量枚举；
- 所有用户共用服务级 Key，因此要有管理员限额/Provider 预算控制，但不承诺用户间账单或 Key 隔离；
- Web 项目内 `.env`、`.env.*`、凭据文件和服务状态目录默认从资源树、预览、下载、附件索引及 Agent 文件能力中排除；项目文件工具必须拒绝读取这些敏感文件。

### 不支持用户自带 Key 的原因与未来条件

不能把每个用户 Key 写入同一 `os.environ`：并发 Run 会共享名字并产生错误凭据选择，用户间无法隔离。若未来要支持个人 Key，应引入按 `user_id` 索引的 Credential Store/Secret Manager；运行开始时基于已验证身份解析到请求专属 credential 对象，不能修改进程环境变量。此能力明确留到后续版本。

## 6. Web 能力白名单与路径安全

Web mode 默认采用最小能力白名单：

- 允许专有 Agent 所需的内置 Web/API 能力；
- 是否允许附件由大小、类型、病毒扫描和用户所有权策略共同决定；
- 默认禁用 Shell、桌面进程执行、任意本地目录、本地应用打开、未受信任 MCP、用户自装 Agent/Skill；
- 需要文件读写时只给当前项目沙箱，并拒绝 symlink/reparse point 逃逸；
- 限制上传大小、路径深度、压缩包解包比例、媒体处理时长和并发 Run 数；
- Provider `base_url` 等可造成 SSRF 的配置只允许管理员配置，并对私网/metadata endpoint 访问设置策略。

Web API 使用 allow-list router。不能只在前端隐藏按钮：任何桌面专属或高权限路由都应在 Web mode 服务端拒绝或根本不注册。写令牌机制在桌面开发/本地 Runtime 路径继续保留；Web 身份认证不能靠把同一 Runtime token 下发浏览器来完成。

## 7. 桌面功能保持策略

1. 保持当前 Tauri 启动、Sidecar 生命周期、端口选择、健康检查和 Runtime 写令牌实现。
2. 不替换桌面 `RuntimeService` 主执行路径，不改变已安装用户的数据根、`.env` 加载和 SQLite migration。
3. Web 数据库使用独立 `WEB_DATA_DIR`，Web 项目使用独立 `WEB_PROJECT_ROOT`，避免测试和生产 Web 读写桌面用户目录。
4. 路由差异通过 Web router/profile 明确处理，避免桌面现有端点默认改变。若抽出共享逻辑，桌面端先维持相同输入输出和测试。
5. React 组件可共享，但 Tauri plugin 调用必须受 `isTauri()` 或构建入口隔离；Web bundle 不应在启动时执行 Tauri invoke。
6. 桌面回归必须证明原有打开本机目录、Tauri 原生功能、模型设置、聊天、审批、取消、SSE、升级数据兼容均不回归。

## 8. 分阶段实施

### Phase 0：只读盘点与威胁边界

- 列出全部路由及其读写资源和所需 Web 能力；
- 标出模块级 singleton、全局配置、`.env` 和目录访问；
- 将资源归类为服务级共享或用户私有；
- 固定 Web mode 的能力 allow-list 与首版部署假设。

退出条件：没有未归属的数据类别；所有资源 ID 路由均有明确 owner-check 方案。

### Phase 1：Web 启动 profile 与独立运行目录

- 增加独立 `start-web`/Web serve 命令及配置检查；
- 配置 `WEB_DATA_DIR`、`WEB_PROJECT_ROOT`、监听地址、allowed hosts、trusted proxy、cookie/TLS 环境；
- Web mode 启动时拒绝与 Desktop 数据根相同的路径；
- 为 Web 注册 allow-list API，不启动 Tauri。

退出条件：Web 启停 smoke 成功；目录和端口与 Desktop 完全独立；桌面启动和测试无变化。

### Phase 2：服务端项目与资源沙箱

- 实现登录用户上下文下的项目创建、列表、归档和删除；
- 新建项目路径校验和 owner binding；
- 复用现有项目资源树、读写、附件和 Agent/Skill 项目 scope 时强制 root containment；
- 禁止任意 path/open/choose-folder/OS open 接口。

退出条件：用户无法创建/读取 root 外目录；跨用户项目 ID 测试全部拒绝；symlink 和路径穿越测试通过。

### Phase 3：单服务多用户身份及数据隔离

- 创建用户表、密码哈希、服务端会话、注销/过期和管理员初始化方式；
- 给 Project 以及必要的对话/附件根对象建立 owner 关系；
- 建立统一 Web authorization service，对所有项目/对话/Run/Event/Approval/附件 API 校验归属；
- 对列表、详情、SSE、下载、取消、审批决定做同一套规则；
- 个人 API 状态独立，模型设置仍服务级只读。

退出条件：A 用户无法通过任一 REST/SSE/下载/附件路径读写 B 用户资源；未登录请求不能读取私有内容。

### Phase 4：独立 Web React 构建

- 设立 Web entry/build profile 和 API base 配置；
- 替换本机项目选择为服务端项目创建；
- 为 Tauri 预览、系统目录打开、桌面升级和原生通知提供 Web 替代或隐藏；
- Web UI 只显示用户有权访问的项目和共享模型安全视图；
- 确认浏览器不拿到 Runtime 写令牌或模型 Key。

退出条件：干净浏览器可登录、建项目、完成专有 Agent Run、刷新续看事件、取消/审批并登出。

### Phase 5：桌面与 Web 双模式回归、部署验收

- 完成现有桌面测试与启动 smoke；
- 完成 Web 安全/隔离集成测试；
- 生产构建、反向代理/HTTPS、cookie、安全头、备份恢复和日志脱敏验证；
- 确认 Web 发布无需 Tauri 构建，桌面发布不因 Web 新依赖而增加非必要内容。

## 9. 测试矩阵

| 类别 | 核心验证 |
|---|---|
| Authentication | 登录/注销、过期、伪造 user id、CSRF、Cookie 属性、暴力尝试限制 |
| Ownership | A/B 用户对 Project/Conversation/Run/Approval/Attachment 的 GET/POST/DELETE/SSE 均隔离 |
| Path safety | 任意绝对路径拒绝、`..` 拒绝、symlink/reparse point 拒绝、规范化后仍在 root 内 |
| Secret safety | API 不返回 Key/api_key_env/环境变量列表；项目 `.env` 不可树览/下载/Agent 读取；日志无 secret |
| Web capability | Shell/MCP/桌面打开目录等接口不可用；只允许 agent capability 白名单 |
| Runtime behavior | Run/Event 序号续传、Approval、取消、刷新恢复和失败处理沿用现有行为 |
| Desktop regression | 桌面启动、现有 API 契约、设置、项目、SSE、Tauri 功能、安装升级数据路径不变 |
| Build/deploy | Web 构建不要求 Tauri；同源反向代理、HTTPS、备份和恢复可运行 |

涉及后端测试时使用仓库规定的 `backend\.venv\Scripts\python.exe -m pytest ...`。UI 改动需按仓库 UI 原则在真实浏览器核验，并通过前端构建和 `git diff --check`。

## 10. 主要风险与缓解

| 风险 | 级别 | 缓解 |
|---|---|---|
| 遗漏某个 ID 路由的 owner 校验 | 高 | 路由清单审计；统一 access service；A/B 越权矩阵覆盖所有资源入口 |
| 全局 Store/Profile API 暴露服务设置或 Key metadata | 高 | Web allow-list；普通用户安全投影；独立管理员接口；API 响应审计 |
| `.env` 进入 Web 项目或被 Agent 读取 | 高 | 状态目录与项目根分离；敏感文件规则；服务端文件工具拒绝访问 |
| 用户可控 URL/Provider 配置导致 SSRF | 高 | Provider 仅管理员配置；校验 DNS/IP/重定向和私网目标 |
| 单例全局设置被误认为用户设置 | 中高 | 明确服务级/用户级配置清单；用户偏好单独表/接口 |
| Web 功能改动影响桌面 | 中高 | Web mode/router 隔离；共享代码先保持兼容；完整桌面回归 |
| 一开始抽 Runtime/Store 过度扩大范围 | 中 | Web 第一版继续复用 Python 进程和现有 RuntimeService；SDK 不作为前置 |
| 服务级 Key 被所有用户消耗 | 中 | 登录、配额、并发/速率限制、管理员监控；首版不承诺按用户 Provider 账单 |

## 11. SDK 与 Runtime 实验的处置

- 保留 `packages/hydroagent-runtime`、`DesktopRuntimeAdapter` 及其测试，不删、不接入桌面主链路。
- 暂停 M4 package 发布和“外部 App 只能依赖 SDK”的验收目标；Web 第一版通过 HTTP 调用本仓库的 Python Web Server。
- Runtime SDK 的独立 SQLite 和合同可继续作为隔离实验，但不能与 Web 的现有 Store 混用或造成两套 Run 真相。
- 只有当第二个独立 Python Runtime 消费者出现，或现有 HTTP/进程边界无法满足部署需求时，才重新评估继续抽 SDK。

## 12. 决策记录

1. Web 是 HydroAgent 的独立启动/构建模式，不是桌面 Tauri 的远程暴露。
2. 首版考虑一个服务里的多用户，不设计多租户。
3. 用户私有数据按 user owner 隔离；模型 Provider/Key 和 Agent 首版为服务级管理员配置。
4. Web 项目只能由服务器在指定根目录下创建，浏览器不提供服务器路径。
5. Desktop 主链路和已有安装行为保持不变。
6. 先复用现有后端 HTTP 服务；SDK/Runtime 抽取暂不作为 Web 阻塞项。
