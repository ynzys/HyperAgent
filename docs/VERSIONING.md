# HydroAgent 版本号规则

HydroAgent 从 `0.1.0` 开始启用版本号规则。当前版本 `0.2.65` 是 `0.2.0` 运行时基线上的补丁版本，完善 Web 与桌面端的网站发布配置。

## 当前基线

- 当前版本：`0.2.65`
- 发布基线提交：`dfd9715`（HydroAgent 产品身份改名）
- 最新版本 tag：`v0.2.65`（桌面发布）和 `web-v0.2.65`（Web Linux 发布）
- Changelog：[`CHANGELOG.md`](../CHANGELOG.md)

## 版本格式

使用 SemVer 风格的三段式版本号：

```text
MAJOR.MINOR.PATCH
```

在 `0.x` 阶段，HydroAgent 仍处于产品边界快速收敛期，因此版本语义按下面规则执行。

## 递增规则

- `0.2.65`：发布链接使用共享基础域名并兼容旧站点子域名；完善 IP 发布端口提示。

- `0.2.64`：完善 Web 网站发布配置与校验，并新增桌面端发布配置管理。

- `0.2.63`：调整海洋主题以匹配登录界面；修复邮箱未验证账号删除后的残留状态并处理重复验证请求；聊天消息支持 LaTeX 数学公式渲染。

- `0.2.62`：完善 Web 注册后的默认 API/服务、模型与 Agent 授权，默认并发上限为 3；新增首次管理员凭据初始化文件与可配置引导；邮件验证链接改为可点击 HTML 超级链接，并统一注册提示的 i18n 展示。

- `0.2.61`：统一升级 Web 与桌面版本号；扩展 CI 覆盖完整前后端测试，并从 x86_64/aarch64 归档验证依赖安装与服务启动。

- `0.2.60`：修复子 Agent 声明的 Skills 访问、主子 Agent MCP 工具共享与 stdio 连接可见性、断开重连和退出清理。

- `0.2.59`：DeepAgents 升级至 `0.7.28`，适配原生文件删除、Skills middleware 与手动上下文压缩，并补齐兼容性测试。

- `0.2.46`：完成 S4c 音频与视频附件闭环，支持桌面端受控播放、飞书入站隔离下载/扫描/配额检查及跨 endpoint 转发；后端 `813 passed`、前端 `459 passed`，发行构建由 GitHub Actions 执行。

