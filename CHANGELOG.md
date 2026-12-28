# Changelog

This changelog retains HydroAgent release history and records HyperAgent changes separately.

This project follows the versioning policy in [docs/VERSIONING.md](docs/VERSIONING.md).

## [Unreleased]

## [0.2.130] - 2026-12-28（Windows 0.2.128、macOS 双架构 0.2.127、Web 0.2.130）

### 桌面更新概要 v0.2.128 macos-aarch64-v0.2.127 macos-x86_64-v0.2.127

- 可从访达或资源管理器复制多个文件，直接粘贴到工作区目录。遇到重名时会保留原文件。
- 会话中可按 Agent 查看本轮 Token 用量，区分主助手和委派任务的消耗。
- 可为不同模型设置单次最大输出，减少长回复意外截断的情况。
- 改善音视频预览和播放回退，修复部分历史消息在翻页时遗漏的问题。
- 行业情报助手可直接使用已配置的联网搜索，无需额外安装配套服务。

### 变更明细

- 按 Agent 归集本轮模型用量，调整会话和运行过程中的用量显示。
- 行业情报助手移除对示例 MCP 服务的依赖，直接运行和委派时均使用已配置的联网搜索。
- 统一项目聊天和 Agent 的文件编辑指令，鼓励在修改目标明确时集中完成同一区域的关联修改。
- 桌面版在检查更新和下载完成后默认展开更新概要，安装前可以直接查看本版变化。
- 恢复原生 `write_file` 的整文件覆盖能力。新建与覆盖沿用相同的写入权限和审批规则，局部修改仍可使用 `edit_file`。
- 桌面用户和 Web 管理员可按连接和模型配置单次最大输出，自动获取或手动填写模型输出上限。修复历史摘要请求与计费预留不一致的问题。
- 支持删除已发送的附件、将会话附件保存到工作区，以及在 Web 版上传文件。
- 桌面版可从 macOS 访达（Finder）或 Windows 资源管理器复制多个文件，在工作区目录右键粘贴或使用 `⌘V` / `Ctrl+V`。遇到重名时保留原文件，文件树会显示已成功导入的文件。
- 优化桌面音视频预览和播放回退。Windows 右侧网页预览进入全屏时，主窗口保持原来的显示状态。
- 修复同一时间写入的消息在历史分页和摘要续读时可能遗漏的问题，减少 Windows 上重复扫描未变更 Agent 内容的开销。

## [0.2.129] - 2026-12-25（六目标发布准备）

### 桌面更新概要 v0.2.127 macos-aarch64-v0.2.126 macos-x86_64-v0.2.126

- 浏览器组件下载和安装时可查看进度，浏览器操作遵循当前会话的访问权限。
- 优化工作区导航和拖拽排序，调整滚动条与预览分栏的操作区域。

### 全端变更

- 新增浏览器组件下载与安装进度展示，统一浏览器组件管理流程，并修正审批操作与访问策略的一致性。
- 调整工作区导航、拖拽排序和展开状态图标，统一桌面与移动端的主题字重；缩窄左、中、右区域滚动条，并避开会话滚动条旁的预览分栏拖拽热区。
- 修复 Web 预览打开方式及并发额度预留与错误恢复问题。

## [官网 0.1.15] - 2026-12-24（HyperAgent Website）

- 移除官网首页、HyperAgent OS 产品全景页、项目案例页、下载页与隐私政策页页脚中的“为真实项目而构建。”标语。
- 将共享页脚收敛为三列布局并同步样式缓存版本，保持导航与版权信息在桌面端、平板和移动端的对齐关系。

## [官网 0.1.14] - 2026-12-24（HyperAgent Website，发布取消）

- 页面生成、桌面发行页生成、发布包校验、Docker 构建与冒烟等前序步骤通过；网站包上传 OSS 时长时间无响应，运行被取消，未生成 GitHub Release 或更新 OSS 索引。标签已占用，不得复用，由 `0.1.15` 重新发布。

## [官网 0.1.13] - 2026-12-24（HyperAgent Website）

- 新增“变压器设计与企业协同”AI 项目实践案例页，以 HyperAgent 为核心的总体架构串联企业知识库、AI 管理决策与 SolidWorks 设计助手三个场景。
- 补充权限问答、自然语言报表、批量设计操作与二维审图展示，采用可用的项目原始界面，客户名称与敏感组织信息保持匿名。
- 官网首页、产品全景页、下载页与隐私政策页顶部导航新增“案例”入口，静态站点 Docker 发布包同步收录案例页与新增素材。

## [Web 0.2.128] - 2026-12-24（HyperAgent Web）

- Docker Web 正式支持已发布静态网站的独立只读监听，Compose 默认将宿主机 `PUBLISH_PORT`（默认 8870）映射到容器公开监听 18870，继续兼容现有域名反向代理；管理接口只保留容器回环访问，公开端口不能调用控制接口。
- 原生 Linux 迁移保留发布端口并验证宿主机 publisher 映射与控制接口隔离，验证失败会按原流程回滚。
- Docker 升级脚本支持 `--from` 沿用旧 `.env`，缺少 `.env` 且未指定旧版目录时拒绝继续，防止误启动空数据卷；检测未迁移的本地 override，默认阻止未经确认的 `command` / `entrypoint` 覆盖，并允许用 `--drop-previous-overrides` 明确丢弃已确认过时的旧覆盖。

## [官网 0.1.12] - 2026-12-23（HyperAgent Website）

- 恢复官网首页“打开 Web 版演示”入口，并在首页、产品全景、下载页和隐私政策页顶部导航统一加入“Web 演示”。
- 更新官网样式缓存标记，确保新版导航与响应式布局在发布后立即生效。

## [Web 0.2.127] - 2026-12-23（HyperAgent Web）

- 修复 Docker arm64 离线包构建：官方 `clamav/clamav:stable` 镜像不提供 arm64 manifest，改为从 amd64 数据阶段提取与 CPU 架构无关的病毒特征库，最终运行镜像仍按目标架构构建并执行冒烟扫描。
- Web 离线发行新增 Docker amd64 / arm64 包，与 Linux x86_64 / aarch64 原生包同步发布；离线包包含 Windows 与 Linux 的启停、升级脚本，并支持从原生 Linux 安装跨版本迁移到 Docker。
- 定时任务与聊天统一 Agent、模型和工具能力选择，支持手动覆盖；修复已退役内置能力处理、后台运行提醒恢复及任务状态同步。
- 精简聊天输入区视觉能力状态图标，移除“支持 / 不支持 / 未知”外框并保留悬停、展开和禁用反馈。
- 项目开源许可证调整为 AGPL-3.0-only，补充商业授权、贡献者许可和授权规则说明。

## [Web 0.2.126] - 2026-12-23（构建失败，未发布）

- 功能测试和 Linux x86_64 / aarch64 原生包构建成功；Docker arm64 离线包在解析 `clamav/clamav:stable` 时发现该镜像没有 arm64 manifest，发布未继续。标签 `web-v0.2.126` 已占用，修复后使用 `0.2.127` 发布。

## [官网 0.1.11] - 2026-12-23（HyperAgent Website）

- 新增 HyperAgent OS 产品全景页，首页与下载页统一新版品牌、导航和 GitHub 源码入口。
- 整合产品介绍、交互演示及图片、音频和视频资源，并随官网 Docker 离线包发布。
- 下载页继续使用稳定发行链接，桌面下载子页由发布流程自动生成和刷新，无需随每次发布手动改写。

## [Windows 桌面版 0.2.125] - 2026-12-21

- 发布 Windows x86_64 安装包、签名更新清单和 OSS 更新入口。

## [macOS Intel 0.2.125] - 2026-12-21

- 发布 Intel macOS DMG、updater 归档和签名更新清单，完成公证与 Gatekeeper 校验。

## [Web 0.2.125] - 2026-12-21（HyperAgent Web）

- 修复 Web Run 终态插话状态未及时同步，确保已应用插话回到对应 Run 的时间线中。
- 修复带插话 Run 的助手图标重复或缺失问题，并保持每个用户轮次只显示一个助手图标。
- 完善 Run 插话在终态刷新、事件日志加载和消息归属判定中的一致性处理。

## [Web 0.2.124] - 2026-12-21（HyperAgent Web）

- 对齐桌面版与 Web 版用户消息气泡样式，Run 插话和 Run 首条用户消息使用一致的轻量主题底色。
- 完善 Run 插话在审批等待、消息刷新、排队恢复和时间线展示中的生命周期处理。
- 修正 Web CI 中桌面原生事件监听测试缺少 mock 的问题。
- DeepAgents 升级至 `0.7.53`，预热并复用 Agent 目录扫描结果。

