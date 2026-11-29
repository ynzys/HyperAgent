# 桌面三目标独立发布方案

桌面发布拆分为三个独立目标，日常测试可以只运行 macOS Intel 构建。各目标独立构建和发布，官网现有稳定链接保持不变。

## 发布入口

| 目标 | 工作流 | 正式发布标签 | 手动验证 |
|------|--------|--------------|----------|
| Windows x64 | `release.yml` | `vX.Y.Z` | `release.yml`，`mode=validate` |
| macOS Apple Silicon | `macos-apple-silicon-release.yml` | `macos-aarch64-vX.Y.Z` | 对应工作流，`mode=validate` |
| macOS Intel | `macos-intel-release.yml` | `macos-x86_64-vX.Y.Z` | 对应工作流，`mode=validate` |

三个入口调用共用的 `desktop-platform-release.yml`。验证模式只构建和核验所选目标，不发布、不写入 OSS、不改变版本标签。正式发布只由目标标签的 push 触发。

macOS 正式标签必须指向对应 Windows 版本标签的同一提交。Windows 创建规范版本 GitHub Release，macOS 发布向同一个 `vX.Y.Z` Release 补充自己的架构产物。`macos-aarch64-vX.Y.Z` 和 `macos-x86_64-vX.Y.Z` 只选择构建目标，不创建独立公开 Release。

## 版本规则

维护 Windows、Apple Silicon、Intel 三个目标各自最新成功发布版本。新发布目标落后于另外目标时，版本追到目前最高版本；目标与最高版本持平或领先时，在最高版本上增加 PATCH。规则对三个目标完全对称。

例如 Windows 为 `0.2.97`、Apple Silicon 为 `0.2.96`、Intel 为 `0.2.95`：发布 Windows 使用 `0.2.98`；发布 Apple Silicon 或 Intel 使用 `0.2.97`。如果 Windows 随后发布 `0.2.98`，两个 macOS 目标的后续发布都追到 `0.2.98`。版本校验读取各目标最新更新清单，并拒绝不符合序列的正式标签。

版本相同的目标必须由同一源代码提交构建。macOS 标签需要指向其规范 Windows `vX.Y.Z` 标签的 commit，保证相同产品版本对应一致代码。

## 更新清单与客户端兼容

每个目标在稳定公开目录维护自己的 Tauri 更新清单：

- `latest-windows-x86_64.json`
- `latest-darwin-aarch64.json`
- `latest-darwin-x86_64.json`

新构建的客户端按目标配置对应清单 URL。各清单只含该目标的平台键，顶层版本与实际二进制版本一致。对应更新包和 `.sig` 上传至 `hydroagent/releases/vX.Y.Z/`。

已安装的旧客户端仍访问 `latest.json`。兼容清单只合并当前最高版本对应的目标条目。例如 Windows 为 `0.2.98`、Intel 为 `0.2.97` 时，旧清单顶层为 `0.2.98`，只包含 Windows 更新项。较低版本目标不会误拿高版本清单中的旧包；新客户端通过平台专属清单独立更新。

OSS 保留策略必须额外保留三个目标清单所引用的版本目录，即使慢速目标的版本已不在最近三个版本内。

## 官网下载页

以下稳定 URL 保持原样：

- `https://hdupdate.myseek.fun/hydroagent/website/desktop/index.html`
- `https://hdupdate.myseek.fun/hydroagent/website/desktop/windows-download.html`
- `https://hdupdate.myseek.fun/hydroagent/website/desktop/macos-download.html`

Windows、Apple Silicon 或 Intel 工作流成功发布后，官网刷新工作流读取各目标清单并更新上述稳定页面。页面根据目标分别显示最新版本和实际存在的安装包。静态官网包使用相同的下载页生成器。

## 发布完整性

- 普通提交和 PR 不启动 macOS runner。
- Windows 标签只构建、签名、发布 Windows x64。
- Apple Silicon 标签只启动 `macos-15`，Intel 标签只启动 `macos-15-intel`。
- Intel 日常验证只运行 Intel 入口的 `workflow_dispatch` 验证模式。
- macOS 必须完成 Developer ID 签名、公证和 Gatekeeper 检查后才发布。
- 发布前校验标签版本规则；macOS 发布还校验规范 Windows Release 已存在且源提交一致。
- 更新清单与平台文件名、下载 URL、签名和架构一致。
- 同版本各目标 GitHub Release 资产和 OSS 目录合并保存，不能覆盖其他目标文件。
- 官网各稳定页面在任一目标发布后刷新，历史页面不展示尚未发布的安装包。
- 旧客户端 `latest.json` 仅在三个目标版本收敛后更新。

## 涉及文件

- [Windows 发布入口](../.github/workflows/release.yml)
- [macOS Apple Silicon 发布入口](../.github/workflows/macos-apple-silicon-release.yml)
- [macOS Intel 发布入口](../.github/workflows/macos-intel-release.yml)
- [共用平台构建流程](../.github/workflows/desktop-platform-release.yml)
- [官网稳定下载页刷新](../.github/workflows/website-desktop-pages.yml)
- [Tauri 发布配置](../scripts/prepare-tauri-release-config.py)
- [平台更新清单生成](../scripts/make-update-manifest.py)
- [版本顺序校验](../scripts/validate-desktop-release-version.py)
- [更新清单合并](../scripts/merge-update-manifests.py)
- [发布清单收集](../scripts/collect-release-manifests.py)
- [下载页生成](../scripts/make-download-page.py)
