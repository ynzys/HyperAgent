# macOS 自托管 Runner 构建方案

## 目标

将 macOS Intel 桌面版本的构建任务放到自有 Intel Mac 上执行，以减少 GitHub 托管 macOS Runner 使用量。Apple Silicon 版本继续使用 GitHub 托管 ARM Runner，因为 Intel Mac 不能生成 ARM ClamAV 与 PyInstaller sidecar。GitHub Actions 仍负责接收标签、调度工作流和传递构建产物。OSS 发布继续由 GitHub 托管的 Ubuntu Runner 执行。

Intel 发布入口指向自托管 Runner 标签 `self-hosted-macos`；Apple Silicon 发布入口使用 GitHub 托管 ARM 标签 `macos-15`。本机 Intel Runner 已注册并在线；正式发布前仍需完成 workflow_dispatch 验证。

## 工作流

```mermaid
flowchart TD
    A[推送 macOS 架构版本标签] --> B[GitHub Actions 调度]
    B --> C{发布目标}
    C -->|Intel| D[自托管 Intel Mac Runner]
    C -->|Apple Silicon| E[GitHub 托管 ARM Runner]
    D --> F[检出代码、安装依赖并构建 Intel 目标]
    E --> F2[检出代码、安装依赖并构建 ARM 目标]
    F --> G[Developer ID 签名、公证与验证]
    F2 --> G
    G --> H[上传构建产物到 GitHub Actions Artifact]
    H --> I[GitHub Ubuntu 发布 Runner]
    I --> J[下载构建产物并生成更新清单]
    J --> K[上传安装包与更新清单到 OSS]
    J --> L[创建 GitHub Release]

    S[Apple 签名、公证和 Tauri 更新签名 Secrets] -. 构建 job 使用 .-> D
    S -. 构建 job 使用 .-> E
    T[OSS 上传凭据] -. 发布 job 使用 .-> I

    V[手动运行 mode=validate] --> B
    G -. 验证模式结束，不发布 .-> W[完成]
```

Intel 与 Apple Silicon 仍使用各自的发布入口和标签。Intel Mac Runner 仅构建 Intel 目标；Apple Silicon 构建由 GitHub 托管 ARM Runner 执行。不能把 Intel Runner 当成 Apple Silicon 交叉编译机：ClamAV 预处理明确要求 Runner 与目标架构相同，PyInstaller 生成的 sidecar 也依赖运行时宿主架构。

## Runner 配置

1. 在 GitHub 仓库 `Settings > Actions > Runners > New self-hosted runner` 选择 macOS x64，按页面生成的短时注册令牌安装并注册 Runner；令牌不要写入仓库、脚本或日志。
2. 注册到 HyperAgent 仓库（不要注册为可访问多个仓库的组织级 Runner），并添加自定义标签 `self-hosted-macos`。
3. 推荐以专用低权限 macOS 用户安装 Runner 服务。本机按用户确认使用当前账户运行，因此仓库工作流可访问该账户权限范围内的文件和网络；只运行可信代码。构建期间保持机器开机、联网并登录该账户。
4. 在仓库 Runner 页面确认状态为 Online 且标签包含 `self-hosted-macos`。共用流程的正式发布 job 仍使用 `ubuntu-latest`。
5. 只对 Intel 工作流运行 `mode=validate`，确认 build job 落到这台 Intel Mac，签名、公证、sidecar 和 updater 检查通过，且 publish job 被跳过。Apple Silicon 验证由 `macos-15` 托管 ARM Runner 执行。

Runner 是连接 GitHub Actions 的执行代理。GitHub 仍然提供工作流调度、job 状态和 artifact 传递。自托管 Runner 会执行仓库中的工作流代码，并能使用该 job 获得的签名密钥；只应处理可信仓库和可信分支的任务，限制 Runner 的仓库访问范围，不要让不受信任的 PR 工作流使用该 Runner，并保持系统更新。

## 凭据与签名