## [Web 0.2.123] - 2026-12-21（构建失败，未发布）

- Web 全量测试被 App 桌面工作区用例触发的未 mock Tauri 事件 API 拒绝；标签已占用，修复发布改用 `0.2.124`。

## [Windows 桌面版 0.2.123] - 2026-12-21

- 对齐普通用户消息与 Run 插话的气泡样式，使用主题色浅底和圆角，不增加细边框。
- 完善 Run 插话与审批等待期间的接收、运行队列和恢复行为。
- 优化 Agent 目录加载，并升级 DeepAgents 至 `0.7.53`。

## [Android App 0.2.112] - 2026-12-21

- 完善 Run 进行时直接发送、插话状态提示、单条排队输入撤回和恢复后的时间线显示。
- 对齐 Run 插话与普通用户消息的移动端气泡样式。

## [iOS App 0.2.112] - 2026-12-21

- 完善 Run 进行时直接发送、插话状态提示、单条排队输入撤回和恢复后的时间线显示。
- 对齐 Run 插话与普通用户消息的移动端气泡样式。

## [0.2.121] - 2026-12-18（Windows 桌面版构建失败，未发布）

- 发布标签因前端依赖锁文件不完整而在 `npm ci` 阶段失败，标签已占用。修复后使用 `0.2.122` 发布。

## [0.2.122] - 2026-12-18（HyperAgent Windows 桌面版）

- 新增项目画布和桌面预览终端，改进运行队列、时间线、工具结果详情与桌面消息处理。
- Agent 支持指定模型端点与模型，并可声明 MCP 安装依赖。
- 改进聊天输入区、运行状态提示和工具输出处理。
- 修复多次手动压缩后提示与摘要在会话记录中的顺序。

## [0.2.120] - 2026-12-16（HyperAgent Windows 桌面版）

- 新增桌面预览终端，Agent 可按权限要求执行用户指定命令，并读取终端输出与退出码。
- 新增结构化本地 Tool 包和直接 CLI 注册，支持为 Agent 声明并运行随包提供的 CLI。
- 新增桌面托盘、关闭行为设置、任务完成语音提醒和未读运行状态提示。
- Agent 清单支持运行检查清单；扩展 Agent 与 Skill 目录容量，并改进资源删除、预览和 Runtime 启动诊断。

## [0.2.119] - 2026-12-10（HyperAgent Windows 桌面版）

- 功能内容与 `0.2.117` 相同：文生图 MLX-Serve、音频生成 Qwen3-TTS、schema 迁移事务修复与 ClamAV 预构建包。
- 修复自托管 Windows Runner 的 Python 环境准备，该步骤此前误用 Homebrew 分支并导致 `v0.2.117` 在环境准备阶段失败。
- 更新清单版本校验增加传输重试；端点完全不可达时按源码版本放行，仍然拒绝低于源码版本的标签。

## [0.2.118] - 2026-12-10（HyperAgent Windows 桌面版构建验证，未发布）

- 版本校验在读取 OSS 更新清单失败时把源码版本当作已发布版本，`v0.2.118` 被判定为过旧而拒绝；标签已占用，正式发布改用 `0.2.119`。

## [0.2.117] - 2026-12-10（HyperAgent Web）

- 文生图新增 MLX-Serve（Strata）提供方，与 Google、千问云、字节并列配置；端点、模型列表与可选 API Key 按提供方分别保存，默认模型改为 `FLUX2-klein-9B-mlx-4bit`，已有的自定义模型选择保持不变。
- 音频生成新增 Qwen3-TTS（MLX Audio）提供方，原「播客生成」设置并入「音频生成」：Seed-Audio 与 Qwen3-TTS 可分别配置端点、模型和密钥，本地 MLX 服务无需 API Key。
- 修复数据库 schema 迁移期间复用旧连接事务导致的写入失败。
- 桌面端 ClamAV 改用预构建发行包，freshclam 更新与 clamdscan 扫描复用随包证书目录。

## [Android App 0.2.108] - 2026-12-10（HyperAgent Android App）

- 附件菜单新增「选择视频」与「录视频」，与图片、文件、拍照共用同一套上传流程。
- 会话内可直接开启联网搜索。
- 同步共享 Runtime 新增的文生图 MLX-Serve 与音频生成 Qwen3-TTS 服务配置。

## [iOS App 0.2.108] - 2026-12-10（HyperAgent iOS App）

- 附件菜单新增「选择视频」与「录视频」，与图片、文件、拍照共用同一套上传流程。
- 会话内可直接开启联网搜索。
- 补充麦克风与相册用途说明，覆盖视频录制与视频选择。
- 同步共享 Runtime 新增的文生图 MLX-Serve 与音频生成 Qwen3-TTS 服务配置。

## [Android App 0.2.107] - 2026-12-10（HyperAgent Android App）

- 新增会话级 Agent、Skill、MCP 与 Web 能力配置，可在移动端按会话选择运行能力。

## [0.2.115] - 2026-12-09（HyperAgent Windows 桌面版构建验证，未发布）

- 版本标签已触发构建，但自托管 Runner 将本机 Python 用户目录中的无关依赖打入 sidecar，发布流程已取消。该标签已占用，正式修复改用 `0.2.116`。

## [0.2.116] - 2026-12-09（HyperAgent Windows 桌面版）

- 隔离自托管 Runner 的 Python 用户级 site-packages，避免将机器上安装的无关依赖打入 Runtime sidecar。

## [Web 0.2.115] - 2026-12-09（HyperAgent Web）

- 新增多提供方图片、视频和播客生成，支持图片参考编辑、视频参考图，以及千问云和 Seed-Audio 播客生成。
- Web 用量统计纳入图片和视频生成，视频理解新增 Responses API 支持。
- 加快运行事件推送，减少切换会话时的闪烁，修复草稿会话权限和事件处理，以及 Web 空白聊天页问题。
- 改善模型默认配置、MCP JSON 导入导出和设置页布局，支持配置 Office 文档解析上限。

## [iOS App 0.2.106] - 2026-12-09（HyperAgent iOS App）

- 包含 Android/iOS App 0.2.105 的附件菜单和持久登录更新。
- 修复 iOS 归档时 App Store provisioning profile 被错误应用到相机 Swift Package targets 的问题。

## [Android App 0.2.105] - 2026-12-09（HyperAgent Android App）

- 附件菜单统一为贴近聊天输入区“+”按钮的图片、文件、拍照三项菜单；照片库与原生相机结果复用附件上传流程。
- App 登录使用最长 30 天的服务端持久会话，不在设备上缓存明文密码，并覆盖 MFA 登录。

## [0.2.114] - 2026-12-09（HyperAgent Windows 桌面版测试更新）

- 仅递增 Windows 版本号，供 `0.2.113` 验证应用内更新签名校验、下载暂存和重启安装流程。

## [0.2.113] - 2026-12-08（HyperAgent Windows 桌面版）

- 修正 updater 内置公钥与 Windows 更新包签名公钥不一致的问题，恢复应用内更新验签与暂存。
- 更新失败时展示 Tauri 原始字符串错误，并在暂存失败时报告具体目标路径。

## [0.2.112] - 2026-12-08（HyperAgent Windows 桌面版测试更新）

- 仅递增 Windows 版本号，供 `0.2.111` 验证应用内更新下载完成提示与重启安装流程。

## [0.2.111] - 2026-12-08（HyperAgent Windows 桌面版）

- 将已下载更新状态和完成事件监听提升到应用级，更新设置页关闭或完成事件漏收时仍能显示重启安装提示。

## [0.2.110] - 2026-12-08（HyperAgent Windows 桌面版）

- Windows 桌面版测试更新版本，用于验证 `0.2.109` 的已下载更新安装流程。

## [0.2.109] - 2026-12-08（HyperAgent Windows 桌面版）

- 修复已下载的更新再次点击“安装更新”时重复下载的问题，检测到待安装包后直接启动安装并重启。
- 将可用更新版本提示改为“发现新版本”，区分版本可用与下载完成状态。

## [0.2.108] - 2026-12-08（HyperAgent Windows 桌面版）

- Windows 桌面主程序从 `app.exe` 改为 `hyperagent.exe`；NSIS 安装和卸载流程检查新进程名，并清理升级遗留的 `app.exe`。

## [0.2.95] - 2026-12-03（HyperAgent Android）

- 修复 Android Release 在较新 Android WebView 中使用非标准 `capacitor://` scheme 导致的路由兼容问题，恢复为独立 HTTPS WebView 来源。

## [0.2.94] - 2026-12-03（HyperAgent Android）

- 发布 HyperAgent Android 独立签名 APK，使用专用 Android Release 签名密钥。

