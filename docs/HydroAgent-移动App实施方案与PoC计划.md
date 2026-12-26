# HydroAgent 移动 App 实施方案与 PoC 计划

> 当前基线（2026-11-08，主分支移植验收见 12.32）：App 名称为 HydroAgent，使用 H 图标，Android 包名为 `com.hydroagent.mobile`。采用 Capacitor、独立 React 手机界面和现有 Web 后端。主分支前端全量 753 项、后端 151 项测试及前端/Web/Android 构建通过，已安装小米真机完成隔离数据联调。12.1—12.31 保留来源分支历史记录，不能视为主分支验证证据。客户设备、实际输入法、系统手势及生产签名分发仍需验收。操作见[移动 App 使用手册](HydroAgent-移动App使用手册.md)。

> PoC 与 MVP 状态：移动端 MVP 已实现；Android 容器/业务能力 PoC 已有模拟器验证，但完整客户环境验收仍进行中。当前确认 Android 优先，iOS 后续再确认。客户网络、代表设备、客户身份策略和正式签名分发仍是试点前置条件。
>
> 适用范围：在 iOS/Android 设备上安装使用的 HydroAgent 内部 App；服务运行在客户局域网或专网，不通过应用商店分发。

## 1. 目标与结论

目标是交付可安装的移动 App，复用 HydroAgent 现有多用户 Web 后端和业务接口，使用针对手机重做的 React 界面，并以 Capacitor WebView 容器打包。Tauri 2 Mobile 已完成对照验证并淘汰。PWA 不属于本项目交付形态；React Native/Flutter 原生界面重写暂不作为首选。

```text
Android（iOS 后续另行确认）
  └── Capacitor 容器
       └── 随 App 分发的 React 移动界面
            └── HTTPS + 移动认证 + HTTP/SSE
                 └── HydroAgent Web 后端
                      └── Agent、模型、会话、Run、附件、权限与数据
```

移动 App 是远程服务客户端。Agent 和模型仍在 Web 后端执行；手机不能依赖桌面 Tauri sidecar、本机项目目录或桌面运行令牌。桌面、现有 Web 和移动 App 继续共享业务后端，但各自使用适合宿主的界面和认证入口。

## 2. 当前基础与复用边界

| 层次 | 现状 | 移动方案 |
|---|---|---|
| 前端 | React 19、Vite；移动构建已增加 `MobileApp` 独立入口 | 共享 API client、类型和无布局业务组件；手机 UI 独立于桌面/Web 工作区 |
| 后端 | FastAPI Web 多用户模式，包含账号授权、项目/会话、Run、附件和 SSE | 复用现有业务路由与授权；补充或验证移动客户端认证适配 |
| 流式响应 | Web API 使用 SSE，支持持久事件和断线续读合同 | 验证移动 WebView 中事件接收、后台暂停、重连及恢复 |
| 登录 | MVP 复用 Web 账号 Cookie session + CSRF；登录 Cookie 有效期与服务端 session 上限对齐 | 仅验证当前同站 WebView 配置；正式客户部署前仍需评估移动凭证隔离、设备撤销和 Web/App 会话生命周期 |
| 原生能力 | 当前 Tauri 2 桌面集成包括本机 Runtime、文件/目录操作和更新等 | 不复用桌面 sidecar；按需接入移动文件选择、系统分享、相机等插件 |
| 部署 | Web API 开发脚本默认回环监听；可显式开启 LAN 监听，Android 构建可指定 LAN API | LAN 仅用于开发/内测连通；客户部署仍需提供专网地址、HTTPS、DNS/VPN 和防火墙策略 |

复用原则是复用后端业务能力和前端业务逻辑，不复用桌面壳的本机假设，也不把桌面页面原样缩放后作为移动产品。

## 3. 客户环境前置条件

当前确认 Android 优先，iOS 后续再确认；PoC 先在 Android 模拟器验收，客户环境参数待定。Android 客户环境验收前仍需确认：

1. Android 最低 OS 版本和客户代表机型范围；若后续决定交付 iOS，再另行确定 iOS 设备范围。
2. 手机如何到达服务：同一 Wi-Fi、专网，还是 VPN；DNS、反向代理、TLS 证书由谁维护。
3. 登录用户和授权是否沿用现有 Web 账号、MFA 和 Agent/额度授权。
4. 首期是否要求推送通知、相机/录音，还是只需聊天、会话、文件和审批。

最低 Android 版本、客户代表机型、专网接入方式与 TLS 证书责任尚未确认。若后续纳入 iOS，再补充 MDM/Apple Business Manager 与内部安装条件。

内部安装仍需平台签名和版本分发：Android 可使用签名 APK 或 MDM；iOS 需在客户可用的 MDM/企业设备管理条件下选择分发方法。客户端更新流程是项目运维的一部分。

## 4. 技术选型评估

### 4.1 候选方案

| 方案 | 优点 | 代价/待验证项 | 初步判断 |
|---|---|---|---|
| Capacitor | React/Vite 构建产物可随 APK 打包；Android 登录和 API 24/35 核心链路已验证 | 客户专网和生产签名仍需验收；iOS 后续再确认 | 当前 Android MVP 选定方案 |
| Tauri 2 Mobile | 最小 Android WebView 宿主可以构建启动 | 跨站 Cookie + CSRF 登录失败；桌面 sidecar/多 WebView 不能直接复用 | 不纳入当前方案 |
| React Native / Flutter | 原生 UI 生态强、设备集成成熟 | 现有 React DOM 界面不能直接复用，移动 UI 重做量较大 | 仅在 WebView 方案无法满足质量/能力要求时再评估 |

选择标准：以目标 iOS/Android 设备上可重复构建安装为前提，比较登录、SSE、上传、键盘、切后台恢复、包体与升级维护成本。不能只依据 hello-world 构建成功选型。

### 4.2 推荐运行模式

当前将 React 移动构建产物随 APK 分发，App 启动后访问构建时配置的 Web API 服务地址。客户端 UI 版本受 APK 发布控制，服务器独立部署升级。当前没有登录前服务地址编辑或受管配置功能；开发期地址变化需重新构建安装 APK，不能依靠登录后的账号页修改。首次启动设置及受管配置属于后续设计候选。

若平台/WebView 的跨源策略导致集成成本过高，可把 UI 与 API 经同一 HTTPS 域名和反向代理提供，或评估受管理的远程 UI 加载模式。远程 UI 模式会让 App 的 UI 随服务器变化、依赖网络启动，必须单独评估安全与发布控制。

## 5. 移动端认证设计约束

当前 Web Cookie session 依赖同站策略和 CSRF；App 打包资源的来源通常与专网 API 域名不同。不能假定桌面浏览器中的 Cookie 行为在 Capacitor/Tauri WebView 中等价。

当前统一访问 Key 指南要求 Key 存在客户端服务端，不得放进浏览器前端。已签发的用户 Key 不能直接嵌入 React bundle，也不能由所有 App 共用一把 Key。移动 App 认证因此必须作为独立设计项处理。

PoC 应对照以下路径并选定正式方案：

1. 验证当前 Cookie + CSRF 登录在封装 WebView、专网 HTTPS、CORS 和 SSE 下的行为；只有在各目标平台可稳定、安全运行时才可复用。
2. 若 App 使用本地打包页面，优先设计移动客户端专用的 OAuth 2.0 Authorization Code + PKCE 或等价的短期访问凭证/可轮换刷新凭证流程；长期凭证存放于 iOS Keychain/Android Keystore，支持设备级撤销、过期、登出和 MFA。
3. 明确服务端如何把移动凭证映射到现有账号授权和 Web API access dependency，保证账号禁用、授权撤销、额度及资源 owner 校验继续生效。
4. 现有前端 Run 订阅使用浏览器 `EventSource`，该接口不能设置 Bearer `Authorization` 请求头。若移动认证采用 Bearer 凭证，必须验证 fetch 流式 SSE 客户端，或设计受限、短时、一次性的流订阅凭证；不得把长期 Key/Token 放在 SSE URL 中。

PoC 不得通过关闭 TLS 校验、把账号密码写入本地配置、把 API Key 放入 URL/日志/前端构建产物来绕过认证问题。

## 6. PoC（阶段 0）计划

### 6.1 目的

在投入移动界面和生产认证改造之前，确认 App 容器、专网网络、认证边界、SSE 和附件在目标平台上可行，并产生明确的“继续/调整/停止”决策。

### 6.2 PoC 范围

- 每个目标平台各构建一个最小 App 壳，并安装到客户代表性设备/模拟器。
- 配置专网 API 地址，使用目标 HTTPS 证书链连接 Web 后端。
- 覆盖登录、读取账号可见项目/会话、发送一条消息、显示 SSE 事件、断线后恢复最终结果、上传一个允许类型的附件、登出/撤销凭证。
- 若认证使用 Bearer，验证带认证头的 SSE 实现及 `Last-Event-ID`/after 续读，不以仅能接收匿名或 Cookie SSE 作为通过。
- 对照 Capacitor 和 Tauri 2 Mobile 至少完成构建、网络访问、认证和 SSE 的关键链路；不要求在两种方案中都实现完整附件流程。
- 记录系统版本、设备、容器/插件版本、网络拓扑、构建步骤、问题和测量数据。

不在 PoC 范围：完整移动 UI、生产密钥/证书交付、推送通知、离线 Run、应用商店提交、所有设备型号适配、Agent 能力扩展。

### 6.3 验证矩阵与通过标准

| 验证项 | 通过标准 | 证据 |
|---|---|---|
| 构建与安装 | 所有目标 OS 在记录的干净环境中可重复构建、签名并安装；无桌面 Runtime 依赖 | 构建日志、包版本、设备安装记录 |
| 专网访问 | 目标设备通过客户指定网络和 DNS 访问 API；TLS 校验开启且证书可信 | 请求记录、证书链检查结果 |
| 认证 | 登录、MFA（若客户要求）、续期/过期、登出和服务端撤销按预期工作；不把长期用户凭证放进 bundle 或日志 | 流程记录、凭证撤销测试 |
| 授权 | 无权限账号、未授权 Agent、越权项目/会话按 Web 规则拒绝；账号封禁/授权撤销生效 | API 响应与审计记录 |
| SSE 与恢复 | 正常流式响应可见；切网或切后台后客户端能恢复/查询持久 Run 结果，不重复创建 Run | 事件序列、重连记录、最终结果 |
| 附件 | 一个目标支持的附件可选择、上传、显示状态；服务端校验和权限边界不变 | 上传记录和服务端附件状态 |
| 移动交互 | 输入框不被软键盘遮挡；滚动和安全区正常；最小宽度无横向溢出 | 目标设备截图/测试记录 |
| 内部发布 | Android 和 iOS 的实际签名、安装、更新/回滚路径由客户可操作 | 签名与 MDM/安装验证记录 |

所有目标平台的构建、网络、认证、授权、SSE 和分发项必须通过。非目标平台不作为阻塞项。若某项依赖客户未提供的 MDM、证书、VPN 或设备，记录为外部前置条件，不以模拟结果宣称通过。

### 6.4 选型决策出口

PoC 结束需提交：

- 选定容器及版本，附 iOS/Android 构建与运行证据；
- 移动认证合同，说明如何复用账号、scope、MFA、撤销和现有权限检查；
- 专网访问和证书配置图；
- 已知限制、剩余风险和客户侧运维责任；
- MVP 功能清单、测试设备清单、分发/更新方式和粗略迭代拆分。

如果两种 WebView 容器都无法满足认证、SSE、文件或平台分发要求，暂停移动 UI 实现，重新比较原生跨平台框架或服务端 UI 架构，不通过弱化 TLS/授权边界让 PoC“通过”。

## 7. MVP 功能建议

### 必须支持

- 账号登录、退出、会话状态与权限错误反馈；
- 手机端项目/会话入口、会话历史和新消息；
- 流式回答、Run 状态、停止/取消、失败后读取持久结果；
- 支持范围内的附件选择、上传和会话展示；
- 服务器端现有 Agent/模型授权、项目归属和额度规则；
- 网络中断、超时、登录过期和 App 前后台切换状态。

实现状态（2026-11-08）：以上作为 Android MVP 的目标功能已落入独立移动界面和 Capacitor 构建；客户网络下完整验收仍按 PoC 矩阵跟踪，不代表生产试点通过。

### 首期暂缓

- 离线创建/运行 Agent 任务；
- 推送通知（需 APNs/FCM、用户授权及专网出站策略单独设计）；
- 复杂管理员控制台、桌面级多栏布局和本机文件系统能力；
- 把模型 Provider Key、MCP 凭据、Runtime 写令牌放到手机端。

首期功能最终以客户确认的手机工作流为准；不承诺把 Web/桌面所有功能完整搬入 App。

## 8. 后续实施阶段

