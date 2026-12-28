# HyperAgent 版本号规则

HyperAgent 以 `0.2.103` 作为从 HydroAgent 派生后的首个产品基线。桌面三个发布目标按目标仓库内各自最新成功发布版本推进；Android App 与 iOS App 共用移动端版本序列，Web 与官网使用独立版本通道。历史发布记录保留其原仓库和产品身份。

## 当前基线

2026-12-28 发布计划使用源码版本 `0.2.130`，同一提交对应 Windows `v0.2.128`、Apple Silicon `macos-aarch64-v0.2.127`、Intel `macos-x86_64-v0.2.127` 和 Web `web-v0.2.130`。本批更新包括工作区粘贴文件、分 Agent 用量统计、模型输出上限和行业情报助手联网配置。各平台的成功状态以标签触发的工作流和发布产物核验结果为准。

The release entries below record the source HydroAgent history. They are not HyperAgent releases. The new HyperAgent repository starts from source version `0.2.103` and validates its own per-target version sequence. If its updater channel is empty, the first desktop release starts at `0.2.104` or later, based on that source version.

- Windows `v0.2.119` 指向发布提交 `54111d82a81382729416cd7fdb351d512e330edb`。CI run [#48551228117](https://github.com/ynzys/HyperAgent/actions/runs/48551228117) 由 tag push 触发并成功；改用 GitHub 托管 Runner 构建，签名更新包、GitHub Release、OSS 更新清单与安装包均已核验。安装包大小为 `140532016` bytes，SHA-256 为 `d11425d555cd9b36cd5169fd44171d27ccc91d0070291a2573e8234e99a8179f`。[Windows Release](https://github.com/ynzys/HyperAgent/releases/tag/v0.2.119)
- Windows `v0.2.125` 指向发布提交 `dcd42047107f0ecba47aed1f11adf1bc1c3d97aa`。CI run [#50803916124](https://github.com/ynzys/HyperAgent/actions/runs/50803916124) 由 tag push 触发并成功；Windows x86_64 安装包、签名更新清单、GitHub Release 和 OSS 更新入口均已核验。安装包大小为 `144222259` bytes。[Windows Release](https://github.com/ynzys/HyperAgent/releases/tag/v0.2.125)
- Windows `v0.2.123` 指向发布提交 `26df5fc1aef34b5bf2ada691ae13ab95f8143f40`。CI run [#50745437202](https://github.com/ynzys/HyperAgent/actions/runs/50745437202) 由 tag push 触发并成功；x86_64 安装包、Tauri updater 签名清单、GitHub Release 与 OSS 更新清单均已核验。安装包大小为 `144161034` bytes，SHA-256 为 `6815f1f760814b13a9742cd6a5e2d2a3ed246a0204baff22aa7d3d3783770bb9`。[Windows Release](https://github.com/ynzys/HyperAgent/releases/tag/v0.2.123)
- Windows `v0.2.122` 指向发布提交 `3a550bc1173dfa3e8c038369702183c3bf364dcb`。CI run [#50101076093](https://github.com/ynzys/HyperAgent/actions/runs/50101076093) 由 tag push 触发并成功；Windows x86_64 安装包、Tauri updater 签名清单、GitHub Release 与 OSS 更新清单均已核验。安装包大小为 `143927727` bytes，SHA-256 为 `d838e0535539f7a55adf0b30e64fff4a7fedc345634849fda5bd5fa1b7d6b00b`。[Windows Release](https://github.com/ynzys/HyperAgent/releases/tag/v0.2.122)
- Windows `v0.2.121` 的 CI 在 `npm ci` 阶段因 `package-lock.json` 缺少依赖条目而失败，未生成发布产物。该标签已占用，修复锁文件后使用 `v0.2.122` 发布。
- Windows `v0.2.118` 在发布版本序列校验处失败：读取 OSS 更新清单失败时把源码版本当作已发布版本，`0.2.118` 因此被判定为过旧，未生成产物。标签已占用，正式发布改用 `0.2.119`；校验脚本已改为传输重试，并在端点完全不可达时按源码版本放行、仍拒绝低于源码版本的标签。
- Windows `v0.2.117` 在自托管 Runner 的 Python 环境准备处失败：该步骤无条件执行 Homebrew 分支，Windows Runner 没有 brew。标签已占用，正式发布改用 `0.2.119`。
- Web `web-v0.2.117` 指向提交 `34ba34fb6f8cf7306f0a8d71a15d526de3e67113`。CI run [#48542370008](https://github.com/ynzys/HyperAgent/actions/runs/48542370008) 由 tag push 触发并成功，前后端测试、Linux x86_64/aarch64 打包与冒烟、GitHub Release 和 OSS 上传均通过。x86_64 包 SHA-256 为 `1dad9c597af526e00a5bd160d7b8c59a63a05d23bd7b7e47403a31b9c22a4c81`，aarch64 包 SHA-256 为 `1c0e58b501af9858bfcd76e769339243058c2a730b58ab790e22cdbe4342ff4f`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/web-v0.2.117) · [OSS 下载页](https://hdupdate.myseek.fun/hyperagent/web/download.html)
- Web `web-v0.2.125` 指向发布提交 `ccda708d1bc8777b25166472713583fc7a6c687f`。CI run [#50799705704](https://github.com/ynzys/HyperAgent/actions/runs/50799705704) 由 tag push 触发并成功；前后端测试、Linux x86_64/aarch64 打包与冒烟、GitHub Release 和 OSS 上传均通过。x86_64 包 SHA-256 为 `5492d65e09174cfcbd2bd93c8d465644848981a82837af095cd946c339e3b18a`，aarch64 包 SHA-256 为 `ed7e593817992b1fa99757e191269491d68ab2aa16b6dcbfc87042ea6372da39`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/web-v0.2.125) · [OSS 下载页](https://hdupdate.myseek.fun/hyperagent/web/download.html)
- Web `web-v0.2.127` 指向发布提交 `65acff4877add30a7427aba7bb024e224093a31b`。CI run [#51367379470](https://github.com/ynzys/HyperAgent/actions/runs/51367379470) 由 tag push 触发并成功；前后端测试、两种 Linux 原生包、Docker amd64/arm64 离线包与跨版本迁移检查、GitHub Release 和 OSS 上传均通过。四个离线包分别为：Linux x86_64 `aca19548466e51b5ff5ae6168649b90bdd92c124c1eeac7ebba4927b07302ad4`（`17054222` bytes）、Linux aarch64 `9801fec58b030d5f416c78a6b83e0457011faa6ca37b4c950f859de48037998b`（`17055864` bytes）、Docker amd64 `db851b003bfdd65653bf509e3e307ef85e8bb12b1ce1d0e67d2a277d42017ba4`（`447529863` bytes）、Docker arm64 `ef95da39ec5c2798ce641bc0a67edf9e00728d8e8c68afced5d271882aa12933`（`430453319` bytes）。GitHub Release 资产摘要与 OSS `latest.json` 一致，OSS 索引与 Release 索引逐字节一致，四个 OSS 包均可访问且长度匹配，两种 Linux 原生包下载后 SHA-256 复算一致；公开下载页已列出四个平台包。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/web-v0.2.127) · [OSS 下载页](https://hdupdate.myseek.fun/hyperagent/web/download.html) · [OSS latest.json](https://hdupdate.myseek.fun/hyperagent/web/latest.json)
- Web `web-v0.2.124` 指向发布提交 `d40fd4646a71b77c933e4aee590540f646f7fe49`。CI run [#50748705088](https://github.com/ynzys/HyperAgent/actions/runs/50748705088) 由 tag push 触发并成功；前后端测试、Linux x86_64/aarch64 打包与冒烟、GitHub Release 和 OSS 上传均通过。x86_64 包 SHA-256 为 `5d3fefd9008b13949c27191824b8b1fccc265e98404b7ac8a8034d8d45450d79`，aarch64 包 SHA-256 为 `ca484dda9305b944fc43c2f03c6b9e5489fb233b28d45e21a51d5cba30337717`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/web-v0.2.124) · [OSS 下载页](https://hdupdate.myseek.fun/hyperagent/web/download.html)
- Android `android-v0.2.112` 指向发布提交 `26df5fc1aef34b5bf2ada691ae13ab95f8143f40`。CI run [#50745467961](https://github.com/ynzys/HyperAgent/actions/runs/50745467961) 由 tag push 触发并成功；签名 APK、GitHub Release 与 OSS 下载清单均已核验，`versionCode` 为 `20112`。APK SHA-256：`9fb2edab71d6396d077e4e6c5d01aae21c6e278093ff141cafea7ee693ad686c`，大小 `11764704` bytes。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/android-v0.2.112) · [Android 下载页](https://hdupdate.myseek.fun/hyperagent/app/android/download.html)
- Android `android-v0.2.108` 指向提交 `34ba34fb6f8cf7306f0a8d71a15d526de3e67113`。CI run [#48542381073](https://github.com/ynzys/HyperAgent/actions/runs/48542381073) 由 tag push 触发并成功；签名 APK、GitHub Release 与 OSS 下载清单均已核验，`versionCode` 为 `20108`。APK SHA-256：`d32523c9fd0ab78a02e8c87d457309acdba77459db1d21624a9f04d4fb5cf658`，大小 `8897421` bytes。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/android-v0.2.108) · [Android 下载页](https://hdupdate.myseek.fun/hyperagent/app/android/download.html)
- iOS `ios-v0.2.108` 指向提交 `34ba34fb6f8cf7306f0a8d71a15d526de3e67113`，标签已推送但尚未发布成功：`macos-26` arm64 Runner 容量不足，首次排队被取消；重跑在构建阶段被取消，未生成 IPA，也未上传 TestFlight 或创建 Release。

- Windows `v0.2.113` 指向发布提交 `aaa73aaa1227c94a8c2351163ea76deed91d273b`。Windows CI [#48100424199](https://github.com/ynzys/HyperAgent/actions/runs/48100424199)、Apple Silicon CI [#48102344041](https://github.com/ynzys/HyperAgent/actions/runs/48102344041) 和 Intel CI [#48102352689](https://github.com/ynzys/HyperAgent/actions/runs/48102352689) 均由对应 tag push 触发并成功，三个平台产物都使用匹配的 updater 公钥签名。版本修正 updater 公钥不匹配并显示下载暂存错误详情。[Windows Release](https://github.com/ynzys/HyperAgent/releases/tag/v0.2.113) · [Apple Silicon Release](https://github.com/ynzys/HyperAgent/releases/tag/macos-aarch64-v0.2.113) · [Intel Release](https://github.com/ynzys/HyperAgent/releases/tag/macos-x86_64-v0.2.113)
- Windows `v0.2.114` 指向发布提交 `f1bb4950676a152584e9e8753661b86ec1a8b24e`。CI run [#48219770136](https://github.com/ynzys/HyperAgent/actions/runs/48219770136) 由 tag push 触发并成功；GitHub Release、Windows x86_64 安装包、签名更新清单及 OSS 更新入口均已发布。此版本仅递增版本号，供 `0.2.113` 验证应用内更新签名校验、暂存和重启安装流程。已核对 manifest 签名 key ID 与客户端内置公钥一致。安装包 SHA-256：`45a2965279b39e1f5988ab6af5bb2202f18c4877483beaf13c2e8edd5b626066`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/v0.2.114)
- Apple Silicon `macos-aarch64-v0.2.114` 指向同一发布提交 `f1bb4950676a152584e9e8753661b86ec1a8b24e`。CI run [#48225209642](https://github.com/ynzys/HyperAgent/actions/runs/48225209642) 由 tag push 触发并成功；Developer ID 签名、公证与 staple、Gatekeeper 验证、updater 归档签名校验、GitHub Release 和 OSS manifest 上传均通过。已核对 manifest 签名 key ID 与内置公钥一致。DMG SHA-256：`06e6039c1e76e38657cf6c11b446c030b7854dc3c43f0ac024d178d0d989a1aa`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/macos-aarch64-v0.2.114)
- Intel `macos-x86_64-v0.2.114` 指向同一发布提交 `f1bb4950676a152584e9e8753661b86ec1a8b24e`。CI run [#48233791474](https://github.com/ynzys/HyperAgent/actions/runs/48233791474) 由 tag push 触发并成功；Developer ID 签名、公证与 staple、Gatekeeper 验证、updater 归档签名校验、GitHub Release 和 OSS manifest 上传均通过。已核对 manifest 签名 key ID 与内置公钥一致。DMG SHA-256：`9834924a0d2b439f18a5eeb2bfec88028b9edf05ccb9f2b8a2b829fdc3e274b7`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/macos-x86_64-v0.2.114)
- Windows `v0.2.112` 指向发布提交 `d3d85c28bb955898f2d1d4a4a194248dd788bcbb`。CI run [#48083559613](https://github.com/ynzys/HyperAgent/actions/runs/48083559613) 由 tag push 触发并成功；GitHub Release 与 Windows x86_64 安装包、签名更新清单及 OSS 更新入口均已发布。此版本仅递增版本号，供 `0.2.111` 验证应用内更新流程。安装包 SHA-256：`8e76d6fba59a66542505b187ba97c11965b03c4870c63b167eed7ea66b585df9`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/v0.2.112)
- Windows `v0.2.111` 指向发布提交 `c71483813180db4e9eb01346b9aaf5f80411a9aa`。CI run [#48077045972](https://github.com/ynzys/HyperAgent/actions/runs/48077045972) 由 tag push 触发并成功；GitHub Release 与 Windows x86_64 安装包、签名更新清单及 OSS 更新入口均已发布。安装包 SHA-256：`4fd9b425b821ebc8853781762c0d54f9e864f76f7cc1fbefbf8340c28773f993`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/v0.2.111)
- HyperAgent macOS Apple Silicon `macos-aarch64-v0.2.106` 指向发布提交 `37e866e27477e8ed8ed433ea0e9b27653d01582c`。CI run [#47242246483](https://github.com/ynzys/HyperAgent/actions/runs/47242246483) 由 tag push 触发并成功，Developer ID 签名、公证票据、Gatekeeper 检查、sidecar `/health` 冒烟、updater manifest 校验和 Aliyun OSS 上传均通过。DMG SHA-256：`98f5806bcab56cecf39913eac6d4d48fe9e51d71dccea0c0b767bb67be79f280`；updater 归档 SHA-256：`8d755011b5608847ec35ee56c0087eaa010aeb3951c40bccb518b80e8752bf58`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/macos-aarch64-v0.2.106) · [Apple Silicon OSS manifest](https://hdupdate.myseek.fun/hyperagent/latest-darwin-aarch64.json) · [稳定下载页刷新 CI #47244057919](https://github.com/ynzys/HyperAgent/actions/runs/47244057919)
- Windows `v0.2.110`：用于从 `0.2.109` 验证已下载更新的再次安装行为。CI run [#48065539925](https://github.com/ynzys/HyperAgent/actions/runs/48065539925) 由 tag push 触发并成功，GitHub Release 为 [v0.2.110](https://github.com/ynzys/HyperAgent/releases/tag/v0.2.110)。
- Windows `v0.2.109` 指向提交 `008d0d95dc6407dad939545ede46fd31a974a4b7`。CI run [#48041543301](https://github.com/ynzys/HyperAgent/actions/runs/48041543301) 由 tag push 触发并成功；Windows x86_64 安装包、签名更新清单及 OSS 更新入口均已发布。修复已下载更新再次点击“安装更新”时重复下载的问题，并将可用版本提示改为“发现新版本”。安装包 SHA-256：`db7c05851fec8c299ab84fc004b164550330f6e69d19e800e7864e71359c4940`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/v0.2.109)
- Windows `v0.2.108` 指向提交 `f3d09ac759bef4cafc1c71278479b0b54b6434d7`。CI run [#48034283068](https://github.com/ynzys/HyperAgent/actions/runs/48034283068) 由 `v0.2.108` tag push 触发并成功；Windows x86_64 NSIS 安装包、签名更新清单和 OSS 下载页已发布。安装包 SHA-256：`b506494550e158e53de6e756007d92a5c65c55447d719422710778e6f27d7e5d`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/v0.2.108)

- HyperAgent `v0.2.104`、`macos-x86_64-v0.2.104`、`macos-aarch64-v0.2.104` 的构建成功，但发布 job 在生成更新清单时因下载根地址输出为空而失败，未创建 GitHub Release 或上传 OSS。三个失败标签已占用，修复发布使用 `0.2.105`。
- HyperAgent Web `web-v0.2.106` 指向提交 `05fb16105a25b1a6b9bf3811eec6db15d3998be6`。修复 Web 前端构建模式变量名。前后端测试、Linux x86_64/aarch64 构建与冒烟测试、GitHub Release 和 OSS 均已核验成功。x86_64 包 SHA-256 为 `801283fdbb1aabcaccc21bc0b3d0f707929b4d8b06e93aaf936cf684f0f9ac1a`，aarch64 包 SHA-256 为 `432b85ed942963a0955ec5577706a239771b7f0badadd3060e3c5db89ae5e22f`。[CI #46920238734](https://github.com/ynzys/HyperAgent/actions/runs/46920238734) · [GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/web-v0.2.106) · [OSS 下载页](https://hdupdate.myseek.fun/hyperagent/web/download.html) · [OSS latest.json](https://hdupdate.myseek.fun/hyperagent/web/latest.json)
- HyperAgent Web 首发 `web-v0.2.105` 指向提交 `b14f85de9cb209fc7233184dd1d05ba6116f72e5`。CI 的前后端测试、Linux x86_64/aarch64 打包与冒烟测试、GitHub Release 和 OSS 下载清单均已核验成功。两个架构产物 SHA-256 分别为 x86_64 `9bc183818e908d98243c7019a2d2f054a6e2046012cf9f2ddd0b4e53860c30bf`、aarch64 `e401357c0f2ca19168575cf152e6f046b535fe973ef208f01a25ddd7701f9d09`。[CI #46875530438](https://github.com/ynzys/HyperAgent/actions/runs/46875530438) · [GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/web-v0.2.105) · [OSS 下载页](https://hdupdate.myseek.fun/hyperagent/web/download.html) · [OSS latest.json](https://hdupdate.myseek.fun/hyperagent/web/latest.json)

- 当前已发布桌面版本：Windows `0.2.125`；Apple Silicon `0.2.119`；Intel `0.2.125`
- Intel `macos-x86_64-v0.2.125` 指向发布提交 `dcd42047107f0ecba47aed1f11adf1bc1c3d97aa`。CI run [#50808276547](https://github.com/ynzys/HyperAgent/actions/runs/50808276547) 由 tag push 触发并成功；Developer ID 签名、公证与 staple、Gatekeeper 验证、updater 归档签名校验、GitHub Release 和 OSS 更新入口均已核验。DMG 大小为 `272976969` bytes。[Intel Release](https://github.com/ynzys/HyperAgent/releases/tag/macos-x86_64-v0.2.125)
- Apple Silicon `macos-aarch64-v0.2.119` 指向提交 `dd1f3f632d3a1af1b9910305a46b3d51cbff56ef`。CI run [#48558102129](https://github.com/ynzys/HyperAgent/actions/runs/48558102129) 由 tag push 触发并成功；签名、公证、updater 清单、GitHub Release 与 OSS 更新入口均已发布。DMG SHA-256：`937cd300d9081e3346f6a5c318662b59dafa2462549df0f3ac94298c380dcbd0`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/macos-aarch64-v0.2.119)
- Intel `macos-x86_64-v0.2.119` 指向同一提交 `dd1f3f632d3a1af1b9910305a46b3d51cbff56ef`。CI run [#48561623791](https://github.com/ynzys/HyperAgent/actions/runs/48561623791) 由 tag push 触发并成功；签名、公证、updater 清单、GitHub Release 与 OSS 更新入口均已发布。DMG SHA-256：`4fc8b2f3be50483c2dd751fb6f50c29942f71a06e29b0690af586ba80c6c66f4`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/macos-x86_64-v0.2.119)
- Windows `v0.2.116` 指向发布提交 `8515884296bd3cd08786431150c6cf3c2a3b09a4`。CI run [#48340258942](https://github.com/ynzys/HyperAgent/actions/runs/48340258942) 由 tag push 触发并成功；自托管 Windows Runner 使用隔离 Python venv 构建，签名更新包、GitHub Release、OSS 更新清单与安装包均已核验。安装包大小为 `140551976` bytes，SHA-256 为 `5620930e04bc2292f75261d35187aef2e47037e31d076840dc453ada984a35aa`。[Windows Release](https://github.com/ynzys/HyperAgent/releases/tag/v0.2.116)
- Windows `0.2.108`：将主程序改名为 `hyperagent.exe`，NSIS 安装和卸载检查该名称，并清理升级遗留的 `app.exe`。
- macOS Intel `macos-x86_64-v0.2.100` 指向 `d157e64ddae7311f4a4c30d5ef73036a01e90a4d`。构建、签名、公证、OSS 更新清单与 Release 资产均成功。[Intel CI](https://github.com/ynzys/HydroAgent/actions/runs/46396956177) · [GitHub Release](https://github.com/ynzys/HydroAgent/releases/tag/macos-x86_64-v0.2.100)
- Apple Silicon 与 Intel `0.2.103` 的 DMG、updater 归档、签名、公证和架构更新清单均已发布。修复后台更新页的架构清单选择与 macOS 下载入口。官网稳定下载页已核验同时显示两个架构的 `0.2.103` 安装包。[Apple Silicon CI](https://github.com/ynzys/HydroAgent/actions/runs/46605546777) · [Intel CI](https://github.com/ynzys/HydroAgent/actions/runs/46573385882) · [官网页刷新 CI](https://github.com/ynzys/HydroAgent/actions/runs/46606798914) · [Apple Silicon Release](https://github.com/ynzys/HydroAgent/releases/tag/macos-aarch64-v0.2.103) · [Intel Release](https://github.com/ynzys/HydroAgent/releases/tag/macos-x86_64-v0.2.103) · [macOS 下载页](https://hdupdate.myseek.fun/hydroagent/website/desktop/macos-download.html)
- macOS Intel `macos-x86_64-v0.2.98` 于 2026-11-30 被版本校验拒绝，未生成产物；标签已占用，修复发布须使用下一个未占用版本。
- macOS Intel `macos-x86_64-v0.2.99` 的首次运行因 OSS 缺少 Apple Silicon 专属清单而未通过版本校验，未生成产物；标签已占用。
- HyperAgent Web `web-v0.2.115` 指向提交 `afd936406642b1f9a9b98c7049f0bc584535012f`。发布 CI [#48298645366](https://github.com/ynzys/HyperAgent/actions/runs/48298645366) 由 tag push 触发并成功，前后端测试、Linux x86_64/aarch64 打包与冒烟测试、GitHub Release 和 OSS 上传均通过。x86_64 包 SHA-256 为 `3b9862feb2005d3f2c0fba002f90e0bd4f3c56b32d70ba1d23512ba91491e41b`，aarch64 包 SHA-256 为 `c3d295c66f5172cdaacb0f2d9e8445ff923c45301af45ccd9a8c2099d6619772`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/web-v0.2.115) · [OSS 下载页](https://hdupdate.myseek.fun/hyperagent/web/download.html) · [OSS latest.json](https://hdupdate.myseek.fun/hyperagent/web/latest.json)
- Web 最新成功发布版本：`0.2.128`。`web-v0.2.123` 因前端测试缺少 Tauri 事件 mock 而失败；`web-v0.2.126` 的功能测试和两种 Linux 原生包成功，但 Docker arm64 离线包因 `clamav/clamav:stable` 没有 arm64 manifest 而失败。两个标签均保留，不能复用；`0.2.127` 改为从 ClamAV 的 amd64 数据阶段提取架构无关的签名库，最终 arm64 镜像及跨版本迁移检查已通过。
- Web `web-v0.2.128` 指向发布提交 `70e7967e651c54c1eb4b5d64b83fbecaff727b86`。CI run [#51381048383](https://github.com/ynzys/HyperAgent/actions/runs/51381048383) 由 tag push 触发并成功；前后端测试、两种 Linux 原生包、Docker amd64/arm64 离线包、两套原生迁移与回滚集成检查、GitHub Release 和 OSS 上传均通过。四个离线包分别为：Linux x86_64 `d966f550e095d4ce5498e996f25d0748bea7e89a0d3a4729995d4f6fd7c67de8`（`17056103` bytes）、Linux aarch64 `0821b75ca869bf1db7f364428a1fb23c537e11007123e2978e6809ea5711da86`（`17057498` bytes）、Docker amd64 `4085e140bf9e300a06a76ef3677c6ec522ba9ff54b70dd780a21107ec488c267`（`447525611` bytes）、Docker arm64 `d34651f1533e9164de5f87f90fee10e526ee53b869948b42336071eddde1df24`（`430463544` bytes）。GitHub Release 资产摘要与 OSS `latest.json` 一致，四个 OSS 包均可访问且长度匹配，两种 Linux 原生包从 OSS 下载后 SHA-256 复算一致，OSS 索引与 Release 索引摘要一致；公开下载页已列出四个平台包。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/web-v0.2.128) · [OSS 下载页](https://hdupdate.myseek.fun/hyperagent/web/download.html) · [OSS latest.json](https://hdupdate.myseek.fun/hyperagent/web/latest.json)
- 仓库当前源版本：`0.2.129`；截至本次发布准备，Windows `v0.2.125`、Apple Silicon `macos-aarch64-v0.2.125`、Intel `macos-x86_64-v0.2.125`、Web `web-v0.2.128`、Android `android-v0.2.112`、iOS `ios-v0.2.112` 和官网 `website-v0.1.15` 为各通道最新成功发布版本。本次发布内容详见 [CHANGELOG.md](../CHANGELOG.md)。
- Android 最新成功发布版本：`0.2.112`。本轮 Android 与 iOS 共用版本号 `0.2.112`，`android-v0.2.111` 已被占用但无成功发布记录。
- HyperAgent Android `android-v0.2.107` 指向提交 `81aad244a7755a5df246c37586239ef63f16309a`。CI run [#48485133194](https://github.com/ynzys/HyperAgent/actions/runs/48485133194) 由 tag push 触发并成功；本机 Windows 自托管 Runner 构建并验证正式 APK 签名，GitHub Release 和 OSS 下载清单均已核验。APK versionCode 为 `20107`，SHA-256：`82d657df044eff196cb1e7f4000bf1acf9ec452a545675b7a885076285939f7a`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/android-v0.2.107) · [Android 下载页](https://hdupdate.myseek.fun/hyperagent/app/android/download.html)
- HyperAgent Android `android-v0.2.105` 指向提交 `74e51e69d8e1940af7596f675bf116e13fdc66bd`。tag push 工作流成功，已发布签名 APK、GitHub Release 与 OSS 下载清单。APK SHA-256：`557b8dcbfaa06ad0b1ce65db1d034d2279f88ba18d3ee084ec363012df70e0c7`。[Android CI #48246527467](https://github.com/ynzys/HyperAgent/actions/runs/48246527467) · [GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/android-v0.2.105)
- HyperAgent Android `android-v0.2.95` 指向提交 `5164d6a4777462c72d61d206e0b0578744e9db2c`。Android Release 使用 HTTPS WebView 来源 `https://mobile.ha.myseek.fun`；签名 APK、GitHub Release 与 OSS 下载清单均已核验成功。APK SHA-256：`4ee1de3945ba53ee2be1e8026632e5b9feb6a8e697d020c8c887d41d1298191c`。[Android CI](https://github.com/ynzys/HyperAgent/actions/runs/47036392386) · [GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/android-v0.2.95) · [Android 下载页](https://hdupdate.myseek.fun/hyperagent/app/android/download.html)
- HyperAgent Android `android-v0.2.94` 指向提交 `61fe984d7ef033bb384217be8dcf32e853051711`。签名 APK、GitHub Release 和 OSS 下载清单均发布成功，但 Android Release WebView 使用的 `capacitor://localhost` 在 Android WebView 117 及之后版本可能无法正确路由，已由 `0.2.95` 替代。APK SHA-256：`b39e93417b07a69a8b7b50abde08f704a5ecca34a394da8269460c42542402df`。[Android CI](https://github.com/ynzys/HyperAgent/actions/runs/47024943581) · [GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/android-v0.2.94) · [Android 下载页](https://hdupdate.myseek.fun/hyperagent/app/android/download.html)
- iOS 最新成功发布版本：`0.2.112`
- HyperAgent iOS `ios-v0.2.112` 指向发布提交 `26df5fc1aef34b5bf2ada691ae13ab95f8143f40`。CI run [#50745496257](https://github.com/ynzys/HyperAgent/actions/runs/50745496257) 由 tag push 触发并成功；签名 IPA 已上传 TestFlight 并发布 GitHub Release。IPA SHA-256：`6962d00e0c3a52941a1869e139b1765917d51728fc20fe7be144635db975552a`，大小 `6424567` bytes。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/ios-v0.2.112)
- HyperAgent iOS `ios-v0.2.109` 指向提交 `54111d82a81382729416cd7fdb351d512e330edb`，与桌面 `v0.2.119` 同一源码提交。GitHub Release 已发布签名 IPA，SHA-256：`9701a687939aca5fe1b73b1290a0a5e1cea93aba799bc590b51cc74592679653`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/ios-v0.2.109)
- HyperAgent iOS `ios-v0.2.106` 指向提交 `77dc9f58bb478de319a1a55fe4f2e7909ad96e2a`。CI run [#48286622832](https://github.com/ynzys/HyperAgent/actions/runs/48286622832) 由 tag push 触发并成功；签名 IPA 已上传 TestFlight 和 GitHub Release。IPA SHA-256：`4907dcf972ba1c51e0f70bb70947b4920eb4e77ddeebc3a65dc29284966848dd`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/ios-v0.2.106)
- iOS `ios-v0.2.105` 的归档因全局 provisioning profile 设置被 Swift Package target 拒绝，发布失败且标签已占用；修复版本为 `0.2.106`。
- HyperAgent iOS `ios-v0.2.104` 指向提交 `e7aebf2f8332e914ba08f7312abea2c23ca64d16`。CI run [#47007802824](https://github.com/ynzys/HyperAgent/actions/runs/47007802824) 由 tag push 触发并成功；签名 IPA 已上传 TestFlight 和 GitHub Release。IPA SHA-256：`21484c947872ba0305c6000f40321138515839602c3fd35de63ddc8b23541b02`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/ios-v0.2.104)
- iOS `ios-v0.2.102` 与 `ios-v0.2.103` 标签已占用，工作流均被取消且没有发布产物；不得复用。
- iOS `ios-v0.2.101` 指向 `be23e094fd5b47cc3651a80fbc9f2938f2e9610d`。签名 IPA 已核验包含 `HydroAgentTransfers` 原生注册项，TestFlight 上传与 GitHub Release 均成功。[iOS CI](https://github.com/ynzys/HydroAgent/actions/runs/46352825648)
- iOS `ios-v0.2.100` 指向 `6f67ce2e0f488b3f370bc9864bd320629be43669`。签名 IPA、TestFlight 上传和 Release 包配置检查均成功。[iOS CI](https://github.com/ynzys/HydroAgent/actions/runs/46348514310)
- Windows `v0.2.98`、Web `web-v0.2.98`、Android `android-v0.2.93` 指向 `bd420c48004e96543f1798bdb526724d99505ae0`。三个发布工作流均成功，GitHub Release 与 OSS 更新清单已核验。[Windows CI](https://github.com/ynzys/HydroAgent/actions/runs/46277655132) · [Web CI](https://github.com/ynzys/HydroAgent/actions/runs/46276115082) · [Android CI](https://github.com/ynzys/HydroAgent/actions/runs/46276107902)
- iOS `ios-v0.2.99` 指向 `465b3c892cd188f39c7982555fb4c9233512447f`。签名 IPA、包内配置检查、GitHub Release 和 TestFlight 上传均通过。[iOS CI](https://github.com/ynzys/HydroAgent/actions/runs/46276396078)
- iOS App `0.2.98` 在 Swift 插件协议校验失败，未生成 IPA 或上传 TestFlight。修复使用新版本 `0.2.99`。[CI 记录](https://github.com/ynzys/HydroAgent/actions/runs/46276122012)
- iOS App 使用平台专属标签 `ios-vX.Y.Z`；版本号遵循 Android/iOS 共用的移动端版本序列。正式发布记录见 GitHub Release，IPA 同时上传至 TestFlight。
- 当前官网版本：`0.1.15`
- 官网 `0.1.15` 指向发布提交 `ad809b1d5ec8e000bb5e354bd6f321cfe6605d83`。CI run [#51593282095](https://github.com/ynzys/HyperAgent/actions/runs/51593282095) 由 `website-v0.1.15` tag push 触发并成功；页面生成、桌面发行页生成、包校验、Docker 构建与冒烟、GitHub Release、OSS 网站包、稳定文件与保留策略均已核验。网站包 SHA-256 为 `0d898a255df6b0d68bf211b2691cd2d51abde40ccaca4eb1e135ab5f0adcde98`，大小为 `13498800` bytes；GitHub Release 与 OSS 的 ZIP 下载后摘要及大小一致，两份 `latest.json` 逐字节一致。首页、产品全景页、项目案例页、下载页和隐私政策页均返回 HTTP 200，页脚不含“为真实项目而构建。”标语且已加载三列布局与对应缓存版本；OSS 源站保留 `website-v0.1.12`、`website-v0.1.13` 和 `website-v0.1.15`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/website-v0.1.15) · [官网首页](https://hdupdate.myseek.fun/hyperagent/website/index.html) · [产品全景](https://hdupdate.myseek.fun/hyperagent/website/hyperagent-os.html)
- 官网 `0.1.14` 指向发布提交 `998fa27ac4fd2d336251dce98d1ed1bc3d5b976b`。CI run [#51589571476](https://github.com/ynzys/HyperAgent/actions/runs/51589571476) 由 `website-v0.1.14` tag push 触发的运行在 OSS 上传步骤长时间无响应后被取消；页面生成、桌面发行页生成、包校验、Docker 构建与冒烟等前序步骤已成功，未生成 GitHub Release 或更新 OSS 索引。该标签不得复用。
- 官网 `0.1.13` 指向发布提交 `cca43dc3ea9631493376178501f60a04bcd62361`。CI run [#51586844265](https://github.com/ynzys/HyperAgent/actions/runs/51586844265) 由 `website-v0.1.13` tag push 触发并成功；桌面发行页生成、Docker 构建与冒烟、GitHub Release、OSS 网站包、稳定文件与保留策略均已核验。网站包 SHA-256 为 `1e50afc41dbaa224ce9ac5af8aae14807c03e47a2022c3b57831d878591a199a`，大小为 `13498884` bytes；GitHub Release 资产摘要、OSS `latest.json` 与从 OSS 下载的 ZIP 大小和摘要一致，ZIP 包含案例页及全部七个案例素材。官网首页、案例页、样式、产品全景页、桌面下载页、隐私政策和七个案例素材均返回 HTTP 200；公开案例页未包含客户名称并包含最新架构连接线样式。OSS 保留 `website-v0.1.11`、`website-v0.1.12` 和 `website-v0.1.13`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/website-v0.1.13) · [官网首页](https://hdupdate.myseek.fun/hyperagent/website/index.html) · [项目案例](https://hdupdate.myseek.fun/hyperagent/website/case-study.html)
- 官网 `0.1.12` 指向发布提交 `3a6f7a8debfd1659cafe901d21b179bc351629cd`。CI run [#51375975767](https://github.com/ynzys/HyperAgent/actions/runs/51375975767) 由 `website-v0.1.12` tag push 触发并成功；桌面发行页生成、Docker 冒烟、GitHub Release、OSS 网站包、稳定文件和保留策略均已核验。网站包 SHA-256 为 `6e8a66b4397c5adcbc902143a119b742737aef1917f86cdef2e3e7c150787ed7`，大小为 `13145577` bytes；OSS 保留 `website-v0.1.10`、`website-v0.1.11` 和 `website-v0.1.12`。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/website-v0.1.12) · [官网首页](https://hdupdate.myseek.fun/hyperagent/website/index.html) · [产品全景](https://hdupdate.myseek.fun/hyperagent/website/hyperagent-os.html)
- 官网 `0.1.11` 指向发布提交 `9351f3dd0803da2dd176d097d8b7f2eec044f06c`。CI run [#51364471651](https://github.com/ynzys/HyperAgent/actions/runs/51364471651) 由 `website-v0.1.11` tag push 触发并成功；桌面发行页生成、Docker 冒烟、GitHub Release、OSS 网站包、稳定文件和保留策略均已核验。网站包 SHA-256 为 `3f9ec7cdd403dd983f62350de938d5cd17d1c3a929089a89dfd5d7dda1876baa`，大小为 `13145183` bytes；首页、产品全景页、下载页、隐私政策页及演示媒体已公开发布。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/website-v0.1.11) · [官网首页](https://hdupdate.myseek.fun/hyperagent/website/index.html) · [产品全景](https://hdupdate.myseek.fun/hyperagent/website/hyperagent-os.html)
- 官网 `0.1.10` 指向提交 `294a63207313944d1e4d496b943a2bcdddf7fff4`。CI run [#50182674199](https://github.com/ynzys/HyperAgent/actions/runs/50182674199) 由 `website-v0.1.10` tag push 触发并成功；Docker 冒烟、GitHub Release、OSS 网站包和稳定文件发布均已核验。网站包 SHA-256 为 `77673247d87731d2df768c7271a7f74ebe42573f0c68badf2bb5fbb96d67eb23`，大小为 `258711` bytes；隐私政策页已公开发布。[GitHub Release](https://github.com/ynzys/HyperAgent/releases/tag/website-v0.1.10) · [隐私政策](https://hdupdate.myseek.fun/hyperagent/website/privacy.html)
- 标签 `v0.2.96`、`web-v0.2.96`、`android-v0.2.88` 与 `ios-v0.2.94` 已推送，但一次推送包含 4 个标签，超过 [GitHub push 事件的标签数限制](https://docs.github.com/en/webhooks/webhook-events-and-payloads#push)，因此没有触发构建或生成发布产物；本次使用新版本重新发布。
- 发布基线提交：`5ba2cb0a2d6edf169d380f258cd33fd435c77d92`（桌面/Web `0.2.83` 发布记录已核验）。
- Web 发布 tag：`web-v0.2.87`（提交 `5affa4cf666037cf2882f4c2401e6289088def8d`；CI run [46028119730](https://github.com/ynzys/HydroAgent/actions/runs/46028119730) 成功；前后端测试、Linux x86_64/aarch64 构建与冒烟、GitHub Release 和 OSS 清单已核验）。
- Web tag `web-v0.2.88` 的 CI run [46170502773](https://github.com/ynzys/HydroAgent/actions/runs/46170502773) 在 3 项过期前端测试断言上失败，未创建 GitHub Release 或发布 OSS 包；测试断言修正后使用新版本 tag。
- Web tag `web-v0.2.89` 的 CI run [46171717241](https://github.com/ynzys/HydroAgent/actions/runs/46171717241) 在 DeepSeek 搜索提供方快照的过期后端测试断言上失败，未创建 GitHub Release 或发布 OSS 包；测试断言修正后使用新版本 tag。
- Web tag `web-v0.2.88` 的 CI run [46170502773](https://github.com/ynzys/HydroAgent/actions/runs/46170502773) 在 3 项过期前端测试断言上失败，未创建 GitHub Release 或发布 OSS 包；测试断言修正后使用新版本 tag。
- Web Linux x86_64 包 SHA-256：`37147ae2ea1bc00596d8a6ce3ea2417a285ea241a24e632f214bcc131cc2b645`；aarch64 包 SHA-256：`0fd30e5b51bc94c29650198cd5c52a3ab4e2081b383e6edd4499f3148671b227`。
- Android App 发布 tag：`android-v0.2.87`（提交 `155b10f03af7bb09c65e714293dae4e9a6593423`；CI run [46021628178](https://github.com/ynzys/HydroAgent/actions/runs/46021628178) 成功；APK 签名与 GitHub Release、OSS 下载页已核验。APK SHA-256：`611f8733b14395c4b9edbbdff51392bc051fe98bcb75e9f96574ad2413ebf7c5`）。
- Web tag `web-v0.2.86` 的 CI run [46026781794](https://github.com/ynzys/HydroAgent/actions/runs/46026781794) 在 Settings 版本展示测试失败，未发布 Release 或 OSS 包；修复后改用新版本标签。
- Web 发布 tag：`web-v0.2.85`（同一提交；CI run [46021627892](https://github.com/ynzys/HydroAgent/actions/runs/46021627892) 成功；前后端测试、Linux x86_64/aarch64 构建与冒烟、GitHub Release 和 OSS 清单已核验）。
- Web Linux x86_64 包 SHA-256：`f21f0e1e858a5d4527b8fc320db5344b27f1c1166567b1c9e8138b0623da4805`；aarch64 包 SHA-256：`ba5350a0975b793b3bada6a897916a68732af8910a63f1bf33b069005c1d37fb`。
- Android App 发布 tag：`android-v0.2.85`（发布提交与 CI run [45745054780](https://github.com/ynzys/HydroAgent/actions/runs/45745054780) 成功；APK 签名校验通过，GitHub Release 与 OSS `latest.json` 已核验）。
- 官网发布 tag：`website-v0.1.6`（发布提交与 CI run [45745054674](https://github.com/ynzys/HydroAgent/actions/runs/45745054674) 成功；Docker 冒烟、GitHub Release 和 OSS `latest.json` 已核验）。
- 官网发布 tag：`website-v0.1.7`（提交 `15da269fbdd095b390d3cff043b0e0824d75da40`；CI run [45952002291](https://github.com/ynzys/HydroAgent/actions/runs/45952002291) 成功，Docker 冒烟、GitHub Release 和 OSS `latest.json` 已核验；下载页同步桌面 `0.2.84`）。
- 官网发布 tag：`website-v0.1.8`（提交 `5e512699ee26796891316041f26b98614bb4b7e2`；CI run [45955596456](https://github.com/ynzys/HydroAgent/actions/runs/45955596456) 成功，Docker 冒烟、GitHub Release、OSS 网站镜像和稳定桌面下载页已核验）。
- 官网发布 tag：`website-v0.1.9`（提交 `20206e8f6d567c8a0cf54d082b1683aaf5b38c9a`；CI run [47030341315](https://github.com/ynzys/HyperAgent/actions/runs/47030341315) 成功；GitHub Release 与 OSS 包 SHA-256 已核验）。
- Android App 发布 tag：`android-v0.2.84`（提交 `cb83861bcf96f58e2dd02b5dd004fa1421a31512`；CI run [44305483612](https://github.com/ynzys/HydroAgent/actions/runs/44305483612) 成功，正式签名 APK 与 OSS 下载页已发布）。
- 官网发布 tag：`website-v0.1.5`（已于 2026-11-20 发布；官网静态桌面下载页当时同步到桌面 `0.2.81`）。
- 桌面发布 tag：`v0.2.83`（发布提交与桌面 CI run [45740030461](https://github.com/ynzys/HydroAgent/actions/runs/45740030461) 成功；Windows x64、macOS Apple Silicon 与 Intel 安装包及更新包已发布）。
- Web 发布 tag：`web-v0.2.83`（同一提交；Web CI run [45740030602](https://github.com/ynzys/HydroAgent/actions/runs/45740030602) 成功；Linux x86_64 与 aarch64 包、GitHub Release 和 OSS `latest.json` 已核验）。
- 桌面 tag：`v0.2.82`（提交 `6d0a3996012c2794e095d6f3ae94cac20e6fad68`；CI run [45739029977](https://github.com/ynzys/HydroAgent/actions/runs/45739029977) 已取消，未创建 GitHub Release；后续由全端 `0.2.83` 取代）。
- Web tag：`web-v0.2.82`（同一提交；CI run [45739029956](https://github.com/ynzys/HydroAgent/actions/runs/45739029956) 在前端功能测试失败，未创建 GitHub Release；修复纳入 `0.2.83`）。
- 桌面发布 tag：`v0.2.81`（提交 `b1b45cc4f91f226070e2d2d011a1c337153fa398`；CI run [44756623884](https://github.com/ynzys/HydroAgent/actions/runs/44756623884) 成功，Windows x64、macOS Apple Silicon 与 Intel 产物已发布）。
- Web 发布 tag：`web-v0.2.81`（同一提交；CI run [44756623093](https://github.com/ynzys/HydroAgent/actions/runs/44756623093) 成功，Linux x86_64 与 aarch64 产物及 `latest.json` 已发布）。
- 桌面发布 tag：`v0.2.80`（提交 `81ab0a382cb3fd60736c3569a8c19da944a77ed9`；CI run [44687953562](https://github.com/ynzys/HydroAgent/actions/runs/44687953562) 成功，Windows x64、macOS Apple Silicon 与 Intel 产物已发布）。
- 本次 Web 发布 tag：`web-v0.2.80`（同一提交；CI run [44687953758](https://github.com/ynzys/HydroAgent/actions/runs/44687953758) 成功，Linux x86_64 与 aarch64 产物及 OSS `latest.json` 已核验）。
- 本次 Android App 发布 tag：`android-v0.2.84`（等待发布 CI、签名校验、GitHub Release 和 OSS 下载产物核验）。
- 官网 `0.1.0`：首个独立官网版本；发布静态站点 Docker 部署包至 GitHub Release 与 OSS，OSS 保留最近 3 个版本。
- 官网 `0.1.1`：首页与下载页增加在线演示入口，展示公开演示账号并适配窄屏布局。
- 官网 `0.1.2`：首页与下载页为 CSS 增加版本查询参数，避免缓存的旧样式造成新演示区退化为默认排版。
- 官网 `0.1.3`：统一首页与下载页的视觉布局，补充公司联系二维码和联系信息，优化区块高度与状态标签，并增加回到顶部按钮。
- 官网 `0.1.4`：首页与下载页 CSS 缓存标记同步到官网版本 `0.1.4`；已完成 Docker 镜像冒烟、GitHub Release 与 OSS 核验。
- 官网 `0.1.5`：官网发布流程从桌面发行清单生成 Windows/macOS 独立下载页与安装帮助页，并打包进官网 Docker 镜像；GitHub Release、Docker 冒烟与 OSS 产物核验完成。
- 桌面/Web `0.2.83`：修复 Web Run 时间线测试中的异步事件订阅时序。
- 桌面/Web `0.2.84`：新增项目文件理解和可编辑模型配置预设，完善七档 Qwen 推理模板；修复 Web 麦克风权限策略和 Safari 录音文件时长校验。
- Android App `0.2.85`：新增 Qwen 实时语音输入，并同步移动端推理等级控制与文件预览改进；已发布正式签名 APK。
- Android App `0.2.86`：为 WebView 实时录音补充 `MODIFY_AUDIO_SETTINGS` Manifest 权限。
- Web `0.2.85`：完善账号与 API Key 控制、已批准运行的完整访问流程，并为模型为空的旧会话绑定账号当前获授权的默认模型。
- Web `0.2.87`：为 App WebView 的虚拟来源生成指向 API 主机的实时语音 WebSocket 地址。
- Web `0.2.90`：允许 iOS Capacitor 来源访问 Web API，并为原生 WebView 配置跨站安全 Cookie；修正 DeepSeek 默认搜索提供方对应的运行快照测试。
- Web `0.2.91`：修复 iOS Capacitor WebView 登录时缺少 CSRF Cookie 导致的验证失败。
- Web `0.2.92`：支持 iOS 原生 HTTP 请求缺少 `Origin` 时的来源识别、CSRF 校验和会话 Cookie。
- Web `0.2.93`：兼容 iOS Capacitor 原生二进制上传/导出，并以绑定当前登录会话的一次性短时票据完成实时语音 WebSocket 握手。
- Web `0.2.94`：支持 iPhone HEIC/HEIF 图片上传和安全转码，并修正移动聊天布局溢出及 iOS 安全区。
- Web `0.2.95`：修复 iOS 项目文件二进制预览和下载，并增加原生请求超时。
- iOS App `0.2.88`：将 iOS API 主机加入 WKAppBoundDomains，改善 WKWebView 的会话 Cookie 保留。
- iOS App `0.2.89`：将 localhost 与 iOS API 主机加入 WKAppBoundDomains，并启用 App-Bound Domains。
- iOS App `0.2.90`：启用 Capacitor 原生 HTTP，并为 iOS 认证与项目 API 请求附加来源标记。
- iOS App `0.2.91`：修复顶部安全区重叠、附件上传和 Markdown/图片导出，并接入实时语音短时连接票据。
- iOS App `0.2.92`：支持 iPhone HEIC/HEIF 图片上传，并修正聊天操作区横向溢出与顶部安全区布局。
- iOS App `0.2.93`：修复项目图片/PDF 预览和文件下载失败，减少文件读取卡顿。
- Android App `0.2.87`：移动端同步已批准运行的完整访问控制展示与交互。
- 官网 `0.1.6`：官网桌面下载子页与安装帮助页的 HydroAgent 品牌标识可返回首页，并同步桌面 `0.2.83`；已发布官网包和 OSS 索引。
- 官网 `0.1.7`：官网桌面下载页同步桌面 `0.2.84` 的 Windows/macOS 安装包与更新地址。
- 官网 `0.1.8`：官网桌面下载入口改用稳定 OSS 页面，桌面发布成功后自动刷新最近三个版本。
- 官网 `0.1.9`：移除官网首页与下载页中指向 GitHub 仓库的入口。
- 官网 `0.1.10`：新增可用于 App Store Connect 的公开隐私政策页面，补充官网页脚入口，并在官网发布工作流中加入隐私页冒烟检查。
- 官网 `0.1.11`：新增 HyperAgent OS 产品全景页，统一新版首页、下载页和导航，恢复 GitHub 源码入口并整合交互演示与媒体资源；发布流程自动生成桌面下载子页并刷新稳定站点。当前官网包约 12.5 MiB，主要来自随包发布的演示视频与音频。
- 官网 `0.1.12`：恢复首页 Web 版演示入口，并在首页、产品全景页、下载页和隐私政策页顶部导航统一加入 Web 演示入口；同步刷新官网样式缓存标记。
- 官网 `0.1.13`：新增变压器设计与企业协同 AI 项目实践案例页，说明 HyperAgent 作为核心工作平台如何连接企业知识库、管理数据与 SolidWorks 设计助手，并在全站顶部导航增加案例入口。
- 官网 `0.1.15`：移除全站页脚中的“为真实项目而构建。”标语，将共享页脚收敛为三列布局并同步更新样式缓存版本。
- 桌面/Web `0.2.82`：新增 Qwen 实时语音输入及移动端支持；完善推理等级和 Anthropic thinking 摘要；六个内置推理模板改为可持久化定义并允许编辑；修复聊天草稿预览路径插入，并修复普通用户模型授权对配置档主模型的识别。
- 桌面/Web `0.2.81`：新增 Agent、Skill 与 MCP 配置助手，强化资源包校验、整包更新与同名冲突处理，并支持受项目边界约束的本地包导入。
- 桌面/Web `0.2.80`：新会话标题在创建时本地化并持久化；新增 Agent 资源管理与来源校验；改进运行取消、工作区布局和预览宽度，并统一界面图标与主题样式。
- Changelog：[`CHANGELOG.md`](../CHANGELOG.md)

## 版本格式

使用 SemVer 风格的三段式版本号：

```text
MAJOR.MINOR.PATCH
```

在 `0.x` 阶段，HydroAgent 仍处于产品边界快速收敛期，因此版本语义按下面规则执行。

## 递增规则

- 桌面/Web `0.2.78`：独立服务按原生单位或供应商 Token 用量计费；管理员可调整单价，用户可查看价格和用量明细。修正模型调用 Token 用量持久化，并改进上下文统计、Web 项目 Agent 资源同步和桌面启动模式。

- Web `0.2.79`：邀请码注册成功后赠送 5 元长期余额；注册页注明管理员邮箱，方便用户申请邀请码。

- 桌面/Web `0.2.77`：标准月度套餐与扫码订阅／续费、回调优先轮询保底、后台历史订单核验、计费修复和账单分页；用量区分价格、按量余额与订阅，调整原因选填。管理员分配覆盖当前及全部待生效套餐，不自动退款；独立服务计费另行计划。

- Android App `0.2.79`：移动版设置增加用量与余额查看及管理员移动计费管理入口；该管理入口从 `0.2.82` 起移除，管理员个人的用量与订阅能力保留。

- Android App `0.2.80`：修复用量与余额卡片在深色模式下金额文字与浅色卡片背景对比不足的问题。

- Android App `0.2.81`：修复历史余额记录将充值金额错误显示为 `0 Token` 的问题，改为显示调整说明和实际金额。

- Android App `0.2.82`：管理员在 App 中沿用普通用户的用量、余额和订阅购买页面；App 设置暂不提供计费管理入口。

- Android App `0.2.83`：同步共享运行时的逐次 Token 用量与独立模型账单修正；保留普通用户订阅能力，不增加移动端管理员计费管理入口。

- Android App `0.2.84`：同步邀请码注册成功赠送 5 元长期余额，并注明邀请码申请邮箱。

- 桌面/Web `0.2.74`：Token 费用按输入/输出分别计价，加入订阅额度、长期余额和欠费统计；Agent Service 用量可关联到 HydroAgent 账号；Web 端新增计费管理页、移动版下载链接，并改进模型配置限制、保存反馈、管理员导航和设置页状态保留。

- 桌面/Web `0.2.75`：普通用户可查看独立版本信息页中的 Web 与 Android 版本和移动版下载入口；Web 安装包下载与服务器升级说明仅管理员可见；月度订阅额度保存后即时刷新用量与剩余额度。

- 桌面/Web `0.2.76`：新增 PayHydro 扫码充值、服务端支付核验、账单 SSE 实时刷新和管理员支付 Key 管理；Web 开发启动脚本移除 Cloudflare Tunnel 参数并加强前端构建与健康检查诊断。

- 桌面/Web `0.2.73`：新增 Qwen3.5-OCR PDF 直传解析与后台配置；OCR 回退结果保留错误原因并支持重试；DeepSeek 搜索设置兼容进程环境变量密钥。

- `0.2.78`：Android App 登录页新增邀请码注册入口；管理员可创建邀请码、查看使用状态并删除未使用的邀请码。

- `0.2.77`：Android App 设置默认进入账号 Tab，便于直接查看版本与检查应用更新。

- `0.2.76`：Android App 设置中增加版本检查与应用内升级，下载后校验 APK 的大小和 SHA-256，并交由 Android 系统安装器确认。

- `0.2.71`：Linux Web 安装器支持通过 `HYDROAGENT_WEB_CSRF_ORIGINS` 配置 App 来源，验证 HTTPS 格式后写入 `web.env`；升级时不传该变量会保留现有配置。

- `0.2.72`：Android App 新增独立签名发布工作流与 OSS 下载页（首次 CI 在 Android SDK 初始化处失败，后修复并完成发布）；Web 源码与 Android 登录页接入管理员管理的单次邀请码注册。

- `0.2.73`：修复 Android 正式发布工作流中的 Android SDK 安装清单，完成首个正式签名 APK 发布。

- `0.2.74`：下载页明确 APK 字体与手机下载/安装步骤，说明 USB 调试版切换正式签名版的处理方式。

- `0.2.75`：下载页将稳定 APK 下载文件名改为 `HydroAgentApp.apk`，保留 `latest.apk` 兼容直链。

- `0.2.70`：生产 Web 服务支持通过 `HYDROAGENT_WEB_CSRF_ORIGINS` 配置额外 HTTPS App 来源，并同步加入 CORS 与 CSRF 白名单。

- `0.2.69`：将 Android 移动 App 主线迁移至共享 Web Runtime；完善移动端设置与会话模型控制；工具权限按会话隔离并同步跨端审批决策；补充真机验收记录。

- `0.2.68`：新增发布服务管理；完善 Web 管理端版本信息与设置导航，并主题化发布服务重启按钮。

- `0.2.67`：完善左侧工作区导航、图标和布局，支持恢复上次打开的可用聊天。

- `0.2.66`：修复桌面 Apple Silicon 发布 runner 配置，并统一发布与验证构建口令。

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

## 统一口令

桌面发布拆分为 Windows、macOS Apple Silicon、macOS Intel 三个独立目标，macOS 发布不依赖 Windows Release，细节见 [`桌面三目标独立发布方案.md`](桌面macOS独立发布方案.md)。

| 口令 | 目标与触发方式 |
|------|----------------|
| `发布 Windows 桌面版 X.Y.Z` | 创建 annotated tag `vX.Y.Z`，通过 tag push 触发 `release.yml`，仅构建和发布 Windows x86_64 |
| `发布 macOS Apple Silicon 版 X.Y.Z` | 创建 annotated tag `macos-aarch64-vX.Y.Z`，独立构建并发布 Apple Silicon Release |
| `发布 macOS Intel 版 X.Y.Z` | 创建 annotated tag `macos-x86_64-vX.Y.Z`，独立构建并发布 Intel Release |
| `发布 Web 版 X.Y.Z` | 创建 annotated tag `web-vX.Y.Z`，通过 tag push 触发 `web-release.yml`，构建 Linux x86_64/aarch64 原生包和 Docker amd64/arm64 离线包，执行正式发布 |
| `发布 Android App X.Y.Z` | 使用共用移动端版本号，创建 annotated tag `android-vX.Y.Z`，通过 tag push 触发 `android-app-release.yml`，构建正式签名 APK 并发布到 GitHub Release 与 OSS 下载页 |
| `发布 iOS App X.Y.Z` | 使用共用移动端版本号，创建 annotated tag `ios-vX.Y.Z`，通过 tag push 触发 `ios-testflight.yml`，构建签名 IPA、发布到 GitHub Release 并上传到 TestFlight，不上传 OSS |
| `发布官网版 X.Y.Z` | 创建 annotated tag `website-vX.Y.Z`，通过 tag push 触发 `website-release.yml`，构建并冒烟测试 Docker 镜像，发布官网 Docker 部署包到 GitHub Release 与 OSS |
| `全桌面发布 X.Y.Z` | 在同一发布提交上创建 Windows、Apple Silicon 和 Intel 三个目标标签，逐个推送并跟踪三个发布流程 |
| `全端发布 X.Y.Z` | 在同一发布提交上创建 Windows、Apple Silicon、Intel 和 Web 标签，逐个推送并跟踪四套发布流程 |
| `验证 Windows 桌面构建` | 手动触发 `release.yml`，指定 `mode=validate`；不升版、不创建标签、不发布 |
| `验证 macOS Apple Silicon 构建` | 手动触发 Apple Silicon 工作流的 `mode=validate`；不升版、不创建标签、不发布 |
| `验证 macOS Intel 构建` | 手动触发 Intel 工作流的 `mode=validate`；不升版、不创建标签、不发布 |
| `验证 Web 构建` | 手动触发 `web-linux-package.yml`；不升版、不创建标签、不发布 |

桌面三个目标分别记录最新成功发布版本。发布目标落后于其他桌面目标时追到当前最高版本；目标与当前最高版本持平或领先时，在最高版本上增加 PATCH。macOS 可独立发布，不要求先创建 Windows 标签或 Release。相同版本的目标应尽量使用同一源提交。若该版本号已经被失败或取消的发布标签占用，则使用下一个未占用版本。工作流校验发布版本不低于规则计算出的最小版本。Web 使用仓库当前统一版本的 PATCH 加一。Android App 与 iOS App 共用一条移动端版本序列，以两端最新成功发布版本中的较高者作为当前版本，下一次移动端发布递增 PATCH。正常情况下，同一轮移动端发布为两端使用相同版本号和源提交；平台可独立触发发布，另一平台可随后以相同版本补发。平台专属紧急修复也递增共用版本，之后的两端版本继续从该序列推进。迁移时以 iOS 最新成功发布版本 `0.2.104` 作为移动端版本基线，因此下一移动端正式发布版本不低于 `0.2.105`；历史 Android `0.2.95` 与 iOS `0.2.101` 的发布记录保持不变，标签 `ios-v0.2.102`、`ios-v0.2.103` 已占用。Android/iOS 标签分别采用 `android-vX.Y.Z` 与 `ios-vX.Y.Z`，失败或取消的标签仍视为已占用，不能重用。验证构建沿用当前版本，不升版、不创建正式标签。官网使用官网发布通道当前版本的 PATCH 加一，尚无成功发布版本时从 `0.1.0` 开始。iOS 非正式构建可手动派发工作流并输入版本。指定版本时使用指定版本；若版本字段不一致，先定位差异，不能自行取其中一个。未指定发布目标且会话中没有明确目标时，先询问 Windows、Apple Silicon、Intel、Web、Android App、iOS App、官网或全端，不根据本机系统或最近操作猜测。

发布口令授权执行完整流程，包括版本更新、必要检查、提交、推送、创建标签及正式发布，无需逐步重复确认。讨论方案、修改规范或仅要求修改版本字段，不自动触发发布。

## 桌面更新概要

每次正式发布 Windows、macOS Apple Silicon 或 macOS Intel 前，在 [CHANGELOG.md](../CHANGELOG.md) 对应的已编号版本下写一段面向用户的更新概要。推荐用 2 到 5 条短句说明用户能使用的新功能、操作变化和重要修复。每条以 `- ` 开头并独占一行。桌面端按纯文本展示，避免 Markdown 样式、内部提交号和构建日志。

三级标题以 `### 桌面更新概要` 开头，后接本次适用的完整发布标签，以空格分隔。同一段概要可以覆盖多个不同版本的桌面目标。平台差异较大时分别写概要，每个标签只出现一次。下例对应上一批桌面版本。

```markdown
### 桌面更新概要 v0.2.127 macos-aarch64-v0.2.126 macos-x86_64-v0.2.126

- 浏览器组件下载和安装时可查看进度。
- 优化工作区拖拽排序。
```

概要到下一条 Markdown 标题结束。其他平台的变化另起标题。创建标签前对每个桌面目标运行以下命令，将通道和版本换成本次实际值。通道为 `windows-x86_64`、`darwin-aarch64` 或 `darwin-x86_64`。

```powershell
backend\.venv\Scripts\python.exe scripts/make-update-manifest.py --check-notes --changelog CHANGELOG.md --channel windows-x86_64 --version 0.2.127
```

正式构建和发布均检查摘要，缺失、重复或空白时停止。手动验证构建跳过这项检查。发布后核对 GitHub Release 正文和对应 `latest-<channel>.json` 的 `notes`。桌面端在「设置 → 更新」中显示该字段，待安装时以已下载的版本为准。

## 发布产物保留策略

正式标签推送后，发布工作流在上传成功的最后一步运行 [prune-releases.py](../scripts/prune-releases.py)。脚本按数字版本号排序，先检查本次 GitHub 发布附件、适用的 OSS 产物和当前清单，再清理历史版本。校验失败时停止清理。手动验证、补传和普通分支推送都不清理。

| 存储位置 | 保留规则 |
| --- | --- |
| GitHub Release | Windows、macOS Apple Silicon、macOS Intel、Web、Android、iOS、官网分别保留最新 5 个正式版本。仅处理本次发布渠道，跳过草稿、预发布、非标准标签和不可变的 Release。 |
| OSS | 桌面端共用一个版本目录，Web、Android、官网各自独立。每个目录保留最新 3 个正式版本，额外保护当前清单和下载地址引用的版本。桌面端同时读取三个架构清单和旧版统一清单。iOS 不使用 OSS。 |
| Git 标签和提交历史 | 永久保留。删除 GitHub Release 会移除该发布页和附件，原有标签仍可定位到源代码。 |
| GitHub Actions 临时构建产物 | 保留 7 天。 |

可在仓库根目录用 GitHub CLI 已登录的账号预览一个渠道的清理范围，示例中的标签应替换为该渠道最新的正式版本。去掉 `--github-only` 可在已配置 OSS 的发布环境中同时预览 OSS。以下命令不会删除文件。

```powershell
backend\.venv\Scripts\python.exe scripts/prune-releases.py --channel windows-x86_64 --tag v0.2.127 --github-only
```

## 发布流程

1. 明确发布目标和版本；检查工作区、分支、远端与待发布改动。只提交本次发布范围内的改动，不混入无关文件。先检查本地与远端目标标签是否存在；已有标签不得删除、移动或强制覆盖，发布修复使用新版本。
2. 同步更新版本字段：
   - `backend/pyproject.toml`
   - `frontend/package.json`
   - `frontend/package-lock.json`
   - `frontend/src-tauri/Cargo.toml`
   - `frontend/src-tauri/Cargo.lock`
   - `frontend/src-tauri/tauri.conf.json`
3. 更新 `CHANGELOG.md`，将待发布内容从 `Unreleased` 移到目标版本，使用实际发布日期；同步本文当前版本和版本说明。版本字段与成功发布状态分开核实，不能仅凭标签存在宣称发布成功。
   桌面目标在创建标签前逐个核对并校验[桌面更新概要](#桌面更新概要)。
4. 运行与改动范围匹配的测试或构建验证及 `git diff --check`；按 `AGENTS.md` 要求完成修改前影响分析和提交前 `gitnexus_detect_changes()` 范围检查。后端本地测试使用工程虚拟环境。
5. 确认待发布实现与 CI 配置都在发布提交中。提交版本更新，提交信息建议为 `chore: release vX.Y.Z`，记录完整提交 SHA。
6. 先推送发布提交，再按目标在该提交上创建 annotated tag。以下示例中的 `RELEASE_COMMIT` 替换为已核对的发布提交 SHA；全端发布执行两条命令：

```powershell
# Windows 桌面版
git tag -a vX.Y.Z RELEASE_COMMIT -m "HyperAgent X.Y.Z"
# macOS Apple Silicon 独立发布
git tag -a macos-aarch64-vX.Y.Z RELEASE_COMMIT -m "HyperAgent macOS Apple Silicon X.Y.Z"
# macOS Intel 独立发布
git tag -a macos-x86_64-vX.Y.Z RELEASE_COMMIT -m "HyperAgent macOS Intel X.Y.Z"
# Web 版
git tag -a web-vX.Y.Z RELEASE_COMMIT -m "HyperAgent Web X.Y.Z"
```

7. 核对标签指向，然后显式推送所选标签，避免 `git push --tags` 带出无关标签。每个标签必须单独运行一次 `git push origin TAG`。GitHub 在一次 push 创建超过 3 个标签时不会创建 tag push 事件。Windows 推送 `vX.Y.Z`，Apple Silicon 推送 `macos-aarch64-vX.Y.Z`，Intel 推送 `macos-x86_64-vX.Y.Z`。
8. 查询 GitHub Actions，确认对应工作流的事件为 `push`、标签名正确、`headSha` 与发布提交一致。普通分支推送或手动验证不能替代正式 tag 发布。
9. 跟踪本次 CI 到结束。成功后核对相应 GitHub Release、各目标平台安装包或归档，以及工作流负责的签名、公证、更新清单和 OSS 上传步骤。失败、取消或跳过必要任务时，报告具体任务和原因，不宣称发布成功。
10. 交付版本号、标签、提交 SHA、CI 链接、发布页链接及最终结果。修复工作流后直接重跑旧标签的 CI 仍使用旧提交配置；要包含修复，必须创建新版本标签。

Android App 使用 `android-vX.Y.Z`，iOS App 使用 `ios-vX.Y.Z` 作为各自发布标签，两端共享同一移动端版本序列，均不修改桌面/Web manifest 版本字段。Android release 必须由固定的 Actions signing secrets 签名；正式 keystore 丢失后无法原地升级已分发 App。iOS release 上传签名 IPA 到 GitHub Release 和 TestFlight，不上传 OSS。两端版本、签名配置和分发说明见 [`docs/ANDROID-DISTRIBUTION.md`](ANDROID-DISTRIBUTION.md)。

官网使用独立版本标签 `website-vX.Y.Z`，不修改桌面/Web/Android 的应用版本字段。tag push 会构建并冒烟测试官网 Docker 镜像，将包含页面、Nginx 配置和 Compose 文件的 `HyperAgent-website-X.Y.Z.zip` 上传到 GitHub Release 与 `oss://<bucket>/hyperagent/website/releases/website-vX.Y.Z/`；OSS 同时维护 `website/latest.json` 版本索引，并仅保留最新 3 个官网版本。OSS 官网包的公开前缀为 `https://hdupdate.myseek.fun/hyperagent/website/`。服务器下载解压后运行 `docker compose up -d --build` 完成安装或升级。具体流程见 [`docs/WEBSITE-RELEASE.md`](WEBSITE-RELEASE.md)。

## 验证构建

先检查、提交并推送待验证改动，记录目标分支与提交 SHA，再手动派发：

```powershell
# 将 BRANCH 替换为已推送的目标分支
gh workflow run release.yml --ref BRANCH -f mode=validate
gh workflow run web-linux-package.yml --ref BRANCH
```

按口令只执行对应一条命令，并核对运行提交、跟踪结果和构建产物。桌面验证分别派发目标工作流，验证模式不创建发布标签、不更新正式下载通道。日常 macOS Intel 测试只需运行 Intel 工作流。

## 本地发布入口

- Windows：`powershell -ExecutionPolicy Bypass -File scripts\build-release.ps1`
- macOS / Linux：`python scripts/build-release.py`

两者都会读取 `.env.release.local`，准备 Tauri 发布配置，重建 Runtime sidecar，并验证签名后的 Tauri bundle。macOS 本地发布会同时生成 `.dmg` 安装包和 `.app.tar.gz` updater 包。

## 命名约定

- 桌面版 Git tag 使用 `v` 前缀，例如 `v0.2.66`；Web 版使用 `web-v` 前缀，例如 `web-v0.2.66`。
- 文档中描述版本时使用裸版本号，例如 `0.1.0`。
- 自动化、打包和安装产物优先读取 manifest 中的版本字段，不手写重复版本号。