## [0.2.107] - 2026-12-04（HyperAgent Windows 桌面版）

- 发布 Windows x86_64 桌面版。

## [0.2.106] - 2026-12-04（HyperAgent Web 与 macOS Apple Silicon）

- 修正 Web 前端构建模式变量名，使 Linux Web 安装包显示账号登录界面并使用 Web API。
- 发布 macOS Apple Silicon 桌面版，包含 macOS 剪贴板修复与启动遮罩调整。
- 修复 Markdown 预览中的相对 `.md` 链接被当作网站路由打开的问题。

## [0.2.105] - 2026-12-02（HyperAgent 首发）

- HyperAgent 作为独立安装的产品发布，使用独立的应用标识、用户数据路径、Runtime 端口、Linux 服务名、下载目录和更新签名密钥。
- 桌面、Web、Android、iOS 和官网发布产物使用独立的 HyperAgent OSS 路径。
- 发布面向 Linux x86_64 与 aarch64 的 HyperAgent Web 发行包，包含运行时依赖、服务启动检查和部署所需文件。

## [0.2.103] - 2026-12-01（macOS Intel、Apple Silicon）

- 修复 macOS 打包 Runtime 未使用系统信任证书，导致 HTTPS 证书验证失败的问题。
- 修复后台更新页和启动检查对 macOS 架构更新清单的选择，并将下载入口指向 macOS 专用页面。

## [0.2.102] - 2026-12-01（macOS Intel）

- 为 macOS 桌面签名包增加麦克风音频输入 entitlement，并在 CI 中验证应用包和 updater 包均包含该权限。

## [0.2.101] - 2026-11-30（macOS Intel）

- 修复 macOS 实时语音麦克风权限声明，并区分麦克风采集接口与实时音频处理接口不可用时的提示。
- 将实时语音入口图标统一为麦克风，并改进聊天输入区在窄面板中的布局。

## [0.2.100] - 2026-11-30（iOS App）

- 修复聊天消息内的视频和音频附件无法直接播放。iOS 改为先通过原生下载桥读取附件，再由播放器打开应用内文件；Android 和 Web 保持原播放路径。

## [0.2.99] - 2026-11-29（iOS App）

- 修复冷启动断网恢复、退出状态和文件目录分页。原生下载保留 JSON 文件原始字节，大附件分块写入后由原生网络层上传。最低系统版本为 iOS 16.4，发布前检查 IPA 和隐私清单。

## [0.2.98] - 2026-11-29（Windows、Web）

- Windows：修复桌面预览在打开右键菜单时被遮挡的问题。桌面发布保留历史 GitHub Release 和标签。
- Web：修复同名聊天附件的定位，避免工作区通知遮挡输入框。

## [0.2.93] - 2026-11-29（Android App）

- 修复退出失败与断网恢复、文件目录分页，以及离开文件页后旧请求仍更新界面的问题。
- 修复文件保存与系统分享，更新清单改为引用版本化 APK，发布前检查打包后的文件分享与升级配置。

## [0.2.86] - 2026-11-29（Windows 桌面）

- 同步移动端实时语音入口和登录失效后的自动退出处理。
- 改进移动端项目附件预览与下载。
- 拆分 Windows、macOS Apple Silicon 与 macOS Intel 桌面发布流程，并为各平台使用独立更新清单。

## [0.2.97] - 2026-11-29（桌面/Web）

- 移动端共享实时语音入口，移除旧的按住录音转写入口。
- 登录会话失效时自动清理本地工作区并返回登录页；即使服务端退出请求失败也完成本地退出。
- 改进移动端项目文件预览和下载处理。

## [0.2.95] - 2026-11-29（iOS App）

- 改进项目文件预览与下载；登录状态失效后自动清理本地会话并返回登录页。
- 移除旧的按住录音转写入口，统一使用实时语音。

## [0.2.89] - 2026-11-29（Android App）

- 登录状态失效后自动清理本地会话并返回登录页。
- 移除旧的按住录音转写入口，统一使用实时语音。

## [0.2.97] - 2026-11-29（Web/Linux）

- 发布移动端语音入口调整和登录会话失效后的自动退出处理。
- 更新共享前端和 Web Runtime 版本。

## [0.2.95] - 2026-11-29（Web）

- 修复 iOS 项目图片/PDF 预览和文件下载，统一通过认证的二进制请求读取受保护文件，并增加原生请求超时。

## [0.2.93] - 2026-11-29（iOS App）

- 修复项目图片/PDF 预览和文件下载失败，减少受保护文件直接加载造成的卡顿。

## [0.2.94] - 2026-11-29（Web）

- 支持上传 iPhone HEIC/HEIF 图片并在服务端安全转码为 JPEG；修正 iOS 将图片作为通用 MIME 类型时的上传分类。
- 收紧移动聊天视口宽度，避免聊天内容和输入栏横向超出屏幕；调整 iOS WebView 安全区 inset。

## [0.2.92] - 2026-11-29（iOS App）

- 支持上传 iPhone HEIC/HEIF 图片；修正聊天内容和输入栏在 iPhone 屏幕上的横向溢出及安全区布局。

## [0.2.93] - 2026-11-29（Web）

- 修复 iOS 附件上传与图片/Markdown 导出；为原生 WebSocket 发放绑定登录会话、来源和会话 ID 的一次性短时票据，修复实时语音握手。

## [0.2.91] - 2026-11-29（iOS App）

- 修复 iPhone 安全区顶部覆盖；通过 Capacitor 原生 HTTP 正确发送附件 multipart 与导出二进制；接入实时语音短时 WebSocket 票据。

## [0.2.92] - 2026-11-29（Web）

- 兼容 iOS 原生 HTTP 请求缺失 `Origin` 的情况，通过受限来源标记执行 CSRF 校验并签发跨站会话 Cookie。

## [0.2.90] - 2026-11-29（iOS App）

- 启用 Capacitor 原生 HTTP，并为认证和项目 API 请求附加 iOS 来源标记，保持登录会话可用。

## [0.2.89] - 2026-11-29（iOS App）

- 补齐 WKAppBoundDomains 本地来源配置并启用 App-Bound Domains，修复 iOS 登录后会话 Cookie 未保留的问题。

## [0.2.88] - 2026-11-29（iOS App）

- 将 iOS API 主机加入 `WKAppBoundDomains`，改善 WKWebView 的会话 Cookie 保留。

## [0.2.91] - 2026-11-29（Web）

- 修复 iOS Capacitor WebView 登录时缺少 CSRF Cookie 导致的验证失败。

## [0.2.90] - 2026-11-29（Web）

- 支持 iOS App 的 Capacitor 来源访问 Web API，并为原生 WebView 使用跨站安全 Cookie，修复登录后项目数据加载失败。
- 同步修正 Web 发布工作流中的过期前端测试断言。
- 更新 DeepSeek 默认搜索提供方变更后的运行快照测试断言。

## [0.2.87] - 2026-11-27（Android App）

- 移动端同步已批准运行的完整访问控制展示与交互。

## [0.2.87] - 2026-11-27（Web）

- 修复 App WebView 来源与 API 域名不同导致实时语音 WebSocket 地址指向虚拟来源的问题。

## [0.2.85] - 2026-11-27（Web）

- 完善 Web 账号与 API Key 控制，并支持获批运行请求完整访问权限。
- 对未绑定模型的旧会话自动使用账号当前获授权的默认模型，避免发送消息时误报模型超出授权范围。

## [0.1.8] - 2026-11-27（官网）

- 官网桌面下载入口改用稳定 OSS 地址，桌面发布成功后自动刷新最近三个版本的下载页，后续桌面升级无需重发整套官网包。
- 修复官网 Docker 镜像未复制回到顶部脚本，确保首页和下载页的按钮可用。

## [0.1.7] - 2026-11-27（官网）

- 官网下载页同步桌面版 `0.2.84`，更新 Windows 与 macOS 安装包地址并保留最近三个桌面版本。

## [0.2.84] - 2026-11-27（桌面/Web）

- 新增项目文件理解流水线，扩展附件解析和音频、视频内容处理能力。
- 新增可编辑的模型配置预设与七档 Qwen 推理模板，校验模板引用及协议参数映射；统一模型能力和聊天框中的默认思考文案。
- 修复 Web 安全策略误禁用本站麦克风，以及 Safari 音频文件缺少容器时长时的转写校验失败。

## [0.2.86] - 2026-11-27（Android App）

- 为 Android WebView 实时录音补充 `MODIFY_AUDIO_SETTINGS` 权限声明。

## [0.1.6] - 2026-11-26（官网）

