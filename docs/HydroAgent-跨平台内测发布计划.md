# HydroAgent 跨平台内测发布计划

> 状态：**第一阶段已完成，本文保留作历史计划与验收基线**，2026-09-01。
> 目标：在开始 M5 Agent Profile/Subagent 实现前，完成可供内测用户安装、升级和卸载的 Windows/macOS 完整发行闭环。
> 发布定位：已收口到 `HydroAgent 0.2.29` 自动升级第一阶段；`0.2.29` 起 macOS 同时发布 dmg 手动安装包与 updater `.app.tar.gz`，后续阶段另行规划。

> 后续变更（已实施）：macOS 发行物已补齐 Developer ID Application 签名与 Apple notarization，由 `release.yml` 的 macOS 任务完成签名、公证、装订与校验。因此本文中所有「macOS 暂不做 / 不做 Developer ID 签名和 notarization」「macOS 未签名」的表述（第 1 节、4.4 节、4.6 节和第 8 节完成定义）均已失效，仅保留为当时的历史决策记录。

> 阶段结论：第一阶段已完成版本元数据同步、跨平台 release workflow、Runtime sidecar 打包、签名 updater manifest、Aliyun OSS 发布、三版本下载页、后台下载与进度恢复、待安装状态持久化、版本匹配校验、Windows 安装前 Runtime 退出和应用关闭时自动安装。公开下载页中的 Windows `-setup.exe` 与 updater 本地临时 `-install` 可执行文件属于不同路径，文件名不要求一致。

## 1. 发布目标

本次发布必须提供可重复安装、签名和自动升级的桌面发行物，而不是要求内测用户预先安装 Python、Node.js、Rust、依赖包并运行开发脚本。

支持目标：

| 平台 | 架构 | 发行物 |
|---|---|---|
| Windows | x86_64 | NSIS 或 MSI 安装包 |
| macOS | Apple Silicon arm64 | `.app` / `.dmg` |
| macOS | Intel x86_64 | `.app` / `.dmg` |

Windows 发行物需要完成代码签名。由于本阶段暂不购买 Apple Developer Program，macOS 内测发行物暂不做 Developer ID 签名和 notarization；必须在内测说明中提供明确、可验证的 Gatekeeper 放行步骤。macOS 正式公开分发前再补齐 Apple 签名和 notarization。

## 2. 第一阶段前的历史阻塞项

以下条目记录第一阶段启动前的状态，当前不再作为现状判断：

- `frontend/src-tauri/tauri.conf.json` 中 `bundle.active` 为 `false`；
- `beforeDevCommand` 使用 Windows PowerShell 和 `Get-NetTCPConnection`，不能作为 macOS 启动方案；
- Python FastAPI Runtime 没有打包为 Tauri sidecar；
- `scripts/start-all.ps1` 和 `scripts/stop-all.ps1` 仅是 Windows 开发辅助脚本；
- 没有 Windows/macOS 的构建矩阵和发行物 smoke 流程；
- README 仍明确说明 Python sidecar、安装包、签名和自动更新尚未实现；
- 当前存在未提交的 M4/MCP 相关改动，不能从 dirty workspace 生成发行物；
- 当前版本文档以 `0.2.1` 为基线，但仓库尚未创建对应 `v0.2.1` tag。
- 旧数据库不自动迁移，当前仍要求用户手工重建数据目录；
- 没有自动升级通道、升级失败回滚和跨版本升级测试。

## 3. 发行架构

```text
Tauri Desktop App
  ├── React/Vite 静态资源
  ├── Python Runtime sidecar
  │     ├── FastAPI API
  │     ├── DeepAgents/LangGraph
  │     └── MCP/Web/Image dependencies
  └── Local data root
        ├── foundation.sqlite3
        ├── runtime/langgraph.sqlite3
        ├── .env
        └── logs/
```

Tauri 负责桌面窗口和生命周期；Python sidecar 负责本机 Runtime。前端只通过 loopback HTTP/SSE 访问 Runtime，不直接访问 SQLite，也不持有模型或 Tavily Key。

### 3.1 Sidecar 约束

- Windows 和 macOS 必须分别构建匹配平台/架构的 Runtime sidecar；
- sidecar 启动时由 Tauri 传递随机 Runtime write token、数据目录和日志目录；
- sidecar 只监听 loopback；
- sidecar 停止时必须清理 Runtime 子进程；
- 用户数据目录不能放在安装目录；
- 不把 API Key、`.env`、SQLite 或用户项目打进安装包；
- sidecar 构建必须锁定依赖版本，并保留构建元数据；
- sidecar 必须支持正常启动、健康检查、优雅退出和异常退出回收；
- Tauri 必须等待 sidecar 健康后再加载主界面，启动失败要显示可诊断错误；
- sidecar 升级时不能覆盖用户数据目录或配置文件。