- `0.2.45`：定时任务（到点自动跑一轮对话、任务列表、可挂到已有聊天、一个聊天一个任务、侧栏时钟标记一键启停）；新建/编辑/查看任务统一在弹窗里完成；归档聊天会停用其任务，跑着时「立即运行」被拒绝而非排队；弹窗补齐键盘操作。
- `0.2.44`：macOS 发行物补齐 Developer ID Application 签名与 Apple notarization：CI 从受保护 secrets 读取证书和 App Store Connect API Key，签名、公证并装订 `.app`，单独公证和装订磁盘映像（Tauri 对 DMG 只签名不公证），校验 `.app` 与 updater 归档内 `.app` 的签名、票据和 Gatekeeper 评估，并新增签名 sidecar 启动冒烟测试；新增 PyInstaller `--onefile` sidecar 所需的 `entitlements.plist`；新增只构建不发布的 `validate` 发布模式；下载页把安装帮助入口移到发行卡片上方。
- `0.2.43`：模型能力自动探测与恢复（端点模态列表 + provider 内置 profile 表，来源标注为自动探测 / 手动 / 未知，`Auto` 动作可交回探测且不覆盖手动值）；视觉输入三态（`支持` / `不支持` / `未知`，只有 `支持` 内联发图，其余状态把本轮引用交给已加载的 MCP 工具）；新增 `POST /model-profiles/models/detect-protocol`；新增持久化 `run.status` 事件并让前端提前推进运行状态；修复挂载目录 grep 解析异常被伪装成无匹配；修复新会话首次输入后网页能力被关闭，以及 MCP 服务器配置未改动时丢失已发现工具目录。
- `0.2.42`：新增 macOS 和 Windows 安装帮助页及下载页入口；补充未签名 macOS 内测包、Gatekeeper、Windows SmartScreen 与浏览器下载拦截说明；修复 Anthropic 标准流中 `context_management` 映射值缺少 `model_dump()` 导致的运行失败。
- `0.1.1` 至 `0.1.7`：修复 bug、补充文档、微小 UI 调整，或交付不改变核心数据模型和公开 API 边界的单一能力闭环。
- `0.2.41`：修复会话内消息越多、每次更新越慢：`ChatMarkdown`、`MessageView`、`RunTimeline` 记忆化并稳定回调身份，消除每次父级渲染重复解析全部 markdown；NSIS 安装包与卸载程序配置 `installerIcon` / `uninstallerIcon`，改用应用图标而非 NSIS 默认图标。
- `0.2.40`：聊天区显示改造：助手正文按 GFM 渲染；一轮成为 `用户 → 推理行 → 工具行* → 正文` 的时间线，工具行可收展并带有界结果卡片，旧事件日志视图移除；推理走独立通道（SSE 旁路 + 内容块兜底）并以「已思考」披露，且不进入助手正文；长回复流式渲染只重解析尾部；滚动保持阅读位置并支持一键到底；新增对话显示偏好（标准 / 紧凑）；预览区随工具改动自行刷新；网页能力默认可在设置中配置。事件合同为增量扩展：新增公开事件 `assistant_reasoning` 与 `model_usage`，文件类工具的事件载荷新增有界、脱敏的 `detail`。
- `0.2.39`：Windows 更新安装器启动前停止 Runtime sidecar，并短暂等待继承的进程句柄释放，降低 `app.exe` 尚未退出导致的偶发升级失败；等待仅应用于 Windows。
- `0.2.38`：首个正式对外发布补丁：Run 取消卡死时恢复 Stop 与事件日志、按原始编码预览和保存 GBK/GB18030/UTF-16 文本、下载页徽章防溢出，并从 CHANGELOG 自动填充 updater manifest 的发布说明。
- `0.2.37`：在 HydroAgent 更新通道上发布首个后续补丁，供 0.2.36 安装包验证应用内升级。
- `0.2.36`：将已发布产品身份从 HyperAgent 切换为 HydroAgent，统一应用标识、数据目录、环境变量、sidecar、更新通道和 OSS 前缀；侧栏品牌显示为 Hydro Desktop，安装包与窗口标题仍为 HydroAgent。
- `0.2.35`：显式 `@` 委派（Composer 候选补全与 Run 级指定），以及把超过保留窗口的旧 Run 助手正文由删除改为压缩为 `assistant.segment`。
- `0.2.34`：Foundation schema 13、Agents 设置中默认关闭的 Deep Agents general-purpose 工人，以及统一的 28x16 开关几何。
- `0.2.33`：Agent manifest v2、一次 Run 可冻结多个委派专家、Composer 紧凑选择器（直接运行单选 / 允许委派多选），并补齐 Agent 开发指南。
- `0.2.32`：保留 `industry-intelligence` 内置研究 Agent，对齐 Agent 运行时权限、工具标签、测试和 M5 文档。
- `0.2.30`：修复 macOS 预览 webview 相对标题栏的偏移，并同步文档与进度基线到 `0.2.29`。
- `0.2.29`：修复内置 Agent 未打包进 sidecar（`--add-data`），并为 `latest.json`/`download.html` 上传添加 `Cache-Control: no-cache` 避免 CDN 陈旧 manifest。
- `0.2.28`：修复 Windows 一键启动构建流程——`start-all.ps1` 自动构建 Runtime sidecar 并优先使用 `backend\.venv`，解决 `externalBin` 缺失导致的 `tauri dev` 失败；同步版本。
- `0.2.27`：在 `0.2.0` 基线上完成自动升级第一阶段：更新提示、Tauri updater 签名 manifest、保留版本下载页、后台下载、进度恢复、更新持久化、版本绑定安装校验、Windows 安装前 Runtime 退出、退出自动安装、发布构建优化与文档同步。
- `0.2.0`、`0.3.0`：调整核心流程、改变 API/持久化/权限/运行时边界，或引入多项需要重点回归的用户流程。
- `1.0.0`：产品边界、核心数据模型、桌面壳和主要用户流程进入可长期兼容维护状态。

## 发布流程

1. 确认工作区中待发布改动已提交，且没有误混入无关文件。
2. 同步更新版本字段：
   - `backend/pyproject.toml`
   - `frontend/package.json`
   - `frontend/package-lock.json`
   - `frontend/src-tauri/Cargo.toml`
   - `frontend/src-tauri/Cargo.lock`
   - `frontend/src-tauri/tauri.conf.json`
3. 更新 `CHANGELOG.md`，将待发布内容从 `Unreleased` 移到目标版本。
4. 运行与改动范围匹配的测试或构建验证。
5. 提交版本更新，提交信息建议为 `chore: release vX.Y.Z`。
6. 创建 annotated tag：

```powershell
git tag -a vX.Y.Z -m "HydroAgent X.Y.Z"
```

7. 推送时先推送提交，再推送 tag；推送前确认 tag 指向预期提交。

## 本地发布入口

- Windows：`powershell -ExecutionPolicy Bypass -File scripts\build-release.ps1`
- macOS / Linux：`python scripts/build-release.py`

两者都会读取 `.env.release.local`，准备 Tauri 发布配置，重建 Runtime sidecar，并验证签名后的 Tauri bundle。macOS 本地发布会同时生成 `.dmg` 安装包和 `.app.tar.gz` updater 包。

## 命名约定

- Git tag 固定使用 `v` 前缀，例如 `v0.1.0`。
- 文档中描述版本时使用裸版本号，例如 `0.1.0`。
- 自动化、打包和安装产物优先读取 manifest 中的版本字段，不手写重复版本号。