- 官网桌面下载子页与安装帮助页的 HydroAgent 品牌标识可返回官网首页，并随新官网包收录当前桌面版本。

## [0.2.85] - 2026-11-26（Android App）

- 新增 Qwen 实时语音输入，并同步移动端推理等级控制与文件预览改进。

## [0.2.83] - 2026-11-26（桌面/Web）

- 修复 Web Run 时间线测试中的事件订阅时序，确保发布前功能测试稳定完成。

## [0.2.82] - 2026-11-26（桌面/Web）

- 新增 Qwen 实时语音输入及移动端支持，完善语音计费、取消与订阅清理。
- 完善推理等级配置和会话级选择行为，支持 Anthropic thinking 摘要。
- 六个内置推理模板改为可持久化定义，支持编辑并保留用户修改。
- 修复聊天草稿中预览路径插入行为，并调整发布产物保留策略。
- 修复普通用户模型授权未识别配置档主模型的问题。

## [0.2.81] - 2026-11-20（桌面/Web）

- 新增受显式能力授权的 Agent、Skill 与 MCP 配置助手，强化 Skill 和 Agent 包清单及资源文件校验。
- Skill 更新改为整包替换，与 Agent 更新机制一致；同名安装默认拒绝，替换需明确授权。
- 支持从项目目录导入 Skill 与 Agent，并限制 Web 普通用户的目录来源在当前项目范围内。
- 加强 MCP 同名服务器冲突校验，避免助手导入时覆盖已有配置。

## [0.1.5] - 2026-11-20（官网）

- 官网发布流程从 OSS 获取最近桌面版本清单并生成 Windows/macOS 独立下载页和安装帮助页，随官网 Docker 镜像发布。
- 下载页和安装帮助页统一使用官网发行页样式及 HydroAgent H 图标。

## [0.1.4] - 2026-11-20（官网）

- 首页与下载页 CSS 缓存标记同步到官网版本 `0.1.4`。

## [0.2.80] - 2026-11-20（桌面/Web）

- 新建会话时保存当前界面语言对应的标题，创建后不再随语言切换重新翻译；Web 客户端兼容暂未支持标题字段的旧服务端。
- 新增 Agent 资源管理能力并强化资源来源校验与 MCP 输出隔离；改进运行取消和重命名输入焦点。
- 优化工作区布局、分隔线、选中态和图标描边；调整浅色主题，打开文件时预览区自动扩宽，清空页签后恢复默认宽度。
- 聊天输入框支持连续使用上下键浏览历史消息，并分别将光标定位到消息开头或末尾。

## [0.1.3] - 2026-11-18（官网）

- 统一官网首页与下载页视觉布局，补充联系二维码和公司联系方式，并优化页面区块高度、导航与状态标签。
- 首页和下载页增加滚动回到顶部按钮。

## [0.2.79] - 2026-11-18（Web）

- 新用户通过邀请码注册后自动获得 5 元长期余额；注册页说明邀请码可向管理员邮箱 zhangyuesheng@hydrocoder.com 申请。

## [0.2.84] - 2026-11-18（Android App）

- 同步邀请码注册体验：注册成功后赠送 5 元长期余额，并在注册页说明邀请码申请邮箱。

## [0.1.2] - 2026-11-18（官网）

- 为首页与下载页的样式表地址增加官网版本参数，避免浏览器复用旧版 CSS 缓存。

## [0.1.1] - 2026-11-18（官网）

- 首页与下载页增加 HydroAgent 在线演示入口，并展示公开演示账号。
- 演示账号区适配窄屏布局，提供公开测试账号使用提示。

## [0.2.83] - 2026-11-17（Android App）

- 同步共享运行时的逐次 Token 用量采集与结算修正，以及独立模型用量的账单记录。
- 更新移动端共享设置与计费界面，保留普通用户订阅能力，不增加移动端管理员计费管理入口。

## [0.2.78] - 2026-11-17（桌面/Web）

- 独立服务接入 HydroAgent 计费：网页搜索、网页抓取、深度研究、语音识别、视频理解和 PDF OCR 按原生单位计量；支持厂商返回 Token 用量时按 Token 价格结算。管理员可调整价格，用户可查看价格和用量明细。
- 修正每次模型调用的 Token 用量持久化与账单结算关联，补齐音视频、OCR 等服务返回的 Token 采集，并改进上下文用量估算。
- Web 项目 Agent 资源配置支持同步；修复桌面一键启动模式继承问题。

## [0.2.82] - 2026-11-16（Android App）

- 管理员在 App 中使用与普通用户相同的用量、余额和扫码订阅页面；移动 App 暂不提供计费管理入口。
- Web 开发启动脚本增加 `-Client app|web`，可通过局域网浏览器检查 App 界面。

## [0.2.77] - 2026-11-15（Web）

- 新增标准月度订阅套餐，支持管理员定义、下架和分配，用户扫码购买或续费；已购买的后续周期排队生效，并展示起止时间和额度。
- 订阅支持日／周使用上限，超额转扣长期余额；管理员重新分配套餐会立即覆盖当前及全部待生效套餐，不自动退款。
- 扫码充值支持手动输入金额；采用支付回调优先、轮询保底，历史订单在账单响应发送后后台核验，避免外部支付网络阻塞页面。
- 修复 AgentService 订阅计费口径及未知运行预留误结算问题，强化账户隔离和幂等结算。
- 后台统一为“订阅管理”；用量按 Token 价格、按量计费、月度订阅分区展示，余额调整原因支持选填，卡片与输入框对齐。
- 历史余额置于页面底部，默认收起，每页 10 条，支持翻页查看全部记录；共用界面适配移动窄屏。
- 网页搜索／抓取、语音识别、视频理解和 PDF OCR 独立服务费用尚未纳入账户扣费，已列入后续计划；本次不包含年付、退款或订单取消。

## [0.2.76] - 2026-11-15

- 新增 PayHydro 扫码充值，支持最低 1 元充值、管理员管理支付服务配置、服务端核验到账和账单实时刷新。
- 加固支付订单幂等结算与数据库迁移；SSE 重连后重新同步账单，桌面事件流不转发账户私有账单事件。
- 管理员可查看、显隐和复制支付 Key，清除操作采用主题危险态；Web 启动脚本移除 Cloudflare Tunnel 参数并改进构建和健康检查诊断。

## [0.2.81] - 2026-11-15

- 修复移动端历史余额记录将充值显示为 `0 Token` 的问题，改为显示调整说明和实际金额。

## [0.2.80] - 2026-11-15

- 修复 Android App 用量与余额页面的卡片主题颜色，深色模式下金额和卡片背景保持清晰对比。

## [0.2.75] - 2026-11-15

- 普通 Web 用户可在独立版本信息页查看 Web 与 Android 移动版版本，并获取移动版下载入口；Web 安装包下载与服务器升级说明仅管理员可见。
- 月度订阅额度保存后立即更新当前用量与剩余额度，避免重复请求造成界面延迟。

## [0.2.79] - 2026-11-14

- 移动版设置增加用量与余额页面；管理员可在移动端管理 Token 单价、月订阅额度和长期余额。

## [0.2.74] - 2026-11-14

- Token 按量计费支持输入、输出分别定价，并统一管理月度订阅额度、长期余额、欠费和使用明细；Agent Service 可关联计费账号。
- Web 后台将计费管理独立成页，普通用户可查看用量和余额；管理员导航支持分组收展，设置页切换后保留上次所在分区。
- 限定 OCR、语音识别和视频理解使用内置模型配置，完善后台保存成功反馈和 Windows Web 开发后端热重载。
- Web 版本信息页增加 Android 移动版下载入口。

## [0.2.73] - 2026-11-13

- 新增 Qwen3.5-OCR PDF 直传解析配置；OCR 服务不可用时回退到内置提取，并在后续读取时重试。
- 新增 DeepSeek 网页搜索密钥设置，统一支持 Runtime 配置与进程环境变量。

## [0.2.78] - 2026-11-11

- Android App 登录页新增邀请码注册入口；邀请码由管理员创建、单次使用，并支持删除未使用的邀请码。

## [0.2.77] - 2026-11-10

- Android App 设置默认进入账号 Tab，便于直接查看版本与检查应用更新。

## [0.2.76] - 2026-11-10

- Android App 设置中增加版本检查与应用内升级，下载后校验 APK 的大小和 SHA-256，并交由 Android 系统安装器确认。

## [0.2.75] - 2026-11-10

- 下载页将稳定 APK 下载文件名改为 `HydroAgentApp.apk`，继续保留 `latest.apk` 兼容直链。

## [0.2.74] - 2026-11-10