| 阶段 | 主要工作 | 退出条件 |
|---|---|---|
| 0. PoC | 容器对比、模拟器/开发网连通、认证/SSE/附件验证 | 容器决策已完成；客户网络和分发验收待客户环境 |
| 1. 移动架构与认证 | 固定 Capacitor 和 API 配置；复用 Web Cookie/CSRF 与服务端授权 | 开发态认证和授权矩阵已验证；生产安全评审与会话隔离决策待完成 |
| 2. 移动 MVP | 独立手机导航、聊天、设置、会话操作与文件入口 | **已实现**；Android 手动测试包可构建并安装，客户/代表设备验收待进行 |
| 3. 内部试点 | 签名构建、MDM/APK 分发、日志与版本策略、专网部署演练 | 客户代表用户完成试点，阻断问题清零 |
| 4. 验收交付 | OS/设备矩阵、回归、权限与安全检查、运维文档 | 验收标准与回滚流程完成 |

## 9. 风险与应对

| 风险 | 影响 | 应对 |
|---|---|---|
| App 内认证直接复用 Web Cookie 失败 | 用户无法登录或续期不可靠 | PoC 验证跨源行为；需要时增加移动凭证流程，沿用同一账号授权服务 |
| 把 API Key 编进客户端 | 凭证可被提取并影响账号资源 | 禁止写入 bundle；设计设备级、可撤销的用户认证凭证 |
| TLS 私有 CA 未部署到手机 | 登录/API/SSE 全部失败 | 客户端安装受信任 CA/证书并保持校验开启；确认续期责任 |
| 局域网服务只监听回环地址 | 手机无法访问服务 | 生产部署监听受控内网接口，经 HTTPS 反向代理暴露 |
| 移动端 SSE 被系统暂停/网络切换打断 | 回复显示不完整或状态卡住 | 依赖持久事件/Run 查询恢复；不以长连接作为唯一结果来源 |
| 容器插件不等同于桌面 Tauri 插件 | 误估文件、通知、更新能力 | MVP 限定必要的系统能力，每项在目标 OS 做实机验证 |
| iOS 内部安装条件未落实 | 无法形成可交付 IPA 安装流程 | PoC 前确认 MDM/企业分发条件与证书责任人 |
| 客户专网无可靠出站网络 | 推送/在线依赖能力受限 | 首期不承诺推送；将通知列为独立后续需求 |

## 10. 质量与安全验收

- Android 当前阶段需有客户认可的代表机型和最低系统版本；若后续纳入 iOS，再验收 iOS 设备矩阵；
- 认证凭证不进入源码、构建产物明文配置、URL、崩溃报告和普通日志；
- TLS 校验开启，服务端仍执行账号状态、scope、资源 owner、Agent 授权和额度校验；
- App 重新启动、网络切换、登录过期、Run 持续执行和 Run 已完成五种状态均可恢复；
- 附件规则继续由服务端验证、扫描和配额控制；客户端 MIME/扩展名检查只用于交互提示；
- 所有构建可按文档重复执行；签名、版本、回滚及客户 MDM/APK 更新责任明确；
- 移动 UI 在目标设备实测软键盘、安全区域、横竖屏与无障碍基本操作；
- Web 和桌面既有主流程回归，避免共享代码改动破坏原客户端。

## 11. 与现有文档的关系

- Web 多用户、账号、授权和统一访问 Key 的现有合同，以[Web 服务与统一访问 Key 总体设计](HydroAgent-Web服务与统一访问Key总体设计-2026-10-26.md)为准。
- 程序客户端 Bearer Key 的使用范围，以[统一访问 Key 使用与客户端接入指南](HyperAgent-Web统一访问Key使用与客户端接入指南.md)为准；本计划不授权 App 将 Key 嵌入前端客户端。
- 桌面 Tauri 与 Web 的运行边界，以[Web 模式与多用户改造详细设计](HydroAgent-Web模式与多用户改造详细设计.md)及当前源码为准。

### 11.1 当前移动设计基线

本节描述已实现行为；第 12 节为历史记录，其中较早的限制可能已被后续实现替代。Android 当前为开发/内测 APK，iOS 尚未形成交付版本。

#### 信息架构与交互

| 区域 | 当前布局与操作 |
|---|---|
| 登录 | 账号、密码及服务端要求时的 MFA；未提供服务地址编辑 |
| 会话列表 | 顶部 H 图标与账号、项目选择和项目管理；会话刷新、新建及侧滑删除 |
| 聊天 | 顶部返回、标题、“…”菜单；中间消息及运行过程；底部附件、输入、发送/停止，无常驻模型或工具配置栏 |
| 文件 | 当前服务端项目目录与只读预览；预览返回目录，子目录返回上级 |
| 设置 | 模型、工具与能力、账号三个分区；顶部中文/English 切换，默认中文 |
| 全局导航 | 非聊天页显示“会话 / 文件 / 设置”底部导航；聊天页通过返回进入列表 |

项目与会话操作复用现有 API。会话“…”提供改名、定时任务、会话附件和删除。项目管理支持创建服务端项目、改名、归档、恢复及删除；不操作手机本地工程目录。IM 在移动模式不提供。边缘右滑、按钮及 Android 返回共享返回层级，侧滑删除仍需按钮及确认；下拉刷新仅用于会话与工程文件列表。

#### 共享能力与代码边界

| 层次 | 代码入口与责任 |
|---|---|
| 移动视图 | `frontend/src/MobileApp.tsx`、`MobileChatTranscript`、`MobileProjectManager`、`useMobileGestures`：布局与手机交互 |
| 聊天业务 | `useConversationChat`：选择会话、发送与账号/会话隔离；`useRunLifecycle`：SSE、持久结果恢复和审批；其他宿主也使用共享生命周期 |
| 消息及附件 | `ChatMarkdown`、`MessageAttachments`、`ConversationAttachments`、`AttachmentPreviewContent`：正文/公式、消息附件、汇总及预览 |
| 工程文件 | `MobileProjectFilePreview` 结合共享 `ResourceContentView`；PDF 使用本地打包、按需加载的 PDF.js |
| 多端目录 | `useWorkspaceSync` 和服务端账号范围事件：项目、会话列表与标题同步 |
| Android 壳 | `scripts/mobile-poc/`：版本化 Capacitor 配置、构建入口、网络策略、H 图标及系统返回桥接；生成工程和 APK 在 `.build/mobile-app-poc` |

手机界面独立设计，业务 hooks、API 类型和展示能力按边界共享；新增能力优先修改共享层，避免复制一套聊天协议。服务端执行模型、工具、文件访问及权限校验，手机不运行桌面 sidecar。工程文件属于服务器；消息附件独立存储，不自动成为工程文件。

#### 数据、配置和恢复

| 数据 | 保存及同步边界 |
|---|---|
| 项目/会话/消息/运行/审批/附件 | 服务端保存，登录同一后端的同一账号按权限访问；不同后端之间不自动合并 |
| 账号默认模型 | 服务端保存，新会话创建时由后端解析；有当前会话时选模型只改该会话，不覆盖账号默认模型 |
| 项目工具权限 | 服务端保存，再连接时读取真实策略，不由手机偏好覆盖 |
| Agent/技能/MCP 选择、网页搜索偏好 | 当前 WebView 本地存储，按项目保存；不保证跨设备同步，清理应用数据可能丢失 |
| 语言 | 客户端语言偏好，默认中文；不代表新增主题配置功能 |
| 服务地址 | APK 构建配置；账号页仅显示，改地址需重打包 |
| 未发送文字与待发送附件 | 当前页面状态；不承诺退出、切换项目/会话或重启后恢复 |

目录变更以应用级 SSE 通知触发合并刷新，前台恢复、网络恢复及每 60 秒兜底核对；不是跨设备输入草稿或整段消息实时镜像。当前通知总线在单后端进程内，多 worker 的即时通知需共享总线。运行使用 SSE 并以 HTTP 恢复持久消息、状态及审批；恢复不重复发送消息。旧项目、旧账号、旧会话的异步结果不能覆盖当前页面；旧 HTTP 快照不能回退较新流事件或重新打开已完成审批。恢复网络不等于重新执行任务，停止操作仍需服务器确认。

#### 预览与发布边界

消息附件支持图片缩放/拖动/双指手势、文本字号缩放、音视频及 PDF 翻页；文本附件限制 2MB，HTML 附件只显示文本。工程 HTML 可切换沙箱预览与源码，禁用脚本。Office 和未知二进制类型不提供内置转换；PDF 暂无搜索、文本选取与缩放。会话附件汇总仅包含已发送附件，支持缩略图、左右切换及定位原消息。

当前 LAN debug 使用构建指定的 `http://192.168.x.x:8768`，精确配置允许的 Host/Origin 及明文网络目标。模拟器使用 `10.0.2.2`，USB reverse 使用手机回环地址，三种配置不可混用。正式交付需补齐客户 HTTPS、签名、版本号、更新/回退与分发流程；debug 签名、用户 CA 信任及 LAN 明文配置不构成生产方案。构建和连通步骤见[Android 构建说明](../scripts/mobile-poc/README.md)。

## 12. PoC 执行记录

**记录来源说明：12.1—12.31 来自 transformer-design 分支的历史实施记录。历史测试数量、设备结果、行业功能及“本轮未修改后端”等表述仅描述来源分支当时状态；主分支的当前身份、端口与验证结论以 12.32 为准。**

### 12.1 Android Capacitor 初测（2026-11-07，初测记录）

本节记录第一次消息提交时遇到的现象；CSRF 阻断结论已由 12.2 节的修复和复测更新。

环境与产物：

- Windows 开发机；Android API 35 模拟器，设备标识 `emulator-5554`。
- Capacitor `8.6.0`，Android App ID `com.hydroagent.mobile`；调试 APK 已构建并安装。APK SHA-256：`82BDC39E5CEEBAA60B81D60912414D6F31EEF335AEADEA692D89ABD5DBDABEE4`。
- 页面从模拟器访问本机 Vite 临时服务，再连接隔离的 Web 后端；目前使用 HTTP 和 Android cleartext 配置，属于开发连通性验证，不构成专网 HTTPS/TLS 验证或可分发构建。
- 测试数据、模型配置和账号位于被 Git 忽略的 `.build/mobile-app-poc` 隔离目录。Provider 使用本机 mock，仅用于验证请求链路，不调用外部模型。

| 项目 | 结果 | 证据 / 说明 |
|---|---|---|
| 构建与安装 | 通过（Android 调试包） | APK 位于 `.build/mobile-app-poc/android/app/build/outputs/apk/debug/app-debug.apk`；仅验证当前机器，不是干净环境的可重复发布构建，也没有正式签名。 |
| App 加载 Web UI | 通过（开发模式） | 模拟器显示 HydroAgent Web 页面；使用远程 HTTP 页面，尚未验证随包分发的 React 资源。 |
| 登录与模型目录 | 通过（单次会话） | 登录、读取项目/会话，并能看到隔离 Provider 授权的 `poc-echo` 模型。App 强制停止后 `/auth/me` 返回 401，重新登录后可继续；凭证续期、服务端撤销未验证。 |
| 项目与会话创建 | 通过 | 从 App 创建隔离测试项目和会话，后端对应请求返回 200。 |
| 消息、Run 与 SSE | 初测未通过，后续已通过核心链路复测 | 初测时 `POST /api/web/v1/conversations/{id}/messages` 返回 `403 CSRF validation failed`；后续结果见 12.2 节。 |
| CSRF 调查 | 初测时根因待确认，后续已定位并修复客户端竞争条件 | 前端并发获取 CSRF 时，后端轮换 Cookie 可能使各请求头 token 与当前 Cookie 不一致；后续改为客户端缓存 token 并合并并发获取，未修改后端轮换合同。 |
| 附件 | 初测未验证，后续已验证选择、上传和受保护读取 | 图片作为未发送的会话草稿上传；随消息提交及服务端会话持久关联尚未验证，详见 12.2 节。 |
| 移动交互 | 未通过 / 待实现 | 当前页面是现有 Web 界面装入 WebView，并非移动版界面；模拟器截图显示桌面导航和内容在窄屏上纵向堆叠、占用空间较大。软键盘遮挡、安全区和横向溢出尚未系统验证。 |
| Tauri Android 对照 | 未完成 | 在隔离副本完成 Tauri Android 工程初始化；安装 NDK `27.2.12479018` 并添加 Rust Android targets 后开始 x86_64 模拟器 APK 构建。Cargo 下载依赖时无法连接本地代理 `127.0.0.1:15236`，离线缓存缺少 `android_log-sys v0.3.2`，因此未生成可安装包，也未验证运行、认证或 SSE。 |
| 专网 HTTPS、iOS、内部签名分发 | 未验证 | 当前 PoC 仅覆盖 Android 调试包和 HTTP 开发连通。iOS 构建需 macOS/Xcode，当前 Windows 环境不具备。客户目标 OS、MDM、证书和 VPN 条件也尚未确认。 |

初测阶段判断已由 12.2 节更新；PoC 整体仍未达到第 6.3 节的通过标准。

### 12.2 Android Capacitor 复测与当前结论（2026-11-07）

本次复测修复了前端 CSRF token 的并发获取问题，并在 Android API 35 模拟器 `emulator-5554` 上重新验证核心请求。后端 CSRF Cookie 轮换规则未改动。模拟器访问隔离目录中的 Vite 页面和 Web 后端，使用 HTTP/cleartext 与本机 mock Provider；这些结果仅证明开发态连通，不证明专网 TLS 或正式安装形态。

