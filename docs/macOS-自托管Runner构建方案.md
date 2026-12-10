# macOS 自托管 Runner 构建方案

## 目标

将 macOS 桌面版本的构建任务从 GitHub 托管的 macOS Runner 迁移到一台自有 Intel Mac 上执行，以减少 GitHub macOS Runner 使用量。GitHub Actions 仍负责接收标签、调度工作流和传递构建产物。OSS 发布继续由 GitHub 托管的 Ubuntu Runner 执行。

Apple Silicon 与 Intel 发布入口统一指向自托管 Runner 标签 `self-hosted-macos`。本次提交包含该工作流切换；Mac Runner 尚未注册，也未完成构建验证。

## 工作流

```mermaid
flowchart TD
    A[推送 macOS 架构版本标签] --> B[GitHub Actions 调度]
    B --> C[自托管 Intel Mac Runner]
    C --> D[检出代码并安装依赖]
    D --> E[构建标签对应的目标架构]
    E --> F[Developer ID 签名与 Apple 公证]
    F --> G[验证签名、公证票据与 Gatekeeper]
    G --> H[上传构建产物到 GitHub Actions Artifact]
    H --> I[GitHub Ubuntu 发布 Runner]
    I --> J[下载构建产物并生成更新清单]
    J --> K[上传安装包与更新清单到 OSS]
    J --> L[创建 GitHub Release]

    S[Apple 签名、公证和 Tauri 更新签名 Secrets] -. 构建 job 使用 .-> C
    T[OSS 上传凭据] -. 发布 job 使用 .-> I

    V[手动运行 mode=validate] --> B
    G -. 验证模式结束，不发布 .-> W[完成]
```

Intel 与 Apple Silicon 仍使用各自的发布入口和标签。一个 Runner 实例默认一次执行一个 job，因此同一天触发两个架构构建时通常会排队依次执行。Intel Mac 编译 Apple Silicon 目标属于交叉编译，需要先用验证工作流确认 Rust、Tauri、原生依赖和 sidecar 均能正确产出目标架构。

## Runner 配置

1. 在 Intel Mac 安装 GitHub Actions Runner，并注册到 HyperAgent 仓库或专用 Runner Group。
2. 注册 Runner 时添加自定义标签 `self-hosted-macos`。Apple Silicon 与 Intel 两个发布入口都使用该标签，因此同一台 Intel Mac 可接收两个架构的构建任务。
3. 将 Runner 安装为系统服务，使其在 Mac 重启后自动连接 GitHub。构建期间需要保持机器开机、联网并避免睡眠。
4. 在 GitHub 仓库 Runner 页面确认该 Runner 在线且包含 `self-hosted-macos` 标签。共用流程 `desktop-platform-release.yml` 的发布 job 继续使用 `ubuntu-latest`。
5. 分别手动运行 Apple Silicon 和 Intel 工作流的 `mode=validate`，确认构建 job 落在 Intel Mac，发布 job 不执行。

Runner 是连接 GitHub Actions 的执行代理。GitHub 仍然提供工作流调度、job 状态和 artifact 传递。自托管 Runner 会执行仓库中的工作流代码，因此只应处理可信仓库和可信分支的任务，限制 Runner 的仓库访问范围，并保持系统更新。

## 凭据与签名

不需要在每次发布时手动输入密钥。工作流从 GitHub Actions Secrets 读取现有凭据，并按 job 提供给 Runner。

macOS 构建 job 使用以下凭据完成签名和更新包处理：

- `APPLE_CERTIFICATE` 与 `APPLE_CERTIFICATE_PASSWORD` 用于 Developer ID 签名。
- `APPLE_API_KEY_ID`、`APPLE_API_ISSUER` 与 `APPLE_API_KEY_P8` 用于 Apple 公证。
- `TAURI_SIGNING_PRIVATE_KEY` 与 `TAURI_SIGNING_PRIVATE_KEY_PASSWORD` 用于 Tauri 更新包签名。

OSS 发布 job 使用 `OSS_ACCESS_KEY_ID`、`OSS_ACCESS_KEY_SECRET` 及现有 OSS endpoint、region、bucket 配置。OSS 凭据只在发布 job 使用，不需放到 Intel Mac Runner 上。

已有 Secrets 应保持原值和用途。尤其不要随 Runner 迁移而更换 `TAURI_SIGNING_PRIVATE_KEY`，否则已安装客户端内置的公钥将无法验证新更新包的签名。

## 验证与迁移步骤

1. 在 GitHub 仓库注册 Runner 并添加 `self-hosted-macos` 标签，确认 Runner 在线。
2. 手动运行 Apple Silicon 和 Intel 工作流的 `mode=validate`。
3. 检查构建是否落在 Intel Mac，Apple Silicon 目标是否成功交叉编译，并确认签名、公证、Gatekeeper、sidecar 冒烟和更新包签名验证通过。
4. 确认验证模式只上传 GitHub Actions Artifact，不创建 Release、不上传 OSS、不更新线上清单。
5. 验证通过后，正式发布仍按 `docs/VERSIONING.md` 的版本规则推送目标标签。标签 push 会触发构建与发布，发布 job 自动将产物和更新清单上传到 OSS 并创建 GitHub Release。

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

后续在 macOS、Xcode 或构建依赖升级后需要重新运行验证。证书或 Apple API 密钥轮换时更新 GitHub Secrets。若 Runner 离线或 Mac 重启后没有自动恢复，检查 Runner 服务和网络连接。

自托管只替换 macOS 构建执行机器。GitHub Ubuntu 发布 job 仍会消耗少量 GitHub 托管 Runner 时间，并继续负责 OSS 上传和 GitHub Release 创建。

## 相关工作流

- [Apple Silicon 发布入口](../.github/workflows/macos-apple-silicon-release.yml)
- [Intel 发布入口](../.github/workflows/macos-intel-release.yml)
- [共用构建与发布流程](../.github/workflows/desktop-platform-release.yml)
- [桌面三目标独立发布方案](桌面macOS独立发布方案.md)
- [版本与发布规则](VERSIONING.md)