- 下载页明确 APK 字体与手机下载/安装步骤，说明 USB 调试版切换正式签名版的处理方式。

## [0.2.73] - 2026-11-10

- 修复 Android 正式发布工作流中的 Android SDK 安装清单，完成首个正式签名 APK 发布。

## [0.2.72] - 2026-11-10

- 新增 Android App 独立签名发布工作流与 OSS 下载页，安装包连接 `https://ha.myseek.fun`。
- Web 版（2026-11-11 发布）与 Android 登录页支持邀请码注册；邀请码由管理员管理、单次使用。

## [0.2.71] - 2026-11-10

- Linux Web 安装器支持通过 `HYDROAGENT_WEB_CSRF_ORIGINS` 配置 App 来源，验证 HTTPS 格式后写入 `web.env`；升级时不传该变量会保留现有配置。

## [0.2.70] - 2026-11-10

- 生产 Web 服务支持通过 `HYDROAGENT_WEB_CSRF_ORIGINS` 配置额外 HTTPS App 来源，并同步加入 CORS 与 CSRF 白名单。

## [0.2.69] - 2026-11-09

- 将 Android 移动 App 主线迁移至共享 Web Runtime，支持聊天、附件预览、文件浏览、项目与会话管理及跨端同步。
- 完善移动端设置与会话模型控制；工具权限按会话隔离，并同步跨端审批决策。
- 补充移动端使用手册、实施方案和真机验收记录。

## [0.2.68] - 2026-11-07

- 新增发布服务管理与重启能力，完善 Web 管理端版本信息和设置导航。
- 发布服务重启按钮使用主题化样式。

## [0.2.67] - 2026-11-06

- 更新左侧工作区导航、图标和布局，完善项目入口及新聊天标题的本地化显示。
- 启动时恢复上次打开的可用聊天；包含已推送的工作区导航体验改进（`19a8318`）。

## [0.2.66] - 2026-11-06

- 将桌面 Apple Silicon 构建 runner 更新为 macOS 15，修复旧 runner 配置不受支持导致任务被取消、发布被跳过的问题。
- 统一桌面、Web、全端发布及验证构建口令，明确版本递增、标签触发和发布结果核验流程。

## [0.2.65] - 2026-11-06

- 发布链接改用共享基础域名，兼容旧的站点子域名访问并重定向到规范地址；完善 IP 发布端口提示。

## [0.2.64] - 2026-11-06

- 完善 Web 网站发布配置与校验，并新增桌面端发布配置管理。

## [0.2.63] - 2026-11-05

- 调整海洋主题配色，使登录界面与登录后的应用外观保持协调。
- 修复邮箱未验证账号删除后的残留状态，并处理重复验证请求。
- 聊天消息支持 LaTeX 数学公式渲染。

## [0.2.62] - 2026-11-05

- 完善 Web 注册后的默认 API/服务、模型与 Agent 授权，默认并发上限为 3。
- 新增首次管理员凭据初始化文件与可配置引导，避免部署后无法获得初始密码。
- 邮件验证链接改为可点击 HTML 超级链接，并统一注册提示的 i18n 展示。

## [0.2.61] - 2026-11-04

- 扩展 Web Linux CI：运行完整前后端测试，并在 x86_64、aarch64 原生 runner 上验证发行归档中的依赖安装和服务启动；桌面与 Web 发布前共用功能测试。

## [0.2.60] - 2026-10-21

- 修复子 Agent 声明的 Skills 访问，并等待 Agent MCP 依赖就绪后再发送运行请求。
- 移除聊天中选择 Agent 时自动勾选 MCP 的行为；主、子 Agent 共享 MCP 连接和工具实例，同时保留各自的工具可见范围与审批规则，避免重复工具名冲突。
- 修复共享 stdio MCP 连接未显示在连接列表的问题，完善断开、等待活跃运行结束后重连及应用退出清理，支持 MCP 程序更新后启动新进程。

## [0.2.59] - 2026-10-20

- 将 DeepAgents 固定升级至 0.7.28，适配原生递归删除、Skills middleware、手动上下文压缩等运行时行为，并补充兼容性与权限回归测试。

## [0.2.58] - 2026-10-20

- 完善 MCP 常驻连接生命周期管理：在 MCP 设置页查看连接归属、状态、健康度及活跃 Run/调用数，并可关闭单条或全部连接；关闭时先停止分配新 Run，待活跃运行结束后再退出。
- 完善 stdio MCP 生命周期：同一项目、作用域和配置的 session 跨 Run 复用，默认以单并发调用；Run 取消只清理自身 pending 调用。配置或 refs 变化时旧 session 进入 draining，等待活跃 Run 完成后关闭并由下一次 Run 启动新 session；增加空闲回收和应用退出清理。HTTP/SSE MCP 仍按 Run 创建和释放连接。

## [0.2.57] - 2026-10-18

- 完善 stdio MCP session 跨 Run 复用生命周期。
- 修复遗留嵌入会话引用已删除应用时阻止 Web 服务启动的问题。
- 将桌面安装版 Runtime 后端端口调整为 `8767`，开发版继续使用 `8765`。

## [0.2.52] - 2026-10-03

- 调整 macOS 安装包和开发模式图标的视觉留白，使 HydroAgent 在 Dock 和安装包中与系统应用保持一致的视觉尺寸；Windows 安装图标保持不变。

## [0.2.51] - 2026-10-03

- 修复 ClamAV 安装包动态库未被复制的问题，确保 `clamd`、`clamdscan` 和 `freshclam` 在 macOS 安装包中可正常启动和扫描附件。

## [0.2.50] - 2026-10-03

- 修复 macOS 发布构建：对安装包内的 ClamAV 动态库和可执行文件使用 Developer ID、Hardened Runtime 与安全时间戳签名，确保 Apple 公证通过。

## [0.2.49] - 2026-10-03

- 非图片附件扫描改为优先复用常驻 ClamAV `clamd`，开发环境和 macOS 安装包均自动管理扫描服务，降低重复加载病毒库造成的上传延迟。
- macOS 安装包携带 `clamd`、`clamdscan`、`clamscan`、`freshclam`、动态库和病毒库，并在用户数据目录生成隔离配置。

## [0.2.48] - 2026-10-02

- 加固附件处理链路：对附件搜索数量、文本字符数、处理耗时、视频时间范围和 ffmpeg 输出实施有界控制，并对同一附件解析增加并发去重，降低资源耗尽和重复执行风险。
- 补齐视频解析 provider 的 SSE、JSON 和错误响应覆盖，完善视频音频抽取与缓存复用测试，附件第一阶段自动化冒烟和专项回归通过。
- 同步开发与安装版用户数据目录隔离方案及附件处理设计文档。

## [0.2.47] - 2026-09-30

- 完成 IM 可靠性补充：飞书投递错误按限流、暂时不可用、认证、无效请求和未知错误分类，认证与无效请求不再重复重试，限流保留 Retry-After，并在诊断接口中提供错误类别统计。
- 扩大发行测量：区分构建环境依赖与 PyInstaller 归档依赖，记录归档内许可证/版权文件证据，并覆盖空 IM 配置与双 channel 运行场景。
- 补齐 S6-2、S6-3 自动化检查，保持 S6-4、钉钉/企业微信及其他延期专项暂缓。

## [0.2.46] - 2026-09-28

- 完成 S4c 音频与视频附件闭环：桌面端支持常见音视频附件的受控播放，飞书入站执行隔离下载、扫描、配额和跨 endpoint 转发；AVI/MOV/MKV、OPUS/OGG 等非 MP4 媒体按通用文件类型安全投递，避免平台类型不匹配。
- S4c 验收完成：后端虚拟环境全量测试 `813 passed`，Windows Defender 扫描器可用性已确认，真实飞书私聊和群聊音视频场景通过；暂不执行真实容器、媒体流、时长探测及音视频内容理解。

## [0.2.45] - 2026-09-22

- 新增定时任务：到点自动跑一轮对话，结果留在任务自己的聊天里。在「设置 → 定时任务」新建，也可以从项目菜单或某个聊天的菜单直接加；一个聊天最多挂一个任务。
- 侧栏会话标题右侧有一个小钟表，颜色就是开关状态（开着=主题色、关着=灰、等你批准或上次失败=警告色），点一下即可启停。
- 新建、编辑、查看任务都在同一个弹窗里完成，不再跳到设置页；新建时可以「新建一个聊天」或挂到已有聊天上。
- 聊天归档后它的任务自动停用（任务保留），删除聊天或项目会连带删除其任务；任务正在跑时「立即运行」会被拒绝，而不是排队再跑一轮。
- 删除与归档确认框、任务弹窗补齐键盘操作：打开时焦点进入弹窗、Tab 在弹窗内循环、Esc 关闭并把焦点还回去。
- 修复模型回复没有可见正文时仍留下「空行 + 机器人图标」的轮次。