环境与产物：

- Windows 开发机、Android API 35 模拟器、Capacitor `8.6.0`，App ID `com.hydroagent.mobile`。
- 调试 APK：`.build/mobile-app-poc/android/app/build/outputs/apk/debug/app-debug.apk`；SHA-256 `82BDC39E5CEEBAA60B81D60912414D6F31EEF335AEADEA692D89ABD5DBDABEE4`。仍为未正式签名调试包，且使用远程 HTTP 开发页面，不是可交付构建。
- PoC 数据和运行日志均在 Git 忽略的 `.build/mobile-app-poc` 隔离目录；Provider 为本机 mock，不调用外部模型。
- 可复现构建及核心验证命令：`powershell -ExecutionPolicy Bypass -File .build/mobile-app-poc/build-android.ps1`、`powershell -ExecutionPolicy Bypass -File .build/mobile-app-poc/verify-run.ps1`。本地打包版的更新 APK 与配置见 12.3 节；12.1 节哈希是早期远程页面 APK。

| 验证项 | 结果 | 证据 / 限制 |
|---|---|---|
| 消息提交、Run 和 SSE | Android 模拟器端到端通过 | `POST /messages` 返回 200；Run 状态 `succeeded`；事件日志 4 项：`run.status`、`runtime`、`assistant_delta`、`completed`。用户消息和助手回复均保存在会话中。截图：`.build/mobile-app-poc/e2e-success.png`、`run-result.png`。 |
| CSRF 并发修复 | 自动化回归通过，模拟器写请求通过 | `frontend/src/api.ts` 缓存 CSRF token 并合并并发获取；登录/MFA 登录更新 token，登出清除。前后端原有 CSRF 合同未放宽。 |
| 图片选择、上传和读取 | 通过至草稿预览 | Android 文件选择器选择图片；上传接口返回 200；受保护 blob GET 返回 200；Composer 中显示附件预览。截图：`.build/mobile-app-poc/file-picker.png`、`attachment-selected.png`。本次没有发送带附件的消息，因此附件随消息持久化和会话详情关联仍未验证；验证脚本读取会话消息附件计数为 0 与此一致。 |
| 前后台恢复 | 部分通过 | 切后台再回前台后当前会话回复仍可见，截图 `.build/mobile-app-poc/background-resume.png`。没有验证运行中 Run 在进程被杀、网络切换或离线后自动续读；强制停止后需要重新登录。 |
| 自动化检查 | 通过 | 前端 66 个测试文件、703 项通过；`npm run build:web` 通过；后端既有 CSRF 轮换测试通过；`git diff --check` 通过。 |
| 移动交互 | 未通过 / 未实现 | 当前装入的是既有桌面式 Web UI，不是专门的移动版界面；窄屏导航和内容布局不适合作为交付体验。软键盘、安全区、横向溢出尚未完成系统验收。 |
| Tauri Android 对照 | 未完成，发现桌面代码移植阻断 | 初次 Cargo 下载被用户级 Git 代理 `127.0.0.1:15236` 阻断；使用仅作用于构建进程的 `CARGO_HTTP_PROXY=''` 后依赖成功下载，但编译继续失败：隔离副本缺少桌面 `product.config.json` 相对路径依赖，并调用 Android 目标不可用的桌面多 WebView API（如 `Window::add_child`、`Webview::set_bounds/close`）。未生成 APK，尚无 Tauri Android 运行、认证或 SSE 对照结论；若继续比较，需先构建独立的最小 Tauri Mobile 宿主，不应把现有桌面壳视为可直接复用。 |
| 专网 HTTPS、iOS、内部签名分发 | 未验证 | 当前仅 Android 模拟器 HTTP 开发模式。Windows 环境无 Xcode/macOS，不能构建 iOS；客户目标 OS、最低版本、VPN/DNS/TLS 证书、MDM/内部签名与更新流程尚未确认。 |

截至 12.2 节，Capacitor 在 Android 模拟器上已证明开发态登录会话、项目/会话读取、消息提交、Run/SSE 和图片上传/预览链路可工作；容器选型及 PoC 验收仍未完成。随包本地 UI、登录恢复补测及更新后的当前结论见 12.3 节。附件随消息发送/持久化仍需在端到端测试中补验。只有第 6.3 节适用的目标平台项目通过，或客户明确排除相关平台并接受记录的限制后，才能关闭 PoC。

### 12.3 本地打包 UI 与 Android 登录恢复补测（2026-11-07）

为验证正式方案建议的“React 构建产物随 App 分发”，在隔离 PoC 工程中关闭 Capacitor 远程 `server.url`，使用 Vite Web 构建产物填充 `www` 并由 Capacitor 打包进 Android APK。前端 API 指向模拟器可达的 `http://10.0.2.2:18768`；Android 本地 WebView hostname 配置为同一 `10.0.2.2`，使 Cookie 的站点与 API 主机一致。隔离后端的 CORS 允许该开发 origin。此为模拟器本地映射验证，不是客户真实设备网络拓扑或 TLS 验证。

| 验证项 | 结果 | 证据 / 限制 |
|---|---|---|
| 随包本地 UI 构建与安装 | 通过（Android 调试构建） | `www` 构建成功，`npx cap sync android` 成功，Gradle `assembleDebug` 成功，APK 安装至 API 35 模拟器。Capacitor 未配置远程 `server.url`；页面启动后不依赖 Vite `18275`。APK SHA-256：`C9B32E848539C6EC6EFF91955B28F8F5E103BBB087D5A1082FEE8C71E1A241D7`。当前仍是 debug 签名，API 通过 HTTP cleartext 访问。 |
| 本地资源页登录和 API | 通过（开发配置） | Android 模拟器从 App 内置资源加载 `http://10.0.2.2/`，登录、项目/模型列表 API 返回 200；后端记录 `GET /auth/csrf`、`POST /auth/login`、`GET /projects` 等成功。将 App 与 API 设为相同站点后，现有 Cookie + CSRF 登录合同可用；客户正式 HTTPS 域名、证书、VPN/DNS 尚未验证。截图：`.build/mobile-app-poc/local-home.png`。 |
| 强制停止后的会话恢复 | 未通过 | 登录成功后 force-stop 并重新启动 App，后端收到 `GET /auth/me` 并返回 401；需重新登录。未实现或验证 refresh、设备安全存储和服务端撤销合同。 |
| 移动交互 | 未通过 | 本地打包不改变当前 Web UI：桌面导航和内容在手机屏幕上重叠/挤压，点按项目区未能进入聊天主流程。截图 `.build/mobile-app-poc/local-home.png`、`local-project.png`。不能作为客户可用的移动界面。 |

本轮新增结论：Android Capacitor 可以将 React 静态资源随 APK 安装，并通过同站 API URL 使用现有开发态 Cookie + CSRF 登录。但强制停止后 session 不恢复，远程专网 TLS 未测，桌面 Web 界面的窄屏可用性不合格。该结果只收窄了“本地打包和 Cookie 登录是否可行”的不确定性，未改变 PoC 未通过的整体结论；后续需设计会话恢复/移动凭证方案并实现手机专用交互，再在客户网络和设备上验收。

### 12.4 手机窄屏导航修正与复验（2026-11-07）

为解决 570px 以下导航和工作区同时挤在同一屏幕的问题，手机视口改成单屏视图：未收起侧栏时显示全屏项目/会话导航，选择会话后切换到聊天工作区；聊天顶部的展开按钮可返回导航。加载会话后仅在手机宽度自动收起导航，桌面布局逻辑不变。

| 验证项 | 结果 | 证据 / 限制 |
|---|---|---|
| 手机视图状态切换 | 自动化测试通过 | `App.test.tsx` 新增 390px 视口流程，覆盖全屏导航、选择会话后进入聊天、重新打开导航。定向测试 43 项通过。 |
| Android 随包 APK | 构建、安装通过 | 重建命令 `powershell -ExecutionPolicy Bypass -File .build/mobile-app-poc/build-android.ps1`；新 APK SHA-256：`2457B9702A7AA424870CAB7A0E7404ED6AC65D006E352B8AB4850EBB00D0E554`。API 35 模拟器安装成功，Capacitor 使用随包资源。 |
| 模拟器布局、导航与键盘 | 通过（Android API 35 模拟器） | 使用新 APK 实际登录；项目列表占满手机工作区，选择会话进入聊天，聊天按钮返回导航。软键盘弹出时 Composer 保持可见；系统状态栏和导航栏安全区域正常。截图 `.build/mobile-app-poc/after-login.png`、`mobile-chat.png`、`mobile-keyboard.png`、`back-nav.png`。当前只测纵向 1080×2400 模拟器，横屏、小尺寸真机与无障碍仍待测。 |
| 消息与 Run | 通过（手机 UI 端到端） | 通过手机 Composer 提交 `Mobile screen end-to-end`；后端会话记录该消息，Run `85c4d687-0b95-4a46-a853-7d28a7b44ccf` 状态为 `succeeded`，Mock Provider 回复可见。截图 `.build/mobile-app-poc/sent.png`。 |
| 附件随消息持久化 | 通过（手机 UI 端到端） | Android 文件选择器选取一张图片，Composer 显示草稿预览；发送后后端会话详情确认该用户消息关联 1 个附件，图片受保护读取链路已在前一节验证。当前 Mock Provider 是文本模型，回复不分析图片内容。截图 `.build/mobile-app-poc/attached.png`、`attachment-sent.png`。 |
| 强制停止后的登录恢复 | 未通过 | 完成真实 UI 登录后 `am force-stop` 并重启；页面返回登录态，后端 `GET /auth/me` 返回 401。当前 Cookie + CSRF 合同在 Android WebView 中不能满足进程重启后恢复，需要正式移动凭证/续期方案。截图 `.build/mobile-app-poc/relaunch.png`。 |
| 回归检查 | 通过 | 前端 66 个测试文件、704 项通过；`npm run build:web` 和 Android `assembleDebug` 通过；`git diff --check` 通过。构建有既有约 1.32MB JS chunk 提示。 |

本轮设备实测确认手机纵向布局、会话导航、键盘、消息/Run 和附件关联流程可用；设备交互项在该模拟器和分辨率下通过。PoC 仍未通过：认证恢复、专网 HTTPS、授权安全验证和目标平台/签名分发仍有明确缺口。

### 12.5 Tauri 2 Mobile 最小宿主对照（2026-11-07）

为区分桌面代码移植问题与 Tauri Mobile 容器本身的问题，在忽略目录 `.build/mobile-app-poc/tauri-compare` 中将 Rust 入口切换为最小 Tauri Builder，加载同一 React 静态资源，不包含桌面 sidecar、多 WebView 和桌面插件初始化。Android x86_64 Rust 编译及 Gradle debug APK 均完成，APK SHA-256：`5EBF6D7423100BA57AA86E04124566A76EDA7470083DB2A85D4987593FDEB874`。APK 已安装到 API 35 模拟器并启动，随包登录页正常显示，截图 `.build/mobile-app-poc/tauri-compare/tauri.png`、`tauri-login.png`。

登录界面向隔离后端成功发出 CSRF、登录、会话详情和模型目录请求，日志中对应接口返回 HTTP 200；但页面在登录后显示 `Unexpected token '<'` JSON 解析错误，无法进入可用工作区。认证/SSE 核心链路因此不判通过。对照还发现桌面配置中的 updater/Runtime sidecar 与 Android 不兼容，Tauri Android Gradle 生成的 `node tauri ...` 入口需隔离 shim 才能继续构建。当前证据说明 Tauri 2 Mobile 最小 WebView 壳可构建启动，但本仓库现有 Tauri 桌面应用不能直接作为移动宿主；若继续评估 Tauri，需修复独立移动配置及认证/API 加载问题。

### 12.6 当前 PoC 决策

截至 12.18 节，本机容器对照已收口为 Capacitor 主路线；Tauri 的登录失败由现有跨站 Cookie/SameSite 合同导致，详见 12.18。客户环境验收仍保持暂缓。