建议首版使用 PyInstaller/Nuitka 之一生成平台 sidecar；具体工具在实现阶段通过最小 PoC 选择，但最终方案必须在 Windows、macOS arm64 和 macOS x86_64 上可重复构建。

### 3.2 用户数据目录

发行版继续使用平台用户目录语义：

```text
Windows: %USERPROFILE%\.hydroagent
macOS:   $HOME/.hydroagent
```

应用数据、模型密钥、Tavily Key、MCP 配置、Skill 和日志都属于用户本地数据，不随卸载删除，除非用户显式执行清理。

## 4. 五项发布闭环（跨平台版本）

### 4.1 发布内容收口

- 决定当前未提交 M4/MCP 改动是否纳入 `0.2.1`；
- 清理或隔离 `wxpub_output/` 等非产品产物；
- 确认发布分支是干净且可重建的 commit；
- 更新四个版本来源：
  - `backend/pyproject.toml`
  - `frontend/package.json`
  - `frontend/src-tauri/Cargo.toml`
  - `frontend/src-tauri/tauri.conf.json`
- 更新 `CHANGELOG.md`；
- 确认 `v0.2.1` tag 指向最终发行 commit。

### 4.2 跨平台质量门禁

通用门禁：

- backend pytest；
- frontend test；
- frontend build；
- `git diff --check`；
- Runtime `/health`；
- 普通聊天；
- 模型 Profile 配置；
- Skill 发现、安装、加载；
- MCP 配置、信任、连接、调用和清理；
- Web Access/Web Research；
- 图片附件和视觉能力；
- Controlled/Full access；
- Approval、取消、失败、恢复和会话持久化。

平台门禁：

- Windows x86_64 安装、启动、升级、卸载；
- macOS arm64 安装、启动、升级、卸载；
- macOS x86_64 安装、启动、升级、卸载；
- sidecar 启动和退出；
- 文件选择器；
- 数据目录和日志目录；
- 本地 loopback API；
- WebView/WebView2 运行环境；
- 路径、环境变量和进程清理；
- 关闭应用后没有残留 Runtime 进程。

### 4.3 安装与发行物

Tauri Release 构建必须：

- 打开 `bundle.active`；
- 生成 Windows NSIS/MSI 安装包；
- 生成 macOS `.app`/`.dmg`；
- 将匹配架构的 Python sidecar 放入发行物；
- 将必要的图标、权限和资源清单纳入包；
- 对安装包执行自动 smoke；
- 生成 SHA-256 校验值；
- 发布平台、架构、版本和已知限制说明。

安装器必须支持：

- 全新安装；
- 保留用户数据的覆盖安装；
- 卸载应用但保留用户数据；
- 明确的用户数据清理入口；
- 安装失败回滚；
- 安装包和 sidecar 版本一致性校验。

### 4.4 签名与 notarization

Windows：

- 使用受信任的代码签名证书签名安装器、sidecar 和关键可执行文件；
- 签名证书不进入仓库和 CI 日志；
- 构建后验证签名主体、时间戳和证书有效期；
- 在干净 Windows 环境验证安装器行为。

macOS：

> 后续变更（已实施）：macOS 发行物现已使用 Developer ID Application 证书签名，并由 Apple notarization 公证、装订，updater 归档内同样携带已公证的应用。本节全部内容（含本节结尾「当前 macOS 未签名是明确的内测策略」的结论）仅保留为当时的决策记录。

- 本次内测暂不使用 Developer ID Application/Installer；
- 发行包必须记录未签名状态、构建 commit、SHA-256 和下载来源；
- 内测说明必须提供 Finder“打开”确认和“系统设置 -> 隐私与安全性 -> 仍要打开”的操作步骤；
- 在干净 macOS arm64 和 x86_64 环境验证首次启动、权限提示和 Gatekeeper 行为；
- 后续公开分发前增加 Developer ID、hardened runtime、entitlements 和 notarization。

Windows 签名和未来 macOS 签名只通过受保护 secrets 读取凭据；Windows 签名失败阻断 Windows 发行。当前 macOS 未签名是明确的内测策略，不得伪装成已签名版本。

### 4.5 自动更新

本次必须完成自动更新闭环：

- 集成 Tauri updater；
- 为 Windows 和 macOS 生成 Tauri updater 签名的更新包；
- 更新包使用 Tauri updater 的独立签名密钥；该签名机制与 Apple Developer 代码签名相互独立；
- 配置版本 manifest、更新地址和发布渠道；
- 客户端启动时检查更新，并在 Settings 提供手动检查；
- 下载前验证版本、平台、架构和更新签名；
- 更新前保留用户数据，禁止覆盖 `.env`、SQLite 和项目目录；
- 支持用户稍后安装；
- 安装失败自动回滚到旧版本；
- 更新过程可取消或在重启后继续；
- 更新完成后记录版本和结果；
- 更新地址不可由远程内容任意改变；
- 内测渠道与未来稳定渠道隔离。