## [0.2.44] - 2026-09-21

- macOS 发行物完成 Apple Developer ID 签名与 notarization：`release.yml` 的 macOS 任务从受保护的 secrets 读取 Developer ID Application 证书和 App Store Connect API Key，构建时签名、公证并装订 `.app`，随后单独公证和装订磁盘映像（Tauri 对 DMG 只签名、不公证），最后校验 `.app` 与 updater 归档内的 `.app` 都带 Developer ID 签名、已装订票据并通过 Gatekeeper 评估。缺任一签名凭据时任务直接失败，不再产出未签名的 macOS 发行物。
- 新增 `frontend/src-tauri/entitlements.plist`：Runtime sidecar 由 PyInstaller `--onefile` 打包，启动时把 Python 运行时与扩展模块解压到临时目录再加载，这些解压产物不带代码签名，因此在 hardened runtime 下必须放宽 library validation，否则 sidecar 无法启动。该文件只声明这一项例外，后续只在签名构建确实失败时才增加。
- 新增 `validate` 手动发布模式：只构建、上传 artifact 并跑完全部签名与校验，不触发任何发布动作，用于在打 tag 之前验证构建链路。
- macOS 构建后新增签名 sidecar 的启动冒烟测试：hardened runtime 标志固化在代码签名中，因此在 CI 上直接拉起已签名的 sidecar 并等待 `/health`，与用户 Mac 上受到的 library validation 约束一致，避免出现「发版成功但用户后端起不来」。
- 下载页把安装帮助入口从页脚移到发行卡片上方：被 Gatekeeper 或 SmartScreen 拦截的用户不必先滚过全部版本历史才能找到放行步骤。
- macOS 安装帮助页更新为「当前发行包已完成签名与 notarization，正常安装后可直接打开」，并说明已签名并公证的包不应再出现「已损坏，无法打开」。
- 文档对齐：`docs/HydroAgent-跨平台内测发布计划.md` 标注其「macOS 暂不做 Developer ID 签名和 notarization」的描述已失效，仅保留为当时的历史决策记录。
- 版本号升级到 `0.2.44`。

## [0.2.43] - 2026-09-20

- 模型能力可以自动探测并恢复：端点公布模态列表时读取 `architecture.input_modalities`（OpenRouter）或 `input_modalities`（sensenova），未公布时回退到 provider 包的内置 profile 表；两个来源都不知道的模型保持 `未知`，不会被写成「不支持」。能力编辑器的 `Auto` 动作（`POST /model-profiles/{id}/model-capabilities/auto`）可把单个模型交回探测，并在探测知道时恢复其视觉支持；手动设定的值不会被刷新覆盖，每行标注来源（自动探测 / 手动 / 未知）。
- 视觉输入按三态声明：`支持` / `不支持` / `未知`，设置页与输入框都可修改。只有 `支持` 会把图片内联发给模型；`不支持` 与 `未知` 只发文字说明并把本轮引用交给已加载的 MCP 工具，由工具执行时读取原图。端点在同一次模型调用内把问题明确指为图片时，`支持` 会降级重试一次并记录降级原因。
- 新增请求协议探测 `POST /model-profiles/models/detect-protocol`：以空 JSON body 探测端点提供 `chat/completions` 还是 `responses`，不发起模型请求、不消耗 token；无法安全判定时报告 `undetermined` 而不是猜测。
- 新增持久化的 `run.status` 事件：服务层在写入 `running` 之后、调用 Adapter 之前记录，审批恢复时再记一次。前端据此把 `queued` / `resolving` / `resuming` 推进为 `running`，不再等首个 token；不覆盖待审批、终态或其他活动 Run，缺少该事件的服务由非空助手增量兜底推进。该事件走标准 SSE sequence，支持断线回放与 event-log 查询，不进入正文、不算工具副作用。
- 修复挂载目录（`/skills/`、`/conversation_history/`）的 `grep` / `agrep` 在输出解析或解码异常时伪装成「无匹配」或直接中止 Run：现在返回明确的搜索失败结果并记录异常堆栈，审批中断与取消等控制流异常仍原样传播。
- 修复新会话输入第一个字后网页能力被自动关闭：会话读路径回落到配置的默认值，写路径却从空状态播种，于是首次输入就丢掉了 `webCapabilityDefaults`，Web 搜索对每个新会话都被静默关掉。
- 修复 MCP 服务器在配置未改动时丢失已发现的工具目录：表单、JSON 编辑器和文档导入三条保存路径无条件删除 discovery 记录，导致打开服务器点保存后目录消失、必须手动刷新。现在四条保存路径统一按配置指纹判断，只有配置真的变化才作废；改动配置仍会作废，删除服务器仍会清除记录。
- 修复上游 provider 包尚未收录的模型名（例如中转端点上的 `gpt-5.6-*`）在内置 profile 表查询中返回 `None` 时，视觉能力停留在 `未知`：这是预期行为（两个来源都不知道即未知），相关测试改为断言表内长期存在的模型名，不再测试已安装依赖的内容。
- 文档对齐：修正设计说明中「预览区识图门控依赖 MCP 目录」的过时描述（现在只读模型的视觉状态）；在实现与持久化边界中记录图片附件/视觉输入链路与 `run.status`；API 清单补上 `detect-protocol` 路由、补全 SSE kind 列表并更新复核日期。
- 版本号升级到 `0.2.43`。

## [0.2.42] - 2026-09-19

- 新增 macOS 和 Windows 安装帮助页，并从下载页提供入口。
- 补充 macOS 首次启动拦截、未签名内测包处理，以及 Windows 浏览器“保留/删除”和 SmartScreen 处理说明。
- 修复 Anthropic 标准流混入 `context_management` 字典时的兼容问题，避免 Claude 中转端点因 `model_dump()` 类型不匹配运行失败。
- 版本号升级到 `0.2.42`。

## [0.2.41] - 2026-09-18

- 修复会话内消息越多、每次更新越慢的问题：`ChatMarkdown`、`MessageView`、`RunTimeline` 加 `memo`，并让传入的回调保持稳定身份（App 的引用/图片回调、工作台按消息 id 缓存的编辑回调、`RunTimeline` 的 `onOpenPath`），父级每次渲染不再重新解析全部 markdown。真机同口径实测：10/50/150 条助手消息时最坏长任务由 163/494/923ms 降到 0/117/162ms；切主题的全应用重绘由 286/728/1439/3135ms 降到 96/226/420/633ms。
- 安装包与卸载程序改用应用图标：为 NSIS 配置 `installerIcon` / `uninstallerIcon`。此前未配置时回退到 NSIS 默认图标，setup.exe、安装向导与卸载程序的图标与应用图标（青绿渐变圆角 H 标记）不一致。
- 版本号升级到 `0.2.41`。

## [0.2.40] - 2026-09-18

- 助手正文按 GFM 渲染：标题、列表、表格和围栏代码块（带语言标签与复制），用户消息保持纯文本气泡。
- 一轮成为 `用户 → 推理行 → 工具行* → 正文` 的时间线，取代原先的独立事件日志视图：工具行显示状态、耗时、路径与错误，行本身可收展，文件类工具带有界结果卡片（4000 字符 / 40 行 / 读取预览 12 行，超出标注 `truncated`）。
- 推理以可折叠的「已思考」行披露，并与助手正文彻底分流：openai 兼容端点由 SSE 旁路恢复被客户端丢弃的字段，anthropic 与 gemini 走内容块兜底；推理不进入助手正文。
- 长回复流式渲染只重解析不稳定的尾部（冻结已完成的块），避免每次增量都重绘整篇。
- 滚动保持阅读位置：视口上方内容长高不再把阅读位置往下拖，底部悬浮按钮可一键回到最新并恢复跟随，点开某行时该行停在指针下。
- 新增「对话显示」偏好（设置 → 外观）：标准模式跟随运行中的任务自动展开过程，紧凑模式保持收起。
- 工具改过文件后，预览区自行重读文件树与已打开的文件标签，不覆盖未保存的编辑，也不折叠已展开的目录。
- 新会话默认启用网页搜索，可在设置 → 网页访问 →「新会话默认」按能力开关。
- 去掉侧栏品牌行多余的「本地」标记。
- 五轮审查的修正：列表与缩进围栏的流式渲染与定稿一致、推理先于其后的正文发布、工具卡片内容按参数摘要同等规则脱敏、过程行与行折叠头统一字号。
- 不再把普通的斜杠分隔文本当作文件或目录链接：只有 URL、显式 markdown/代码引用、已知后缀、以斜杠结尾的目录和锚定的文件系统路径保持可点击。
- 更换默认应用/快捷方式图标为青绿渐变圆角 H 标记，并从侧栏标题去掉 H，使该行只保留文字。
- 版本号升级到 `0.2.40`。