- Android 方向继续采用 Capacitor 作为主候选：它已在模拟器完成随包 React UI、登录、项目/会话读取、手机消息、Run/SSE、图片选择/上传及附件与消息持久关联；移动导航和键盘适配也在设备上通过。当前目标优先为 Android，iOS 范围后续确认。
- 当前不能进入客户试点或宣称可交付。用户已确认先以 Android 模拟器验收，客户环境参数仍待定。Android API 35 模拟器已通过持久 Cookie 验证 force-stop 恢复和登出撤销，并通过 App UI 验证表单登录、MFA 挑战登录、账号禁用、权限撤销、跨账号会话/Run 拒绝、单一 Agent/model 正向授权及未授权模型拒绝；运行中断开模拟器网络 14 秒后恢复网络，最终消息恢复且没有重复创建 Run。HTTPS 使用本机测试 CA 通过，不代表客户专网证书链。仍需客户网络漫游与目标网络行为，并在代表设备复验。持久 cookie 目前由 Web 与 App 登录共用，正式发布前要评估桌面 Web 浏览器关闭后会话保留的影响，必要时增加移动端显式 opt-in。
- Tauri 2 Mobile 的壳可构建启动，但本次业务页未完成登录后的可用性验证，且桌面 sidecar/多 WebView 代码不适配移动目标。以当前成本和实证，Tauri 不作为首选，除非后续独立移动宿主能修复并通过同一核心矩阵。
- 客户专网 TLS、DNS/VPN、证书信任链尚无客户环境参数，本机模拟器 HTTP 结果不能代替客户 HTTPS 验收。Android 本机 debug 证书的同签名升级已验证；客户发布证书、分发责任、客户设备更新与回滚尚未验证。iOS 当前不纳入阻塞范围，后续纳入时再评估 MDM/企业分发；当前 Windows 环境无 macOS/Xcode，不能生成或签名 iOS IPA。
- PoC 总体结论为“Android 技术路线有条件可行；生产试点暂缓”。解除暂缓至少需要：客户确认 Android 最低版本和代表设备；提供测试专网地址、DNS/VPN 与 TLS 链；确认正式签名与安装责任；完成 MFA 与 Agent/model 正向授权矩阵复验、目标客户网络上的 SSE 恢复；在客户设备完成升级/回滚验证。若 iOS 后续进入范围，再追加 iOS 构建、认证、网络和分发验收。

### 12.7 登录 Cookie 重启恢复尝试（2026-11-07）

为验证 Android WebView force-stop 后是否仅因 session cookie 是浏览器会话 cookie 而丢失，后端登录和 MFA 登录签发的 session/CSRF cookie 增加 `Max-Age=28800`，与当前服务端 8 小时绝对 session TTL 对齐。服务端 30 分钟闲置超时、session 撤销、CSRF 校验与授权行为未改变；客户端 cookie 持久化不能延长服务端 session 有效期。后端登录/登出 cookie 生命周期相关测试通过（`test_web_auth.py` 与 `test_web_identity.py` 共 71 项）。

在 Android API 35 模拟器中通过 Capacitor WebView 登录表单填写账号、密码并点击登录，后端 CSRF 与密码登录请求分别返回 HTTP 200，项目和会话数据加载成功。使用该表单会话提交消息并看到 Mock Provider 的 SSE 回复后，对 App 执行 `am force-stop` 并重开；Playwright 在新 WebView 上记录到 `GET /auth/me`、项目/模型/会话及会话详情 API 均返回 HTTP 200，原会话消息和图片附件仍可见。为验证运行中恢复，临时将隔离 Mock Provider 的每个 SSE chunk 延迟 3 秒；App 页面显示 Run 状态 `Running` 且只收到部分回复时切到后台，等待 Provider 完成后回到 App，完整助手回复出现，队列为 0，用户消息未重复。证据截图 `.build/mobile-app-poc/ui-force-stop-restore.png`、`stream-background-resume.png`。随后提交带 CSRF 的登出请求，返回 HTTP 200；登出后 `GET /auth/me` 返回 HTTP 401，force-stop 并再次启动后显示登录页，截图 `.build/mobile-app-poc/after-logout-resume.png`。登录表单由 Playwright 通过 CDP 对 Android WebView 的真实 UI 控件执行输入与点击，未通过实体手指点按；目标设备上仍需复测。

本轮未复测专网 TLS、Android 真机、网络切换/断网后的 SSE 续读、MFA/账号禁用及越权拒绝。持久 cookie 目前对 Web 和 App 登录统一生效；正式发布前需明确是否接受 Web 浏览器关闭后仍保留不超过服务端 idle TTL 的 cookie，或增加移动端显式 opt-in。PoC 整体结论不变：Android 技术路线有条件可行，但客户环境和授权矩阵未完成验收，暂不进入试点。

### 12.8 Android release 变体与同签名升级安装模拟（2026-11-07）

为补充内部安装机制证据，在隔离 PoC 工程中执行 Gradle `assembleRelease`，并用当前 Windows 用户 Android SDK 自动生成的 debug keystore 对 release APK 签名。此密钥只用于本机模拟，不是客户密钥、团队发布密钥或可交付签名配置。

| 验证项 | 结果 | 证据 / 限制 |
|---|---|---|
| Release 变体构建 | 通过 | `assembleRelease` 成功，APK 包含随包 React 页面；构建结果位于 `.build/mobile-app-poc/android/app/build/outputs/apk/release/`。Gradle 默认产物为 unsigned APK，随后仅在隔离目录输出本地 debug 签名副本。 |
| 签名匹配 | 通过（本机 debug 证书） | 原有 debug APK 与签名后的 release APK 证书 SHA-256 均为 `29a6e5b785d279b86a712ae6aaeecab6eb366cf8beff688d011ea3e7050de9b0`；APK 签名验证通过。最终 `versionCode=2`、`versionName=1.0.1` 签名包 SHA-256：`89FA047886DC4D5B8C29C5EB37D398E7FD6F3AB314F385C7E0FF34DF3E91391F`。 |
| 升级覆盖安装 | 通过（API 35 模拟器） | 先安装同证书 `versionCode=1` 包，再以 `adb install -r` 安装 `versionCode=2` / `versionName=1.0.1` 包；安装成功，Package Manager 显示版本为 2，应用可启动。此证明 Android 同包名、同签名的前向升级路径可用；没有验证客户 MDM、文件分发、设备策略或正式客户密钥。 |
| 回滚 | 未验证 | 未测试版本降级、卸载重装后的数据保留或客户 MDM 回滚策略；该模拟不能证明生产回滚能力。 |

本轮仅关闭“Android release 变体可以构建，并可在 API 35 模拟器用同一签名证书做前向覆盖升级”的技术疑问。客户正式签名、APK 分发与更新责任、代表设备升级以及回滚仍属于未完成验收项，PoC 总体状态和生产试点暂缓结论不变。

### 12.9 Android 模拟器断网恢复与授权边界验证（2026-11-07）

本轮继续使用 API 35 Android 模拟器、随包 Capacitor React UI、隔离 FastAPI Web 后端和本机 Mock Provider。为覆盖断网期间的事件缺口，Mock Provider 临时设为每个 SSE chunk 延迟 6 秒；验证完成后已恢复为默认无延迟进程。飞行模式通过 Android Emulator connectivity 命令开启 14 秒并关闭，确认网络恢复。

| 验证项 | 结果 | 证据 / 限制 |
|---|---|---|
| 运行中断网与 Run 恢复 | 通过（模拟器） | 手机 UI 提交唯一消息 `Mobile PoC network outage resume 20261107-1615` 后立即开启飞行模式 14 秒，超过 Mock Provider 的完整流式生成时长；恢复网络后 App 显示完整回复。隔离服务端按该 trigger message 只记录 1 条用户消息、1 个 `succeeded` Run 和 6 个持久事件（`run.status`、`runtime`、3 个 `assistant_delta`、`completed`），未重复创建 Run 或用户消息。Run ID：`916f8e21-eab5-48a8-8aee-f022fc032074`。客户 VPN/Wi-Fi 漫游、真实设备 TCP 行为和 TLS 未覆盖。 |
| 无项目授权账号登录 | 通过（模拟器） | 在隔离数据库创建无项目归属、无 Agent/模型 scope、`service_enabled=false` 的普通账号，并通过 Android 登录表单登录。`/auth/me` 返回 200，权限摘要为 `api_access=true`、`service_grant=false`，项目列表为空。 |
| 跨账号资源访问 | 通过（模拟器） | 测试账号读取管理员拥有的会话和 Run 事件分别返回 HTTP 404（`Conversation not found` / `Run not found`），确认 Web 端 owner 检查对移动会话生效。 |
| 权限撤销 | 通过（模拟器） | 管理员把测试账号的 API 与服务授权撤销后，当前 App cookie 会话的 `/auth/me/permissions` 返回 `api_access=false`、`service_grant=false`；项目列表仍为空，管理员会话和 Run 事件仍为 404。 |
| 账号禁用与会话撤销 | 通过（模拟器） | 管理员禁用已登录测试账号后，该 App 会话的 `/auth/me` 返回 401；该账号再次登录返回 401 `Invalid login or password`，重新加载 App 显示登录界面。测试账号在隔离数据库中保留为 disabled，无项目或业务资源。 |
| 本轮未覆盖项 | 未验证 | MFA 流程、Agent/model 正向授权矩阵、账号启用恢复、专网 HTTPS/TLS、客户 DNS/VPN、Android 真机、客户签名和 MDM 分发/回滚仍未验证。测试账号通过隔离数据库服务方法预置，不替代客户正式注册/邮件验证部署流程。 |

本轮加强了 Android 客户端对断网 Run 结果恢复、跨账号 owner 隔离、权限撤销和账号禁用的模拟器证据。PoC 仍不能关闭：未验证 TLS 和客户网络，缺少代表设备与客户签名分发材料，MFA 与正向授权范围也待补测。正式试点仍暂缓。

### 12.10 本机测试 CA 下的 Android HTTPS 验证（2026-11-07）

为在客户专网参数尚未提供时验证 TLS 实现行为，本轮在隔离 PoC 目录生成短期测试 CA 和带 IP SAN `10.0.2.2` 的 API 证书；CA 指纹为 `3C:50:A3:C8:5A:5A:32:A2:AE:39:FE:0C:29:D8:4C:2F:7D:75:01:5F:09:9A:99:9E:CE:FE:D0:0B:B7:62:3F:FF`。该 CA 临时安装在 API 35 模拟器的用户证书存储中。隔离 debug APK 的 WebView scheme 和 API 均切到 HTTPS，明文流量关闭；debug-only Android `network-security-config` 使用系统 CA 与用户 CA，release/生产信任配置没有放宽。隔离 FastAPI 后端以 `web-installed` 环境在 HTTPS 下启动，Secure Cookie 生效。

| 验证项 | 结果 | 证据 / 限制 |
|---|---|---|
| 受信测试链连接 | 通过（Android API 35 模拟器） | Windows curl 使用显式测试 CA 访问 `https://10.0.2.2:18768/api/web/v1/auth/csrf` 返回 HTTP 200、TLS verify 0。Windows Schannel 的在线吊销检查无法对本地测试 CA 查询，因此本机 curl 验证使用 `--ssl-no-revoke`；证书链与 IP SAN 校验仍开启。 |
| Secure Cookie 登录与 API | 通过（Android WebView） | App 来源为 `https://10.0.2.2`，CSRF 返回 200 且 Secure CSRF Cookie 写入；通过 App 登录表单登录 admin 后，`/auth/me` 返回 200。Session Cookie 为 HttpOnly，不可从 `document.cookie` 读取；后续已认证请求成功证明 HTTPS WebView 持有并发送了 session。 |
| HTTPS APK 与消息、Run、SSE | 通过（Android API 35 模拟器） | HTTPS 测试 debug APK SHA-256：`617819FB22AD7AE722AA936E35552F238AF152C94E423727427C6F3299E07374`，安装包版本 `2` / `1.0.1`。App 发送 `Mobile PoC TLS E2E 20261107-1620`；会话仅有 1 条对应用户消息，Run `66e3255c-2c7d-4f52-addd-9b44ba7820ee` 为 `succeeded`，持久事件包含 `run.status`、`runtime`、`assistant_delta`、`completed`，回复在 App 可见。截图：`.build/mobile-app-poc/tls-test/mobile-tls-e2e.png`。 |
| 不受信证书拒绝 | 通过（Android WebView） | 另启用带相同 IP SAN、由不受信自签 CA 签发的 HTTPS 测试端点。WebView fetch 返回 `TypeError: Failed to fetch`；Android logcat 记录 `Trust anchor for certification path not found`；宿主 curl 返回证书错误 60。TLS 校验没有被关闭。 |
| 客户环境 TLS | 未验证 | 本轮使用模拟器专用测试 CA、测试 IP 和本机映射，不代表客户域名、客户根/中间证书、VPN/DNS、反向代理或真实设备策略已验收。测试证书和 debug trust 配置只在忽略的 `.build/mobile-app-poc` 中，不用于产品发布。 |

本轮关闭“Android WebView 在安全配置下能否连接 HTTPS API、持有 Secure Cookie 并拒绝不受信证书”的模拟器疑问。客户专网 HTTPS 与证书链仍需要客户提供真实参数并在目标网络复验；PoC 和生产试点状态不变。

### 12.11 Android App MFA 登录挑战验证（2026-11-07）

客户尚未确认是否要求 MFA，但 Web 后端已有管理员 MFA 合同，本轮验证该登录挑战在 Android WebView 内可完成。通过隔离后端的 admin MFA 接口临时启用测试管理员 MFA，生成的密钥和验证码只在本地验证进程内使用，未写入执行记录或测试截图。