首轮可以使用 GitHub Release 作为更新源，但必须使用 Tauri updater 签名的 manifest，不能以“下载最新文件”替代 updater 协议。

### 4.6 内测文档与反馈闭环

内测说明必须包含：

- 支持的 Windows/macOS 版本和 CPU 架构；
- 安装、首次启动和卸载步骤；
- Windows 签名状态，以及 macOS 未签名状态和 Gatekeeper 放行步骤；
- 数据目录和日志目录；
- 模型 API Key、Tavily Key 的本地保存位置；
- 当前功能范围；
- 当前限制和已知问题；
- 数据备份和重建方式；
- 反馈模板和日志收集方式；
- 不应上传 `.env`、API Key、完整 SQLite 或敏感项目文件。

## 5. 数据库迁移和升级策略

本次必须完成正式 SQLite migration 机制，不能再要求用户通过删除数据目录解决版本升级：

- 为 Foundation SQLite 和 LangGraph SQLite 分别建立 schema version；
- 启动时按版本顺序执行幂等迁移；
- 迁移前自动备份数据库和必要元数据；
- 迁移在事务中执行，失败自动回滚；
- 迁移失败时保留备份并阻止 Runtime 使用不一致 schema；
- 在 UI 和日志中显示可诊断错误，不静默重建或删除用户数据；
- 迁移不修改用户项目源目录；
- 支持从当前开发基线升级到内测版；
- 明确不支持的远古 schema 要给出备份、导出和恢复指引；
- 为未来版本保留可扩展 migration runner。

### 5.1 自动升级测试矩阵

必须在干净环境和已有用户数据环境覆盖：

| 场景 | 验证内容 |
|---|---|
| 全新安装 | 创建正确 schema、默认配置和空数据目录 |
| 当前开发基线 → 内测版 | 数据、会话、消息、Run、Approval、Skill/MCP 配置完整保留 |
| 内测版 → 下一 patch 版本 | migration 执行一次且可重复启动 |
| 中断迁移 | 进程被终止后重启，使用备份恢复或继续，不产生半迁移状态 |
| 迁移失败 | 原数据库保留、自动回滚、用户可诊断 |
| 应用更新失败 | 旧应用仍可启动，用户数据不损坏 |
| 降级启动 | 明确拒绝不兼容降级，不覆盖新 schema |
| 多平台 | Windows、macOS arm64、macOS x86_64 行为一致 |
| 用户配置和资源 | `.env`、SQLite、Skill、MCP、项目目录均不被更新器覆盖 |

## 6. 构建与发布流水线

建议使用 GitHub Actions 或等价 CI：

```text
push tag v0.2.1
  ├── windows-latest
  │     ├── build Python sidecar
  │     ├── build Tauri NSIS/MSI
  │     └── install/start/smoke
  ├── macos-14 arm64
  │     ├── build arm64 sidecar
  │     ├── build Tauri dmg
  │     └── install/start/smoke
  └── macos-15-intel x86_64
        ├── build x86_64 sidecar
        ├── build Tauri dmg
        └── install/start/smoke
```

每个平台输出：

- 安装包；
- 构建 commit；
- 版本；
- 目标平台和架构；
- sidecar 版本；
- SHA-256；
- smoke 结果。

## 7. 明确不纳入首次内测

- 多租户和云端 Runtime；
- Agent Profile/Subagent；
- coding-workspace；
- 远程 workspace；
- 完整市场；
- 对所有远古开发版本的无限兼容迁移。

## 8. 第一阶段完成定义（已达成）

只有满足以下条件，才可以宣布跨平台内测版发布：

- Windows x86_64 有可安装发行物；
- macOS arm64 和 x86_64 均有可运行发行物；
- 用户不需要安装 Python、Node.js 或 Rust；
- Tauri 能启动并管理 Python Runtime sidecar；
- Windows 安装器已签名；macOS 内测包明确标注未签名并提供 Gatekeeper 放行说明；
- 自动更新可发现、下载、验证、安装和失败回滚；
- 当前开发基线可自动迁移到内测版；
- 迁移中断和失败不会损坏用户数据；
- Runtime、前端、数据目录和日志目录均能正常工作；
- 关键 M2/M3/M4 功能通过跨平台 smoke；
- 安装、启动、关闭和卸载无残留进程；
- 版本、CHANGELOG、发行说明和校验值齐全；
- 数据库 migration runner、备份、回滚和升级测试齐全；
- 发行 commit 干净并已创建 annotated tag；
- 内测用户有明确的反馈和日志提交路径。

完成上述闭环后，再进入 M5 Agent Profile/Subagent 实现。