## [0.2.39] - 2026-09-16

- 修复 Windows 升级时偶发安装器提示 app.exe 尚未退出的问题：启动安装器前先停止 Runtime sidecar，并短暂等待继承的进程句柄释放。
- 退出前等待仅应用于 Windows；macOS 直接替换应用包，不引入额外延迟。
- 版本号升级到 `0.2.39`。

## [0.2.38] - 2026-09-16

- Recover Stop and the event log when a Run cancellation hangs: cancellation is recorded before joining the worker, adapter close times out, the frontend clears a stuck stopping state, ends a stalled SSE stream, and settles the thinking placeholder when approval is required.
- Preview and save GBK/GB18030/UTF-16 text files in their original encoding instead of failing on the previous UTF-8-only resource APIs.
- Keep download-page platform badges from overflowing long labels such as UPDATER.
- Fill the updater manifest `notes` from the CHANGELOG section of the released version.
- Bump release version to `0.2.38`.

## [0.2.37] - 2026-09-16

- Publish the first signed update on the HydroAgent updater channel so 0.2.36 installations can upgrade in-app.
- Bump release version to `0.2.37`.

## [0.2.36] - 2026-09-16

- Rename the shipped product identity from HyperAgent to HydroAgent. The app identifier, data directory, environment variables, request-token header, sidecar, updater URL, and OSS prefix are now defined in product.config.json. Existing local .hyperagent profiles are adopted into .hydroagent on first launch. GitHub updater variables now point at the hydroagent OSS prefix. The GitHub repository is now ynzys/HydroAgent; the old HyperAgent URL redirects.
- Show Hydro Desktop only in the sidebar brand; the window title, installer, download artifacts, and updater stay HydroAgent.
- Clear stale Tauri debug caches after a checkout folder rename so local start/stop scripts stay on this repo.
- Bump release version to `0.2.36`.

## [0.2.35] - 2026-09-14

- Add explicit `@agent` delegation: in delegate mode the composer completes `@` mentions from the selected Agents, and the mentioned specialist is frozen on the Run so the coordinator must hand the request to it.
- Reject an explicit Agent outside delegate mode, when it is not selected for the Run, or when it changes after a Run is already queued.
- Fix a data-loss bug where terminal Runs compacted after the retention window had their assistant text deleted instead of merged, so reopening an old conversation showed only the tool log; adjacent assistant deltas now merge into one `assistant.segment` event that keeps its original position among the tool events.
- Publish `RESOLVING` for a queued Run before its worker is scheduled, so an enqueue response no longer reports an already-launched Run as queued.
- Prewarm the runtime dependency stack during backend startup instead of on the first Run.
- Accept and label `assistant.segment` frames in the Run timeline so compacted Runs stop rendering as an unknown event.
- Fix a stale `api.test.ts` assertion that expected the error code where the API surfaces the detail text.
- Bump release version to `0.2.35`.

## [0.2.34] - 2026-09-11

- Add an Agents setting for Deep Agents' default `general-purpose` worker, off by default, so ordinary chats work themselves and delegate mode only calls checked specialists.
- Persist that setting in Foundation schema 13 so installed runtimes can open databases already migrated by development builds.
- Unify the 28x16 toggle geometry so thumbs stay inside the track, and place the Agents refresh icon like Skills.
- Fix the AgentSettings catalog fixture so release typecheck includes `catalog_hash`.
- Bump release version to `0.2.34`.

## [0.2.33] - 2026-09-11

- Require Agent manifest v2 and freeze multiple delegated Agent Profiles in one Run.
- Compact the Composer Agent picker to name plus a direct-run radio and multi-select delegate checkboxes.
- Add the `hydroagent-agent-authoring` Skill for writing, installing, and selecting Agents.
- Fix Agent install errors, frontmatter diagnostics, resource labels, replacement confirmation, and delegated context/tool isolation.
- Align Agent resource-model and M5 documentation with the current direct/delegate contract.
- Bump release version to `0.2.33`.

## [0.2.32] - 2026-09-05

- Replace the redundant built-in `research-analyst` Agent with the richer `industry-intelligence` profile and merge the shared evidence-handling guidance.
- Align Agent runtime permissions, tool labels, tests, and M5 documentation.
- Bump release version to `0.2.32`.

## [0.2.31] - 2026-09-03

- Speed up normal desktop development startup by skipping the existing Runtime Sidecar build; allow an explicit `-RebuildSidecar` build when packaging needs to be refreshed.
- Make local macOS releases generate and validate both the DMG installer and the signed updater archive.
- Omit a macOS DMG card when a retained release has no version-matching installer, instead of linking its updater release to a newer DMG.
- Mark mutable updater and download-page objects as `no-cache` in the OSS resynchronization workflow.
- Bump release version to `0.2.31`.

## [0.2.30] - 2026-09-02

- Fix the macOS preview webview offset below the title bar.
- Align the documentation and progress notes to v0.2.29.
- Bump release version to `0.2.30`.

## [0.2.29] - 2026-09-02

- Bundle the built-in `research-analyst` Agent into the runtime sidecar (`--add-data` in `build-sidecar.py`); the packaged app previously reported zero built-in Agents.
- Upload `latest.json` and `download.html` with `Cache-Control: no-cache` so the CDN serves a fresh updater manifest, avoiding a stale manifest that hides the latest release.
- Bump release version to `0.2.29`.

## [0.2.28] - 2026-09-02

- Add the Agent Profile (M5) feature: a built-in `research-analyst` Agent (`AGENT.md`-defined, declares `builtin:web-access`), an `AgentManager` catalog with distribution/global/project scopes, an AgentSettings UI, and a Composer agent selector + mode, wired to `deepagents`.
- Add the macOS dmg release flow: bundle a `.dmg` manual installer alongside the updater `.app.tar.gz`, publish both on the retained download page, and require both in release verification.
- Auto-build the Runtime sidecar binary in `start-all.ps1` when it is missing or newer than the backend sources, using the project `backend\.venv`; this fixes `tauri dev` failing on a missing `externalBin` sidecar after the binaries were untracked.
- Fix macOS `tauri://localhost` CORS origin, webview link navigation, and loopback MCP proxy bypass.
- Bump release version to `0.2.28`.

## [0.2.27] - 2026-09-01

- Close the first automatic-upgrade phase with signed updater manifests, retained-release download pages, background download and recovery, persistent version-bound installation, Runtime shutdown before Windows installation, and automatic installation on application close.
- Document that public Windows `-setup.exe` downloads and updater-launched temporary `-install` executables belong to separate paths and may use different filenames.

## [0.2.26] - 2026-09-01

- Stop the Runtime sidecar in Tauri updater's Windows pre-exit hook before launching the temporary installer.

## [0.2.25] - 2026-09-01

- Label each Windows download as MSI or NSIS EXE, including retained releases that use a different installer format.

## [0.2.24] - 2026-09-01

- Build and publish only the signed Windows NSIS installer, and preserve it as the updater artifact when MSI output is also available.

## [0.2.23] - 2026-09-01

- Pass each retained updater manifest with its own command-line flag when generating the three-version download page.

## [0.2.22] - 2026-09-01

- Defer automatic update checks until the desktop UI is idle, so startup rendering and workspace loading always take priority.
- List installers for the three retained OSS releases on the download page instead of only the current release.

## [0.2.21] - 2026-09-01

- Keep the downloaded-update prompt inside Settings → Updates, with an explicit restart action and an automatic installation attempt when the application closes.

## [0.2.20] - 2026-08-31

- Persist downloaded updates with validated metadata so completed downloads survive app and page restarts, and only install when the staged version still matches the update source.
- Persist active download progress from the application root so leaving Updates does not discard the latest progress.
- Cache Cargo and pip dependencies in the release matrix, remove the redundant Rust pre-check, and validate the Tauri JSON configuration before release configuration injection.

## [0.2.19] - 2026-08-31

- Correct the release configuration JSON so all platform builds can prepare the updater configuration.

## [0.2.18] - 2026-08-31

- Persist the downloaded-update-ready state so reaching 100% reliably transitions to installation and survives leaving and returning to Updates.

## [0.2.17] - 2026-08-31

- Add consistent spacing between the update actions while reusing the shared primary button styles.

## [0.2.16] - 2026-08-31

- Install optional npm dependencies directly from the lockfile during release builds without re-resolving the Tauri plugin dependency tree.