| 验证项 | 结果 | 证据 / 限制 |
|---|---|---|
| App 登录挑战 | 通过（HTTPS 模拟器） | Android 登录表单提交正确账号密码后显示管理员 MFA 验证码输入；输入当前 TOTP 后完成登录，`/auth/me` 返回 HTTP 200 且账号为 `admin`。验证码字段使用 WebView 实际 UI 控件。 |
| MFA 状态恢复 | 通过 | 登录成功后从 App 会话调用管理接口停用临时 MFA；停用返回 HTTP 200。测试结束后 admin MFA 恢复为未启用，后续登录不依赖临时测试密钥。 |
| 客户 MFA 政策 | 待确认 | 客户尚未确认是否启用 MFA、是否覆盖全部账号或管理员账号，也未在客户设备/身份系统上验证。模拟器只证明当前 Web MFA 挑战可在封装 App 内完成。 |

本轮关闭“Web 登录启用管理员 MFA 后，Capacitor Android UI 是否能够完成验证码挑战”的模拟器疑问。客户 MFA 规则、身份策略和实际账号仍需客户确认与验收；PoC 和生产试点结论不变。

### 12.12 Android App 单一 Agent/model 授权正向与拒绝验证（2026-11-07）

本轮在隔离 PoC 数据库中创建临时 global Agent `mobile-poc-echo`，仅配置文本回复能力；将普通测试账号临时启用，并设置 `all_agents=false`、`allowed_agents=[mobile-poc-echo]`、`allowed_models=[profile:v1:f224f2e7-ee21-419c-8737-64541a18adf4:poc-echo]`。测试期间通过 Capacitor Android App 登录普通账号，在 App 中创建会话并使用单一授权模型。

| 验证项 | 结果 | 证据 / 限制 |
|---|---|---|
| App 权限与目录投影 | 通过（Android API 35 模拟器） | `/auth/me/permissions` 返回仅一个获准 Agent 与一个模型 scope，`all_agents=false`；App 模型列表只显示 `Mobile PoC Mock`，Agent 目录只返回 `mobile-poc-echo`，状态为 ready/effective。 |
| 正向手机消息、Agent Run 与 SSE | 通过（Android App UI） | App 内选择 `mobile-poc-echo`，发送唯一标记消息；Mock Provider 回复 `Mobile PoC received: ...` 并显示在聊天中。Run `b56f22bc-6dcb-4686-8acd-6b10375e2c3d` 状态为 `succeeded`，会话 ID：`8297ab32-f7bf-4d96-acbe-1b0dfae4e508`。截图：`.build/mobile-app-poc/positive-scope-project.png`。 |
| 未授权模型拒绝 | 通过 | 同一已认证 App 会话请求该 profile 下未授权的 `unauthorized-model` 创建会话，服务端返回 HTTP 403；未产生越权会话。 |
| 测试资源清理 | 通过 | PoC 项目删除返回 HTTP 200；管理员复核测试账号状态为 disabled、API/service 授权均关闭、Agent/model scope 均为空，临时 Agent 已从 global 目录删除。临时测试凭据仍留在忽略目录供隔离环境维护，不属于产品资源。 |
| 验收边界 | 未覆盖 | 本轮只证明模拟器、隔离后端和 Mock Provider 下的授权合同；未覆盖客户 Agent 目录、模型配置、身份系统或客户网络。客户设备和专网验收仍待环境参数。 |

本轮补齐了 Android 模拟器下单一 Agent/model 授权正向执行和未授权模型拒绝证据。PoC 仍处于执行中：客户代表设备、客户专网 TLS/DNS/VPN、客户 MFA 政策、正式签名分发及客户设备升级/回滚尚未验收，不能据此进入生产试点。

### 12.13 Android HTTPS 构建脚本复现检查（2026-11-07）

检查发现隔离构建脚本此前默认注入 `http://10.0.2.2:18768`，但当前 Capacitor Android WebView 配置为 HTTPS scheme 且 `usesCleartextTraffic=false`。已将默认 API URL 改为 `https://10.0.2.2:18768`，并要求 `HYDROAGENT_POC_API_URL` 必须是绝对 HTTPS URL，避免按默认步骤生成与 HTTPS 验收配置不一致的 APK。

| 验证项 | 结果 | 证据 / 限制 |
|---|---|---|
| HTTPS 参数构建 | 通过 | 执行 `powershell -ExecutionPolicy Bypass -File .build\\mobile-app-poc\\build-android.ps1`；Vite 注入 bundle 的 API 地址为 HTTPS，Capacitor 同步与 Android `assembleDebug` 成功。产物 SHA-256：`617819FB22AD7AE722AA936E35552F238AF152C94E423727427C6F3299E07374`，与先前 HTTPS 验收 APK 一致。 |
| HTTP 参数拒绝 | 通过 | 设置 `HYDROAGENT_POC_API_URL=http://10.0.2.2:18768` 后，脚本在构建前失败并提示 API URL 必须为绝对 HTTPS URL。 |
| 干净 Gradle 输出重建 | 通过 | 在隔离 Android 工程执行 `gradlew clean` 后重新运行构建脚本；Vite 构建、Capacitor sync 和完整 Android `assembleDebug` 成功（84 项任务执行，9 项 up-to-date），APK SHA-256 仍为 `617819FB22AD7AE722AA936E35552F238AF152C94E423727427C6F3299E07374`。 |
| 覆盖安装与 HTTPS 登录/登出 | 通过（Android API 35 模拟器） | 新生成的 debug APK 执行 `adb install -r` 并启动成功；在 App 登录表单登录管理员后 `/auth/me` 与模型目录返回成功（显示 1 个测试模型），登出返回 200，随后 `/auth/me` 返回 401。安装版本 `versionCode=2`。 |
| 干净环境复现 | 未验证 | 构建使用当前机器已安装的 Node/npm、Android SDK、Android Studio JBR、依赖缓存和既有 Capacitor Android 工程；未在干净 Windows 环境重建 SDK/依赖，也未验证 CI。脚本位于 Git 忽略的 `.build/mobile-app-poc`，需后续决定是否将 PoC 构建入口和工具版本清单纳入版本控制。 |

本轮补上了默认构建配置与 HTTPS 验收之间的偏差，并在清除 Gradle 产物后重建、安装及完成 App 登录/API/登出烟测。该结果证明当前已配置机器上的开发构建可以从干净 Gradle 输出恢复，不代表干净 Windows 环境、正式 release 签名、客户网络或客户设备已验收。

### 12.14 Android PoC 构建入口版本化与空工程引导（2026-11-07）

为解决构建脚本及配置此前仅存在于 Git 忽略目录的问题，将 Android PoC 的 `package.json` / npm lockfile、Capacitor HTTPS 配置、Android Manifest / 网络安全配置模板、Vite mobile config、`prepare-android.ps1`、`build-android.ps1` 和运行说明加入 `scripts/mobile-poc/`。Capacitor Android/Core/CLI 固定为 `8.6.0`；Vite 复用仓库前端 lockfile 固定的 `8.1.5`，不复制第二份前端运行依赖。Android Manifest 禁止备份和明文流量；debug 变体额外接受模拟器用户 CA，release 只信任系统 CA。

| 验证项 | 结果 | 证据 / 限制 |
|---|---|---|
| 空 PoC 工程引导 | 通过（新隔离目录） | 使用 `powershell -ExecutionPolicy Bypass -File scripts\\mobile-poc\\build-android.ps1 -PocRoot .build\\mobile-app-poc-bootstrap-2 -Clean`，从空目录按锁文件安装 98 个 PoC npm 包，生成 Capacitor Android 工程、拷贝 HTTPS 安全模板，并构建成功。npm 安装报告 0 vulnerabilities。 |
| Android debug APK 构建与元数据 | 通过 | 新 APK SHA-256：`D04937E134509713C9AD62908C42E243EDCD17D5DC59F4AAF86CFDF4F91B5664`；`versionCode=1`、`versionName=1.0`、`minSdk=24`、`targetSdk=36`。新脚手架的首次版本号从 1 开始，与既有安装版本 2 不同。 |
| 新脚手架 APK 安装和 App 流程 | 通过（Android API 35 模拟器） | 使用本机同一 debug 密钥通过 `adb install -r -d` 覆盖模拟器中的 v2 APK；首次安装到干净模拟器不需要 downgrade 参数。App 登录表单成功登录管理员，HTTPS `/auth/me` 和模型目录读取成功，登出 200，后续 `/auth/me` 返回 401。 |
| npm/Gradle 冷缓存构建 | 通过 | 使用新的 `.build/mobile-poc-npm-cache` 和 `.build/mobile-poc-gradle-home`、新的 PoC 生成目录重建。npm 全新安装 98 个包并报告 0 vulnerabilities；Gradle 重新解析/下载依赖后完整 `assembleDebug` 成功，APK SHA-256 与空工程构建相同。Android SDK/JBR 与仓库前端 `node_modules` 仍来自当前主机。 |
| 干净机器/CI 验证 | 未验证 | 冷缓存验证仍运行在已有 Windows 主机，没有在新 Windows 主机、CI 或 Android 真机进行安装构建。Gradle 8.14.3 分发包由当前主机已有的对应版本解压目录预置进隔离 wrapper 缓存；官方分发下载在当前网络中的 GitHub release asset 仅约 200 KB/s，未等待完整约 225 MB 下载。 |
| 正式分发 | 未验证 | 该入口只构建 debug APK。客户签名密钥、release 签名、专网证书/VPN/DNS、MDM/APK 分发及客户设备升级/回滚仍未覆盖。 |

本轮使 Android PoC 的初始化和模拟器 debug 构建配置进入版本控制，并在空生成目录复现构建、安装及认证主流程。Capacitor 8.6.0 是当前 Android PoC 首选容器；该证据仍不能替代客户环境、干净 CI 和正式分发验收。

### 12.15 Android release 变体 TLS 策略核验（2026-11-07）

使用 12.14 的全新 PoC Android 工程及冷 Gradle 依赖缓存执行 `assembleRelease`。AGP 生成 unsigned release APK；为仅在模拟器中验证 release Network Security 行为，用本机 Android debug keystore 对 unsigned APK 作临时签名。该签名不代表产品 release 签名或客户分发材料。

| 验证项 | 结果 | 证据 / 限制 |
|---|---|---|
| Release 变体构建 | 通过 | `assembleRelease` 成功，生成 `app-release-unsigned.apk`（4,439,902 bytes）。Release Manifest 的 `allowBackup=false`、`usesCleartextTraffic=false`，引用 Network Security Config；未设置 `android:debuggable=true`，默认保持不可调试。 |
| Release 信任锚 | 通过（APK 编译资源检查） | APK 内编译后的 `network_security_config` 显示 base config `cleartextTrafficPermitted=false` 且仅含 `certificates src=system`。资源还保留 `<debug-overrides>` 的 system/user 条目，但该 override 仅对 debuggable app 生效；此 release Manifest 不可调试，因此用户安装 CA 不进入 release 信任集合。 |
| 模拟器用户 CA 拒绝 | 通过（本机临时 debug 签名的 release APK） | 模拟器已安装 PoC 测试用户 CA；release APK 安装成功后启动，Android logcat 出现 `Trust anchor for certification path not found` 与 Chromium `net_error -202`，说明 release 没有信任只在用户存储中的测试 CA。Release 临时签名证书 SHA-256：`29a6e5b785d279b86a712ae6aaeecab6eb366cf8beff688d011ea3e7050de9b0`；该证书是本机 debug key，不能用于发布。 |
| 客户签名和真实 CA | 未验证 | 未使用客户正式密钥或客户系统 CA；客户 CA 是否预置于设备系统信任区、证书续期和代理 TLS 终止策略仍待客户环境确认。 |

本轮补齐了新版本化脚手架生成 release 变体及其 TLS 配置在 Android 上的行为证据。Release APK 尚未使用正式发布签名，也未在客户设备或客户证书链下验证；PoC 和生产试点仍保持未完成。

### 12.16 Android API 24 最低版本启动兼容性检查（2026-11-07）

由于版本化脚手架声明 `minSdk=24`，本轮启动 API 24（Android 7.0）x86_64 Google APIs 模拟器。初始 debug APK 停留在启动占位页。后续增加 Vite legacy bundle 后，页面已通过 legacy 产物渲染登录表单；测试期间 WebView 实际 provider 为 Chrome 69，系统 WebView 包版本为 Chromium 53。API 请求仍未完成：重启后测试 CA 不在系统证书目录，提交登录返回 `Failed to fetch`，logcat 报 `Trust anchor for certification path not found`。本轮尚未把测试 CA 安装进 API 24 的用户证书存储，因此不能将该失败归因于生产 CA 或客户端 TLS 配置。