不需要在每次发布时手动输入密钥。工作流从 GitHub Actions Secrets 读取现有凭据，并按 job 提供给 Runner。

macOS 构建 job 使用以下凭据完成签名和更新包处理：

- `APPLE_CERTIFICATE` 与 `APPLE_CERTIFICATE_PASSWORD` 用于 Developer ID 签名。
- `APPLE_API_KEY_ID`、`APPLE_API_ISSUER` 与 `APPLE_API_KEY_P8` 用于 Apple 公证。
- `TAURI_SIGNING_PRIVATE_KEY` 与 `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` 用于 Tauri 更新包签名。

OSS 发布 job 使用 `OSS_ACCESS_KEY_ID`、`OSS_ACCESS_KEY_SECRET` 及现有 OSS endpoint、region、bucket 配置。OSS 凭据只在发布 job 使用，不需放到 Intel Mac Runner 上。

已有 Secrets 应保持原值和用途。尤其不要随 Runner 迁移而更换 `TAURI_SIGNING_PRIVATE_KEY`，否则已安装客户端内置的公钥将无法验证新更新包的签名。

## 验证与迁移步骤

1. 在 GitHub 仓库注册 Intel Mac Runner 并添加 `self-hosted-macos` 标签，确认 Runner 在线。
2. 手动运行 Intel 工作流的 `mode=validate`；确认任务在本机执行并通过签名、公证、Gatekeeper、sidecar 冒烟和 updater 签名检查。
3. 手动运行 Apple Silicon 工作流的 `mode=validate`；确认任务使用 GitHub 托管 ARM Runner 并通过相同检查。
4. 确认验证模式只上传 GitHub Actions Artifact，不创建 Release、不上传 OSS、不更新线上清单。
5. 两种架构验证通过后，正式发布仍按 `docs/VERSIONING.md` 的版本规则推送目标标签。标签 push 会触发对应架构构建与发布，publish job 自动将产物和更新清单上传到 OSS 并创建 GitHub Release。

验证模式仍使用 Apple 和 Tauri 签名凭据，但不会执行正式发布 job。每个架构的正式标签独立触发各自构建。发布前后的版本顺序规则、更新通道和标签名称保持现状。

## 更新兼容性

更换构建机器不会自动改变客户端更新协议。保持以下内容一致，已安装客户端就继续通过原有清单发现对应架构的更新：

- Tauri 更新签名私钥及其密码。
- Intel 与 Apple Silicon 的目标三元组、更新通道和清单路径。
- 版本号规则、OSS 前缀、发布目录和更新清单 URL。
- 更新包文件名、清单内容和签名验证流程。

macOS Developer ID 签名和 Apple 公证用于安装包的系统信任校验。Tauri 更新签名用于应用内更新包校验，两者用途不同。

## 手动操作与日常维护

首次配置需要手动在 Mac 安装并注册 Runner、添加 `self-hosted-macos` 标签，然后分别运行两个验证工作流。之后每次正式发布仍按现有流程更新版本并推送目标标签，工作流会自动构建、签名、公证和发布。

后续在 macOS、Xcode 或构建依赖升级后需要重新运行验证。证书或 Apple API 密钥轮换时更新 GitHub Secrets。Runner 作为当前用户的 LaunchAgent，在该用户登录后启动；若 Runner 离线，检查登录状态、Runner 服务和网络连接。

Intel 构建使用自托管 Runner；Apple Silicon 构建仍消耗 GitHub 托管 macOS ARM Runner 时间。两个目标的 Ubuntu 发布 job 也会消耗少量 GitHub 托管 Runner 时间，并继续负责 OSS 上传和 GitHub Release 创建。

## 相关工作流

- [Apple Silicon 发布入口](../.github/workflows/macos-apple-silicon-release.yml)
- [Intel 发布入口](../.github/workflows/macos-intel-release.yml)
- [共用构建与发布流程](../.github/workflows/desktop-platform-release.yml)
- [桌面三目标独立发布方案](桌面macOS独立发布方案.md)
- [版本与发布规则](VERSIONING.md)