## [0.2.15] - 2026-08-31

- Use per-machine NSIS installation to keep Windows upgrade shortcuts on the same desktop scope as the MSI installer.

## [0.2.14] - 2026-08-31

- Restore the Intel macOS Tauri CLI native binding during release builds when npm omits the optional dependency.

## [0.2.13] - 2026-08-31

- Persist download progress so returning to the Updates page restores the last known progress instead of resetting the display.
- Clear stale installing state when the application is already up to date, keeping update controls usable.
- Surface errors when installing a downloaded update from the global restart prompt.
- Use themed Updates controls and publish a branded installer download page.

## [0.2.12] - 2026-08-31

- Split the update flow into a background download (with a live progress bar and a completion event) and a separate install step, so a download keeps running after leaving the Updates page and finishes installation even from elsewhere.
- Show a global "restart to finish" prompt when an update has finished downloading, and relaunch on confirm.
- Persist the installing state across leaving the page and surface download progress; an interrupted install can be retried.
- Validate the update source URL format when saving.
- Check Rust compiles for each release platform before the long Tauri build, so platform-specific compilation errors fail fast.

## [0.2.11] - 2026-08-31

- Open the installer download page via the external URL handler and style it as a theme link, instead of a Tauri-blocked `<a target="_blank">`.
- Persist the installing state so leaving and returning to the Updates settings page shows the in-progress install instead of resetting to a fresh check while the background download continues.

## [0.2.10] - 2026-08-31

- Default the update source URL to the Aliyun OSS mirror so new installs check for updates out of the box; the Updates settings page shows the default URL and still allows changing it.
- Terminate the full Runtime sidecar process tree when the desktop app exits, fixing an orphaned `hydroagent-runtime.exe` left behind by the PyInstaller onefile bootloader after quitting.

## [0.2.9] - 2026-08-30

- Upgrade GitHub Actions to their Node 24 based major versions to clear the Node.js 20 runtime deprecation warning.
- Provide a checked-in updater plugin configuration so local `tauri dev` launches succeed without a release-injected config.
- Fix the publish job so GitHub Releases publish automatically: restrict uploaded assets to uniquely named installers, signatures and manifests, and force a non-draft release (previously multi-platform duplicate files made the upload fail and left releases in Draft).

## [0.2.8] - 2026-08-30

- Make the update source URL configurable at runtime in the Updates settings page instead of embedding it at build time, so the update host or domain can change without a new release.
- Generate an installer download index page (`download.html`) on every release, publish it alongside the updater manifest, and link it from the Updates settings page for manual downloads.
- Show the current application version in the Updates settings page.
- Publish release artifacts (updater manifest, installers, download page) to the Aliyun OSS update source under the `hydroagent/` prefix.

## [0.2.7] - 2026-08-30

- Check for signed updates automatically at desktop startup and when the Updates settings page opens, and show a settings navigation indicator when an update is available.
- Release 0.2.7 as the end-to-end verification patch for the signed auto-update pipeline from 0.2.6.
- Keep the release workflow and version metadata aligned for the 0.2.7 patch release.

## [0.2.6] - 2026-08-30

- Check out the repository in the publish job so updater-manifest generation can load its source script.
- Keep the release workflow and version metadata aligned for the 0.2.6 patch release.

## [0.2.5] - 2026-08-30

- Replace the retired GitHub Actions `macos-13` Intel runner with the supported `macos-15-intel` label.
- Keep the cross-platform release matrix and version metadata aligned for the 0.2.5 patch release.

## [0.2.4] - 2026-08-29

- Generate the Tauri updater manifest during the publish job instead of expecting it from platform builds.
- Normalize the macOS updater artifact name to avoid collisions and keep the release upload stable.
- Keep the release workflow and version metadata aligned for the 0.2.4 patch release.

## [0.2.3] - 2026-08-29

- Fix GitHub Actions updater-manifest discovery so macOS release jobs do not fail on the verification step.
- Keep the release workflow and version metadata aligned for the 0.2.3 patch release.

## [0.2.2] - 2026-08-29

- Add a cross-platform local release entrypoint for Tauri bundling and keep the Windows wrapper as a thin launcher.
- Sync release metadata and documentation with the 0.2.2 patch release.
- Keep signing and automatic updates deferred.

## [0.2.1] - 2026-08-20

- Unify UI typography, control heights, corner-radius levels, switch states, field widths, and interaction feedback across chat, sidebar, Settings, Skills, MCP, and preview surfaces.
- Localize the workspace `Local` mode label and keep the Web Access provider configuration aligned with the current DuckDuckGo/Tavily implementation.
- Align the current implementation snapshot, capability roadmap, product design notes, README, and version metadata with the shipped M2/M3/M4 capabilities and UI baseline.
- Normalize built-in Web tool names for strict OpenAI-compatible endpoints and preserve the original names in runtime events and approvals.
- Run stdio MCP servers with the selected project as their native working directory.
- Add the cross-platform beta release foundation: packaged Runtime sidecar entrypoint, Tauri bundle/updater integration, migration backups, and release CI contracts.
- UI implementation reference: `1ba6c0db`.

## [0.2.0] - 2026-08-18

- Replace the retired chat-only and project-only permission presets with Controlled access and Full access. Controlled access keeps every native tool action, command, task, and MCP call behind approval; Full access permits them directly.
- Run project agents through the local shell backend so approved commands and subagent tasks work consistently, while retaining durable approval records and project-scoped filesystem behavior.
- Make persisted Run permission summaries match the normalized runtime policy, redact common Header credentials in approval command details, and keep internal conversation-history archives out of normal workspace discovery.
- Improve approval and navigation ergonomics: scroll new approval cards into view, position sidebar menus within the viewport, and retain the current project-root guidance for native tools.

## [0.1.7] - 2026-08-15

- Complete the M3 MCP integration foundation: scoped server management, standard JSON import, stdio/SSE/Streamable HTTP transports, trusted Run-time loading, approval, cancellation cleanup, and Timeline provenance.
- Add first-class image attachments and declared model vision input, including paste/upload, right-rail preview and recognition, safe model-format fallback, and bounded local attachment storage.
- Revalidate attachment images before display and clearly surface unavailable local attachment data instead of showing stale cached thumbnails.

## [0.1.6] - 2026-08-13

- Complete the M2 Skill extension mechanism: discover, install, edit, refresh, delete, and run standard directory-based Skills.
- Add Global/Project Skill scope management in Settings and explicit scoped Skill selection in the composer.
- Load Skills from live installation directories, record `skill_sources.v1` audits and `skill.loaded` events, and remove per-Run Skill snapshot I/O.
- Harden Skill installation and discovery against Git credentials, `.git` metadata, Windows junctions, stale project responses, and concurrent replacement.
- Record the ten-dimension M2 review and align the roadmap to M3 web research.

## [0.1.5] - 2026-08-11

- Align the current side-effect Run event taxonomy between backend persistence and frontend display rules.
- Clarify that public Run permission summaries come from the dedicated per-Run permission policy snapshot.
- Add API contract coverage for reserved capability snapshot events and divergent internal capability metadata.

## [0.1.4] - 2026-08-11

- Stabilize Run/Event/Approval public contracts ahead of the foundation review.
- Add side-effect event counting so ordinary chats stay lightweight while tool and approval runs keep durable event logs.
- Preserve a lightweight Run-active indicator for ordinary chat without showing a full event timeline.

## [0.1.3] - 2026-08-10

- Complete the second-priority hardening pass for the desktop runtime foundation.
- Stabilize Windows desktop startup/shutdown scripts, runtime health diagnostics, log/data-root reporting, and Tauri smoke coverage.
- Keep this release scoped to foundation hardening without changing user-facing business flows.

## [0.1.2] - 2026-08-09

- Add provider-native model discovery refresh for OpenAI-compatible, Anthropic, and Gemini profiles.
- Keep Anthropic model discovery protocol-clean: use `{base_url}/v1/models` and prompt manual entry when compatible gateways do not expose a model list.
- Preserve the existing Settings model-list behavior for provider-native profiles, including manual add/remove and cached discovered models.

## [0.1.1] - 2026-08-08

- Add native Anthropic and Gemini provider endpoint support, including custom base URLs and runtime-controlled routing.
- Unify model construction through LangChain `init_chat_model` while preserving OpenAI-compatible chat-completions and Responses modes.
- Align saved provider-native model configuration and migrations with the existing model catalog behavior.

## [0.1.0] - 2026-08-08

- Establish the first stable HydroAgent baseline as `0.1.0`.
- Align release tagging around the annotated Git tag `v0.1.0`.
- Treat this release as the starting point for future patch and minor version increments.