| 验证项 | 结果 | 证据 / 限制 |
|---|---|---|
| APK 安装及原生 Activity 启动 | 通过（Android API 24 模拟器） | `adb install` 成功，系统版本属性为 API 24，前台 Activity 为 `com.hydroagent.mobile/.MainActivity`。APK 来源为 `.build/mobile-app-poc-coldcache` 的 debug 构建。 |
| Web UI 启动 | 通过（Android API 24 模拟器） | 增加 `@vitejs/plugin-legacy` 8.2.4，移动 bundle 针对 Chromium 53 只输出 legacy chunks 和 polyfill。API 24 模拟器内已显示登录表单，重建后的启动 logcat 未出现 JavaScript 语法或运行时异常。最终测试 APK SHA-256：`6D988B8F4882055795BA74D332F338EA894344552A459011AE51846B411378A6`。 |
| API 35 同构建启动回归 | 通过（Android API 35 模拟器） | 安装同一 legacy-only debug APK 后 Activity 正常启动，WebView 恢复并显示已有聊天记录；未进行该构建上的新消息/Run 验收。 |
| Release 变体编译 | 通过 | 更新 legacy-only bundle 后，API 24 PoC 工程执行 `assembleRelease` 成功。产物仍为 unsigned APK；未用于 API 请求测试，也不代表客户签名。 |
| HTTPS、登录与 Run 流程 | 未验证 | 表单提交触发 API 请求，但 `X509Util` 报 `Trust anchor for certification path not found`。检查确认重启后 `/system/etc/security/cacerts/df9607a9.0` 不存在；尚未完成用户 CA 安装，因此没有有效认证结果或 Run。API 35 的 TLS 与 Run 结果不外推到 API 24。 |
| 最低 Android 版本结论 | 待确定 | `minSdk=24` 只表示 APK 的 Android 安装门槛。legacy bundle 已解决本轮首屏渲染问题，但 API 24 登录、MFA、Run/SSE 与附件仍未验收。客户最低系统版本及设备 WebView/Android System WebView 版本待客户确认。 |

本轮将 Chromium 53 的首屏兼容缺口修复为移动构建专用 legacy bundle，并确认 API 24 首屏可显示。认证与业务链路仍受 API 24 测试 CA 安装和后续端到端验证阻塞；客户代表设备、网络和正式分发条件仍未确认，PoC 与生产试点尚未完成。

### 12.17 Android API 24 登录与消息 UI 补测（2026-11-07）

> 补测更新：服务端消息唯一性、Run 状态与持久 event-log 已在后续 12.18 记录中核实；此前本节的“未取得独立记录”描述是当时的测试状态。

在 API 24 模拟器临时恢复本机测试 HTTPS CA 信任后，发现登录成功但聊天主容器高度为零：旧版 WebView 不支持 `100dvh`。移动样式已增加 `100vh` 回退，并保留 `100dvh` 优先值。重新构建并安装后，主容器尺寸为 `412×890`，登录表单可完成认证，`/api/web/v1/auth/me` 返回 200；现有会话和 composer 可见。通过 App UI 提交唯一标记 `Mobile PoC API24 message 2026-11-07T10:53:01.993Z` 后，聊天 UI 显示对应用户消息及 `poc-echo` 回复。自动化 CDP 在读取页面状态时异常退出，服务端该次 `POST /messages` 和 event-log 唯一性计数未取得独立记录，因此只记录为模拟器 UI 流程通过，不作为持久事件验收证据。

| 验证项 | 结果 | 证据 / 限制 |
|---|---|---|
| API 24 登录及会话加载 | 通过（模拟器 UI） | 临时为 API 24 AVD 安装本机测试 CA 后登录成功；认证 API 返回 HTTP 200，项目、会话和聊天输入框均正常显示。CA 安装仅用于本机测试，不属于 APK 信任策略。 |
| 消息发送与回复显示 | 通过（模拟器 UI） | 唯一标记消息及 `Mobile PoC received: ...` 回复均出现在 App 聊天界面；未取得服务端 message 数量与 Run/event-log 的独立核验。 |
| 移动容器高度兼容 | 通过（API 24 模拟器） | `.shell` 在 `100dvh` 前增加 `100vh` 回退；CDP 读取到容器尺寸 `412×890`。 |
| API 24 手动测试 APK | 可测试（debug） | `.build/mobile-app-poc-api24/android/app/build/outputs/apk/debug/app-debug.apk`；SHA-256：`D25F089D76A6FB5F11AA743969A480648D97750F1E078B64A4266B362C023C31`。Debug 包使用本机测试信任配置和本机 debug 签名，只用于模拟器/开发测试，不可客户分发。 |
| API 24 完整业务验收 | 未完成 | Run 状态及持久 event-log、MFA、附件、断网恢复、代表设备和客户专网 TLS 均未在 API 24 本轮验证。客户最低系统版本与设备 WebView 版本仍待确认。 |

本轮解决了 API 24 登录后黑屏的 CSS 高度兼容问题，并观察到一条真实 UI 消息及回复。API 24 的完整 Run/SSE、授权与附件矩阵仍待补测；PoC 整体状态和生产试点暂缓结论不变。后续服务端核验补充见 12.18 节。

### 12.18 API 24 持久 Run 核验与 Tauri 容器对照决策（2026-11-07）

API 24 模拟器通过 App UI 发送唯一标记 `Mobile PoC API24 message 2026-11-07T10:53:01.993Z` 后，使用该 WebView 会话只读查询 HTTPS API。会话详情中该标记恰好 1 条用户消息；其关联 Run `18beee04-47e3-43b2-8f36-dc5a4e758e0e` 状态为 `succeeded`；event-log 共 5 条持久事件：`run.status`、`runtime`、2 条 `assistant_delta`、`completed`。消息 ID：`f90450e2-2334-434f-aae9-e659dc38ed49`。这补齐 12.17 的服务端唯一性和持久事件证据。

Tauri Android 对照中，先将随包 Vite 资源按 Web 模式构建并配置 HTTPS API。初次登录时 CSP `connect-src` 未含测试 API origin，WebView 阻断连接；在隔离配置中放行精确 API origin 后，Android 默认信任策略拒绝本机测试 CA。debug 对照 APK 加入仅 debug 生效的 `debug-overrides` 用户 CA 信任后，`GET /auth/csrf` 返回 200，TLS 连通。

认证仍不通过：Tauri 页面源为 `http://tauri.localhost`，API 为 `https://10.0.2.2:18768`；现有后端 session/CSRF Cookie 均为 `SameSite=Lax`，跨站登录 POST 返回 `403 CSRF validation failed`。Capacitor PoC 将 WebView hostname 配成 API 主机 `10.0.2.2`，使本地页面和 HTTPS API 同站，现有 Cookie + CSRF 合同可用。Tauri 未建立认证会话，因此其 Run/SSE 未执行，不能记录为通过。

| 对照项 | 结果 | 证据 / 限制 |
|---|---|---|
| Tauri Android 最小宿主构建与安装 | 通过（API 35 x86_64 模拟器） | `android build --debug --apk --target x86_64` 成功并可启动，不含桌面 sidecar / 多 WebView。 |
| API 网络与 TLS | 通过（debug 对照配置） | 放行 HTTPS CSP 并为 debug 包添加测试 CA 信任后，`GET /auth/csrf` 返回 200；不代表客户 CA 或 release 信任策略。 |
| Cookie + CSRF 登录 | 不通过（跨站 SameSite） | 登录 POST 返回 403。当前后端 cookie 为 `SameSite=Lax`，Tauri `tauri.localhost` 与 API IP 不同站；没有放宽全局 Cookie 策略绕过。 |
| Tauri Run/SSE | 未测（认证前置失败） | 未登录成功，未创建 Run 或订阅 SSE。 |
| 选型决策 | Capacitor 作为 Android 主路线；Tauri 不纳入当前方案 | Capacitor 已通过同站 HTTPS 登录和 API 24/35 的消息、Run、SSE 核心链路。若未来重新评估 Tauri，先设计移动专用认证凭证或受控同源代理，再复验撤销和 SSE。 |

本机模拟器 PoC 的 Android 容器选型已经收口为 Capacitor。客户专网 HTTPS、代表设备、客户 MFA 政策及正式签名分发仍未验收；这些客户环境条件未确认前，不进入试点或宣称可交付。

### 12.19 Android 移动 MVP 实现与 LAN 手测包（2026-11-08）

移动 App MVP 按独立手机前端实现，不再以桌面 Web 界面缩放适配。Vite 移动构建启用 `MobileApp` 专属入口，React 静态资源随 Capacitor Android APK 分发，业务数据仍通过现有 Web API 获取。IM 入口不出现在移动模式中。

| 功能 | 实现状态 | 说明 |
|---|---|---|
| 登录与会话 | 已实现 | 复用 Web 登录/MFA、Cookie + CSRF 和账号授权；登录 Cookie Max-Age 与 8 小时服务端 session 上限一致。客户身份隔离/会话保留政策仍需安全评审。 |
| 项目、会话与聊天 | 已实现 | 独立手机会话列表、项目选择、新建/切换会话、消息流、Run 状态及停止；新增刷新按钮以同步 Web 端创建的会话。新消息通过现有后端处理，并显示所选供应商模型。 |
| 模型与工具设置 | 已实现 | App 专属设置包括已配置供应商/模型、视觉能力、Agent、Skill、MCP、网页访问、项目工具权限、语言和账号；权限回显按服务端文件访问策略判定，避免 Web 禁止主机命令导致误显示受控访问。 |
| 会话操作 | 已实现 | 顶栏菜单支持改名、定时任务和删除；文件浏览/预览及附件上传位于移动导航/聊天 Composer。 |
| Android 容器及品牌 | 已实现 | Capacitor Android APK，应用名“HydroAgent”，启动图标使用分支 T 图标；移动构建包含 Chromium 53 legacy bundle。 |
| LAN API 接入 | 已实现（开发/手测） | `start-web.ps1 -ListenOnLan -LanAddress <电脑IPv4>` 将 API 绑定到可达接口；`build-android.ps1 -LanApiUrl http://<电脑IPv4>:8768` 仅为 debug APK 加入该 IP 的 cleartext allowlist。Vite 仍绑定 loopback；端口访问应限于受信专网并按需配置防火墙。 |
| 本轮自动化验证 | 通过 | 移动端定向测试 12 项、`npm run build`、后端项目权限相关测试 18 项、APK debug 构建、安装到已连接 Android 手机、健康检查和手机到 `192.168.1.3:8768` TCP 连通检查均通过；`git diff --check` 通过。 |
| 当前手机端到端状态 | 待用户手测 | 最新 LAN APK 已显示登录界面并具备 API TCP 连通性。本轮未使用客户账号在该 APK 上完成登录、发消息和收到模型回复；请用实际账号继续手动验收。 |
| 客户部署与发布 | 未验证 | 客户 DNS/VPN/TLS 证书、最低 Android 版本、代表设备、正式签名、MDM/APK 分发、升级/回滚和 iOS 均未完成。当前 APK 是 debug 测试包，不得作为客户正式发行包。 |

本节将“移动 MVP 是否已实现”和“PoC/客户试点是否验收”分开：MVP 功能实现状态为完成；客户专网与正式发行仍以第 6.3 节验收矩阵为准。手动测试环境当前开发机 API 地址为 `192.168.1.3:8768`，换网或地址变化时按 `scripts/mobile-poc/README.md` 重启 LAN 服务并重建 APK。

### 12.20 HTTPS 域名登录修复（2026-11-08）

使用 `https://hpapp.myseek.fun` 构建时，APK 曾把 Capacitor 本地静态资源 origin 与 API origin 配成同一个 HTTPS host。Android WebView 将同 host 下的 `/api/...` fetch 拦截为本地资源请求，并回退到 `index.html`，导致登录解析 HTML 时出现 `Unexpected token '<'`。修复后 APK 在默认 HTTPS 端口使用 `https://mobile.<api-host>` 作为本地资源 origin，API 仍访问配置的 HTTPS host；两者保持 same-site，使 host-only、`Secure`、`SameSite=Lax` session/CSRF Cookie 可继续工作。启动 Web 开发服务时，`start-web.ps1 -TunnelHostname` 将此精确 origin 加入 CORS/CSRF allowlist，无需为本地资源 origin 创建 DNS 记录。已通过手机 WebView 复现确认修复路径，完整 APK 安装登录验收记录于后续验证结果。

### 12.21 共享聊天生命周期与竞态修复（2026-11-08）

移动端删除独立的回复文本累加、运行结束和取消实现，改用 Web/SW 已使用的 `useRunLifecycle` 与 `appReducer`。新增 `useConversationChat` 作为移动端会话选择适配层，负责选择请求版本、项目列表刷新、发送请求锁和账号生命周期隔离；发送期间返回列表不会取消后端运行。待返回发送结果的归并函数也从 Web 页面抽取到共享模块。

共享层处理重复 SSE 序号、历史重放与持久化回复归并、终态事件收尾、流中断重连，以及 Web 模式下的持久化回复轮询与终态恢复。旧运行结束或刷新较晚时，只更新对应运行，不覆盖下一轮消息，也不清除新运行标记。退出或切换账号时关闭旧订阅、清除轮询并丢弃旧请求结果。

回归覆盖跨会话晚到发送结果、重复事件、仅有错误事件而无 end、结束刷新失败保留回复、账号切换、连续发送、断流重连、轮询恢复和取消。账号认证页面及登录/MFA 状态尚未合并为共享 hook；移动端请求收到 HTTP 401 时增加中文重新登录提示，此项不代表此前手机错误的原始请求已定位。

验证结果：11 个相关测试文件共 148 项测试通过，前端 TypeScript/Vite 构建及 Android APK 构建通过。LAN APK 已安装到小米真机，使用真实后端和 DeepSeek 模型完成两轮对话；第二轮发送后立即切换到原有会话，确认输入框可用、测试消息没有串入其他会话，后端两轮运行均为 succeeded。临时测试会话已删除，未修改原有会话内容。

### 12.22 CSRF Cookie 轮换恢复（2026-11-08）

手测时出现 `CSRF validation failed`：测试清理过程额外访问 `/auth/csrf`，后端重新生成 Cookie，而页面仍缓存旧令牌。Web/App 的共享请求层新增精确恢复：仅对写请求收到 HTTP 403 且响应明确为 CSRF 校验失败时刷新令牌并重试一次；并发失败共用令牌刷新，不重试普通权限错误、401 或服务器错误。

相关 50 项前端测试和构建通过，修复 APK 已安装到真机。使用临时会话刻意轮换 Cookie 后，改名请求按 `PATCH 403 → GET /auth/csrf 200 → PATCH 200` 自动恢复。临时会话通过 App 删除，原会话及未发送草稿已恢复，未代用户发送草稿。

### 12.23 移动聊天断网与恢复提示（2026-11-08）

生成期间断网时，在输入框上方显示“网络连接已中断，正在等待恢复；任务可能仍在服务器执行。”；网络恢复后显示“连接正在恢复，正在同步回复…”，成功同步后自动隐藏。复用现有状态样式，提供中英文文案和辅助技术状态通知，保留已有回复，不自动重发用户消息。切换到空闲会话时不携带上一会话的连接提示。

连接状态由共享聊天生命周期提供，结合浏览器网络事件和实际请求失败判定。非终态流结束且刷新因断网失败时保留运行订阅恢复能力，避免长时间断网后丢失运行跟踪；过期会话和请求结果不会清除当前连接状态。

验证：7 个相关测试文件共 127 项测试通过，前端构建、LAN Android debug APK 构建和真机安装通过。小米真机通过 WebView 网络条件模拟断网，确认断网提示、恢复同步提示及同步后隐藏，发送请求计数为 1；此次验证未切换手机物理 Wi-Fi。临时测试会话已删除，原会话与未发送草稿已恢复。

后续手测发现“生成中关闭 Wi-Fi、移动数据保持开启”仍可能没有提示：系统在线状态不能代表局域网后端可达，挂起的同步请求也不会立即报错。为运行恢复读取增加 5 秒超时，中止超时读取并进入现有连接失败提示和重试流程，不中止后端任务，不重发消息。普通会话读取不受此超时限制。8 个相关测试文件共 135 项测试及前端、APK 构建通过，修正版已安装。真机受控挂起会话读取时 `navigator.onLine` 保持 true，超时后提示出现；解除挂起后同步成功、提示隐藏，发送计数始终为 1。此项为请求挂起故障注入，Wi-Fi 与移动数据实际切换仍由用户继续手测。

用户随后确认真机手测已恢复正常，并要求提交本次修复。

### 12.24 移动聊天执行状态与共享过程展示（2026-11-08）

移除“模型名称＋空白回复框”占位，空的 assistant 消息不绘制气泡，正文出现后再显示模型标识和回复。发送请求期间显示“正在发送”；接受后按实际运行状态显示等待执行、准备回复、思考、工具执行或等待审批。断网提示仍独立显示在输入框上方，不与任务失败混淆。

移动聊天按消息关联运行，直接使用 Web 的 `RunTimeline` 和 `ApprovalCard`。时间线增加可选的折叠态活动摘要，复用现有事件解析、工具调用归并和过程展开能力，展示当前工具及完成数量；新增选项默认关闭，Web/SW 保持原有展示。手机过程默认折叠，不显示推理正文；历史工具过程及失败、取消信息仍可查看。审批决定通过共享聊天适配层更新状态，防止重复提交和旧账号请求回写。

验证：10 个相关测试文件共 179 项测试通过，覆盖空回复过滤、思考与工具状态转换、流式正文保留、过程展开、审批操作及账号隔离，并回归 Web/SW。前端 TypeScript/Vite 和 LAN Android debug APK 构建通过。小米真机真实后端对话显示准备与思考状态，空回复框数量为 0，完成的只读 `ls` 调用可展开查看；该工具耗时 3ms，未在轮询截图中捕获实时执行瞬间，实时工具摘要由定向测试验证。真机检查未发现横向溢出，过程按钮高度 32px，字号继承全局 token 与手机系统缩放。

### 12.25 移动消息附件展示（2026-11-08）

从 Web 消息组件抽取 `MessageAttachments` 及附件样式，Web 与移动消息共同使用图片缩略图、文件名/大小卡片、音视频播放控件和图片失效占位。手机不再丢弃只有附件、没有正文的消息，并复用 Web 正文过滤以隐藏内部附件标记。

手机新增附件预览弹窗：图片可放大查看，2MB 以内的文本、Markdown、CSV、JSON 和 HTML 以纯文本显示，不执行附件中的 HTML；读取失败显示明确提示。PDF、Office 和其他二进制文件展示文件卡片及大小，点击说明需通过 Web 打开，当前不提供 App 内文档渲染或原生下载能力。

验证：8 个相关测试文件共 180 项测试通过，包含 Web 消息/附件接口、移动纯附件消息、图片预览、文本预览、失效附件、音视频控件及会话切换，前端和 LAN APK 构建通过。新版已安装到小米真机，真实历史会话两张图片缩略图均加载成功，放大弹窗正常、无空白气泡及横向溢出。文档卡片、音视频控件和文本读取以自动化测试验证，本轮未新增或修改用户历史消息。

### 12.26 移动工程文件预览（2026-11-08）

在 App 底部“文件”中浏览项目目录并点击文件，可在 App 内只读预览，关闭预览后返回原目录。复用 Web 的文件类型判断与 `ResourceContentView`，支持文本/代码、Markdown、图片和音视频；二进制文件不再先请求文本接口。目录请求带版本及项目校验，避免较晚返回的结果覆盖当前目录。

文件预览页左上角返回箭头与关闭预览按钮均返回所在目录的文件列表，保留当前目录；文件列表页的返回箭头仍进入会话列表。已通过移动页返回行为回归测试。

HTML 提供预览/源码切换，读取现有文本接口后使用 `srcdoc` 在禁用脚本的沙箱中渲染，避免直接嵌入 API 页面被 WebView 响应策略阻止。保留文件目录作为相对资源基址，但需要脚本的交互页面不在本轮支持范围。PDF 使用随 APK 打包并按需加载的 PDF.js，在手机本地逐页渲染，支持上一页/下一页及页码；不依赖在线转换或外部 CDN。Office 和未知类型显示现有不支持说明，本轮不提供编辑、原生下载或 Office 转换。

验证：8 个相关测试文件共 173 项测试通过，覆盖文件入口、类型分流、Markdown、HTML 沙箱及源码、读取失败、PDF 翻页/加载失败/关闭释放，并回归 Web/SW 和聊天展示；补齐测试数据类型后，预览相关 6 项测试复跑通过。前端 TypeScript/Vite、LAN Android debug APK 构建及小米真机安装通过，`git diff --check` 通过。真机使用现有项目文件验证两页中文 PDF 展示和翻页、Markdown 排版、HTML 实际渲染与源码切换，无横向溢出。音视频及 Office 提示主要由共享实现和自动化验证覆盖；未修改工程文件或历史消息。

PDF 当前按宽度适配，未提供缩放、搜索、文本选取；最低 Android/WebView 版本、大型/加密文档及未内嵌字体文档仍需客户环境验收。工程文件预览与消息附件弹窗是不同入口，消息附件的 PDF/Office 限制仍按 12.25 节说明。

### 12.27 三端会话附件入口（2026-11-08）

桌面和 Web 在会话顶栏新增回形针“会话附件”按钮，手机在会话“…”菜单新增同名入口。三端复用 `ConversationAttachments`，从已鉴权取得的当前会话消息中汇总已发送附件，按附件 ID 去重、上传时间倒序排列，显示原始文件名、类型、大小和上传时间。未发送草稿附件不计入列表；无附件显示空态。附件仍存储在后端附件目录，不会自动复制进工程目录；用户可在附件管理界面显式执行“保存到工作区”，将附件复制到当前会话所属项目。该操作沿用项目归属校验和同名冲突保护，不新增跨会话或全局文件管理权限。

共享 `AttachmentPreviewContent` 提供图片、音视频、PDF 和 2MB 以内文本预览，失败与暂不支持的类型有明确提示。手机消息附件弹窗也复用该组件，因此 12.25 节的消息附件 PDF 限制由本节替代：现已可在应用内使用 PDF.js 逐页预览；Office 仍不支持应用内转换。HTML 附件按纯文本显示，不执行脚本，区别于工程 HTML 的沙箱页面预览。

列表和预览页均可“定位原消息”：关闭弹窗、在当前聊天记录内定位并聚焦消息；定位后暂停滚动跟随，避免生成过程立刻将用户带回底部。桌面端打开附件弹窗时暂停原生预览窗口的显示，避免遮盖弹窗。会话切换时按会话 ID 隔离列表及预览选择。

验证：9 个相关测试文件共 139 项测试通过，覆盖去重/排序、空态、图片与纯文本预览、失效附件、会话隔离、桌面/手机入口和消息定位，并回归 Web 恢复、原消息展示及工程/PDF 预览。前端 TypeScript/Vite 和 LAN Android debug APK 构建通过，已安装小米真机。浏览器以桌面和手机视口检查共享列表：正文 15px、元信息 12px、按钮 14px/40px，无横向溢出；真机确认真实会话 4 个附件列表、图片加载和消息定位。本轮未修改用户消息或工程文件；Tauri 原生窗口遮挡切换仍需桌面客户端手测。

顶栏布局修正：桌面/Web 将附件、预览缩放与预览开关统一放入固定位置的 flex 按钮组，取消单按钮的固定坐标。浏览器使用实际 ConversationWorkbench 验证 1440px、800px、393px 窗口及预览打开、最大化、关闭状态，按钮均无重叠或越界；59 项相关测试及前端构建通过。

附件连续预览：共享会话附件弹窗新增上一个/下一个附件和当前位置计数，按附件列表顺序切换，首尾及单附件情况下禁用对应按钮。切换时重新挂载预览内容，取消旧读取并重置失败状态、滚动位置和媒体/PDF 状态；定位原消息始终关联当前附件。PDF 的上一页/下一页与附件导航独立。相关 5 个测试文件共 76 项测试、前端及 LAN APK 构建通过；浏览器桌面和手机视口检查导航按钮 14px/40px、无横向溢出。
小米真机已安装新版，验证第 1 个 → 第 2 个 → 第 1 个附件切换、计数及文件名更新、图片加载正常且无横向溢出，原会话页面已恢复。

附件视觉调整：连续预览改用内容左右两侧的独立箭头区域，保留辅助标签、首尾禁用、计数与定位原消息，不遮挡媒体/PDF 控件。附件列表中的图片显示 64×64 懒加载缩略图，失效时显示图片失效占位；文档、音视频保留类型图标。77 项相关测试及前端/APK 构建通过；浏览器桌面/手机视口验证箭头与内容不重叠、无横向溢出，真机三张图片缩略图均加载成功。

附件缩放：共享预览新增图片放大/缩小、适应窗口、原始比例，支持鼠标或单指拖动、手机双指缩放；切换附件恢复适应窗口。文本附件支持 75%–200% 用户字号缩放及恢复默认，不改变应用全局字号。PDF 继续按宽度逐页适配。

验证：5 个相关测试文件共 78 项通过，覆盖缩放、边界、手势取消、附件切换和聊天回归；前端 TypeScript/Vite、LAN APK 构建及小米真机安装通过。浏览器检查 32px 控件高度、14px 控件文字，文本从 13px 放大到 16.25px，393px 视口无横向溢出。真机 WebView 通过 CDP 注入双指触控，图片由约 14% 放大至 37%，原始比例拖动后双向滚动各约 40px；并非人工手势验收。共享组件同时供桌面/Web 会话附件面板及手机消息附件弹窗使用。

电脑图片预览增加 Ctrl + 滚轮缩放，以鼠标位置为中心，普通滚轮保留滚动。预览中显示中英文操作提示（13px 辅助文字，仅支持鼠标的设备显示）。原生非 passive wheel 监听只在图片区域拦截 Ctrl + 滚轮，关闭预览时释放。11 项相关测试、前端构建及 diff 检查通过；浏览器实际 Ctrl + 滚轮将图片由约 41% 放大至 49%，网页缩放比例保持 1。

### 12.28 移动手势与返回层级（2026-11-08）

新增移动专用手势 hook，在触摸方向明确后锁定操作：屏幕左缘 28px 内右滑超过 80px 返回；会话行左滑露出删除按钮（88px），仍须点击并二次确认，滑动本身不删除；会话列表和工程文件列表在顶部下拉，达到阈值后松开刷新。未到阈值、多指介入、系统取消、列表已滚动或请求处理中均不触发刷新。纵向滚动、输入控件、图片缩放拖动、代码及音视频控件保留原交互，聊天历史不提供下拉刷新。

返回按钮、边缘右滑和 Android 系统返回共享页面层级：先关闭弹窗/菜单或收起侧滑操作，再从文件预览返回所在目录、子目录返回上级、根目录/会话/设置返回会话列表。Android 使用版本控制中的 MainActivity 与 OnBackPressedDispatcher 转发返回事件，首页无页面可返回时将任务移至后台。prepare-android.ps1 每次将该入口复制到生成工程，确保重新打包仍生效。

验证：5 个相关测试文件共 84 项通过，覆盖方向冲突、多指与取消、误点击抑制、刷新阈值与重复拦截、删除确认及正确会话 ID、目录刷新保留路径、弹窗/预览/目录/首页返回。前端 TypeScript/Vite 与 LAN APK 构建通过，已安装小米真机。通过真机 WebView CDP 触控验证侧滑按钮、确认与取消、下拉会话/文件请求、边缘返回和页面无横向溢出；未删除真实会话。小米系统拒绝 ADB 注入返回按键（INJECT_EVENTS），因此 Android 实际系统边缘返回/返回键与输入法收起仍需人工验收，页面返回事件分发已由测试覆盖。
### 12.29 移动项目管理（2026-11-08）

会话列表的项目选择框右侧新增“…”项目管理入口，支持新建服务端项目、修改名称、归档、恢复及删除，提供活跃/已归档列表与刷新。复用现有项目 API、新建与归档/删除确认组件，不复制后端业务；新建项目及恢复项目后选中对应项目。切换项目清理原会话、草稿附件和文件预览；当前项目归档或删除后选择剩余活跃项目，没有项目时显示空态。

归档保留项目数据，可在已归档列表恢复；删除使用已有二次确认，说明永久删除聊天、运行等项目数据，但不修改源文件夹。服务端继续校验归属权限并阻止归档/删除存在活动运行的项目。写操作处理中禁止重复提交；写入成功但刷新失败时展示错误，不自动重做写入。取消嵌套弹窗优先返回项目管理，列表异步返回不会覆盖另一个状态页。

验证：5 个相关测试文件共 80 项通过，覆盖创建与自动选择、改名、归档最后一个项目、恢复、删除取消/失败/成功、重复提交、刷新失败、异步列表隔离和嵌套弹窗返回，并回归 Web 与聊天展示。前端 TypeScript/Vite、LAN Android debug APK 构建通过，最新 APK 已安装小米真机。真机验证活跃/归档切换、刷新、项目菜单、新建/改名/归档/删除弹窗及取消，未修改或删除真实项目。实际计算样式：分段按钮 38px、项目行 40px，控件文字随系统缩放为 15.4px，页面无横向溢出；真实写入流程由模拟 API 的交互测试覆盖。GitNexus 将移动主组件列为高影响范围，已审查项目选择、会话清理与文件请求失效路径；本轮未修改共享聊天和后端业务逻辑。

移动新建会话默认模型修复：移除对临时 `choice` 的强制检查，与 Web 一样仅提交项目 ID，由后端使用当前账号保存的默认模型及最新授权解析模型。修复进入已有会话清空临时选择后，再新建被错误引导到模型设置的问题；后端无可用模型或创建失败时保留已有错误提示。新增两项回归，覆盖有/无缓存默认模型时先进入历史会话再新建，均不提交缓存模型。相关 25 项测试、前端及 LAN APK 构建通过，修正版已安装小米真机；本轮未创建真实会话。

移动默认模型勾选修复：账号默认模型状态不再随进入历史会话清空，当前会话模型与账号默认模型分开使用；没有当前会话时仅使用账号接口返回的有效默认模型，不以供应商全局默认项或列表首项冒充。修改会话模型不覆盖账号默认值；修改账号默认模型仅在后端保存成功后更新勾选，失败保持原选择。30 项相关测试、前端 TypeScript/Vite 与 LAN APK 构建通过。已安装小米真机，并复现“进入历史会话→返回→设置”路径，实际勾选 deepseek-flash，与登录态默认模型接口一致；未修改用户模型配置或消息。页面无横向溢出，修复截图位于 output/playwright/phone-model-selection-fixed.png。
### 12.30 项目与会话多端同步（2026-11-08）

App 与 Web 复用现有应用级 SSE 通道。项目/会话新建、改名、归档、恢复和删除成功后，后端发布账号范围的目录变更通知；项目移除及恢复到列表也发送通知。删除事件使用操作时已验证的账号归属，避免对象删除后无法再次查询归属而丢失通知；其他账号不能收到该通知，事件响应不包含内部账号标识和正文。

新增共享 useWorkspaceSync：合并短时间重复通知，串行读取项目/会话元数据，切换账号、项目、列表状态或会话时使旧响应失效。SSE 初次连接与重连、切回前台、网络恢复时重新核对；页面可见时每 60 秒兜底一次。同步请求超过 15 秒即放弃其回写资格，避免挂起读取阻塞后续恢复。网络错误不按删除处理。保留当前列表筛选与导航，不因其他端新建而自动跳转；原有 IM 创建入口行为不变。

同步只更新列表与当前标题，不替换消息、运行流或输入框。当前对象确实删除或从可用状态变为归档/移除时，退出失效页面并显示说明；移动项目管理弹窗也刷新对应活跃/归档列表。账号默认模型与草稿不属于本次跨端同步范围。当前实时通知使用单后端进程内事件总线，多 worker 部署若要求即时通知需引入共享总线；前台刷新及定时兜底仍通过后端持久数据核对。

验证：6 个前端相关测试文件共 95 项通过，覆盖通知合并、旧账号/旧导航响应、多次事件期间的读取隔离、挂起超时恢复、404 与网络失败区分、草稿/历史回复保留、远程标题更新及删除退出，并回归现有 Web/移动管理与运行通知。后端 Web 认证/管理 46 项及运行事件总线兼容性 1 项通过。前端 TypeScript/Vite、LAN APK 构建通过。

真实后端与小米 App、独立浏览器 Web 联调：Web 创建/改名项目后 App 自动更新；App 创建会话后 Web 自动出现；Web 改名会话后 App 标题更新且未发送草稿保留；两端分别删除另一端正在打开的临时会话，另一端均退出并提示；Web 归档项目、App 恢复项目以及 App 删除项目均同步。临时测试项目及其会话数据已清理，手机恢复原项目，未发送测试消息或调用模型。开发后端自动重载曾卡在旧工作进程，确认当前账号无运行任务后重启工作进程，通知生效；此项未修改启动脚本。无新增布局样式，浏览器会话行字号仍为 15px，手机无横向溢出。

### 12.31 移动 App 代码审查修复（2026-11-08）

逐项确认并修复本轮审查的七个问题：

1. 中文输入法组合输入期间，Enter 和兼容事件 keyCode 229 不再发送未确认文字；普通 Enter 发送及 Shift+Enter 换行保留。
2. 项目切换立即清空旧能力目录，并忽略旧项目的 Agent、Skills、MCP 异步响应。
3. 新建会话请求绑定账号和项目导航版本，切到其他项目或切走再切回时，旧响应不再强制打开会话或改写当前忙碌状态。
4. 批量附件上传保留成功项，失败项显示文件名和原因；上传状态按会话隔离，旧上传结束不影响新会话的附件和上传状态。
5. 工程目录路径与文件列表在读取成功后一起更新，失败保留原目录，避免新路径下展示旧文件。
6. 聊天滚动只在接近底部时跟随新回复；阅读历史时保持位置，滚回底部或主动发送后恢复跟随。
7. SSE 不可用而 HTTP 可访问时，共享运行恢复逻辑同时恢复审批与运行状态；较旧的 HTTP 快照不覆盖新流事件或本地审批决定，已完成审批不被重新打开。此项由 Web、桌面和移动共享，其余修复位于移动前端。

新增 11 项回归测试，覆盖输入法、项目导航竞争、能力目录隔离、部分上传失败、跨会话上传竞争、目录读取失败、历史滚动及审批恢复/旧快照竞争。18 个相关测试文件共 259 项通过，包含 Web/SW 与移动聊天、附件、文件、项目同步和运行恢复；前端 TypeScript/Vite 构建通过，git diff --check 通过。本轮没有修改后端业务代码。

LAN Android debug APK 构建并安装到小米真机。通过真实 WebView 的浏览器拦截响应验证输入法组合事件、部分上传保留、历史滚动保持，以及静默 SSE 时 HTTP 恢复审批并继续运行；未调用模型、执行真实工具授权或改写服务器会话数据，验证后解除拦截并恢复真实页面。实际聊天/输入文字随系统缩放为 16.5px，无横向溢出；本轮未新增布局样式。输入法验证使用合成组合事件，实体软键盘及客户网络环境仍属于人工验收范围。


### 12.32 主分支精细移植与验收（2026-11-08）

主分支起点 `0407db8436e6862f02ed836a38e1487ec954ee70`（v0.2.68），本地回退标签 `backup/master-before-mobile-20261108`。按 `b953e28..d266476` 的移动净改动移植，未整体合并行业分支。保留主分支产品、H 图标、8768 API 端口、环境变量前缀、桌面功能及发布版本。Android 使用独立包名 `com.hydroagent.mobile`，可与原行业 App 共存。

交付独立移动布局、中文默认语言、主题/语言设置、默认模型与工具配置、真实后端对话、思考/工具进度、公式、附件与工程文件预览、项目/会话管理、刷新/返回/侧滑手势、多端目录同步和共享聊天恢复 hooks。主分支 RunTimeline 沿用原有行为，只补移动所需展示参数；未引入行业专用过程展示。移动默认中文不改变桌面/Web 系统语言策略。

验证证据：

- 前端全量 74 个测试文件、753 项通过（`npm test -- --maxWorkers=2 --reporter=dot`）。并发较高时曾有预览生命周期超时，独立复验及限制两个 worker 的全量复验均通过。
- 后端 Web 认证 47 项；Web 模式、运行事件、会话管理、产品配置 68 项；附件 36 项，共 151 项通过。测试使用工程自带虚拟环境。
- `npm run build`、`npm run build:web` 与 Android LAN debug 构建通过。生成目录 `.build/mobile-master`，目标 `http://192.168.1.3:8768`，APK 已安装小米真机。
- 真机联调使用真实主分支后端的隔离测试账号/数据和本机确定性模型服务，验证登录、默认模型新建会话、发送/持久化回复、公式渲染、结束后继续输入、上传图片、附件列表及预览；未调用客户外部模型。Web 与手机分别改名会话后，另一端自动更新。Web 删除手机正在打开的会话后手机退出失效页面，手机删除项目后 Web 自动移除；临时项目已删除，两端测试账号均退出。
- 浏览器核对聊天、侧栏、设置、Skills、MCP、预览；控件/导航复用全局样式，未发现横向溢出。手机受系统缩放影响聊天及输入字号为 16.5px，预览图片正常加载。实际 WebView 合成触摸事件验证侧滑显示删除、边缘返回文件列表及下拉刷新派发；工程文本预览已读取真实文件。合成事件不能代替实体触摸与 Android 系统手势验收。
- 验收发现损坏 PNG 校验遗漏 Pillow 的 SyntaxError，现统一转为 InvalidImage；新增真实 PNG 校验和损坏回归，避免上传返回未处理 500。

服务地址仍随 APK 构建，登录前修改地址未交付；地址变更须重建覆盖安装。APK 是开发签名，iOS、生产签名/MDM、客户专网 HTTPS 和设备矩阵未验收。当前目录同步实时通知为单进程总线，多 worker 部署需共享总线。实体输入法、系统返回手势、切后台及网络切换仍需用户手测。

### 12.33 Android App 0.2.82 发布与个人订阅页面对齐（2026-11-16）

管理员在移动 App 中沿用普通用户的“设置 → 用量”页面，可查看本人 Token 用量、长期余额、当前/待生效订阅，并按支付服务状态扫码充值或订阅/续费。移动 App 暂不提供套餐配置、价格管理、账号套餐分配等管理员计费操作；这些操作仍由 Web 管理端提供。管理员在 App 中的用量与订阅始终按本人账号隔离。

正式 Android 发布版本为 `0.2.82`，标签 `android-v0.2.82`，发布提交 `7a4980da7d33c9ce84914dbee5d31a1e0565f63c`。Android Release 工作流运行 [43829232147](https://github.com/ynzys/HydroAgent/actions/runs/43829232147) 的签名 APK 构建、签名校验、GitHub Release 和 Aliyun OSS 上传均成功。构建 API 地址固定为 `https://ha.myseek.fun`，Capacitor WebView 来源为 `https://mobile.ha.myseek.fun`。

公网 `latest.json` 已核对为版本 `0.2.82`、`versionCode=20082`，APK 大小 `5,340,630` 字节，SHA-256 `56e936a4ae7264a1acb008d3b3d5844d0c76ee77040948cb77d8aff92fa355f1`；正式下载页返回 HTTP 200。发布前移动端 56 项测试通过，Web 前端和 Android Debug APK 构建通过。Web 开发脚本新增 `-Client app|web`，允许在局域网浏览器预览 App 界面；使用方式见[本地网页发布说明](本地网页发布.md#app-界面本地预览)。
