# HyperAgent 身份调整方案

## 文档状态

- 状态：代码与仓库内配置已按身份决策实施，远端账号/备案/正式发行配置待部署。
- 工作分支：`HyperAgent`。
- 对照基线：仓库 `master` 分支。
- 范围：应用品牌、桌面端、开发运行环境、Web 发行版、Android/iOS App、文案与设计/使用文档。

本文记录身份决策、实现范围和验收标准。应用身份已切换为 HyperAgent，法律运营主体及备案材料仍待负责人确认。

## 当前基线

当前产品身份集中配置在根目录 `product.config.json`，部分平台和发布流程维护各自的平台配置。

| 项目 | `master` 当前值 | 调整时需要处理 |
| --- | --- | --- |
| 产品显示名 | `HyperAgent` | 已统一为 HyperAgent |
| 产品 slug 与环境变量 | `hyperagent`、`HYPERAGENT_` | 已切换到独立命名空间 |
| 桌面应用标识符 | `com.hyperagent.desktop` | 已设置，与 HydroAgent 的标识符分开 |
| 桌面和项目数据目录 | `.hyperagent` | 已设置，不自动读取或迁移 `.hydroagent` |
| 桌面 Runtime 与端口 | `hyperagent-runtime`、8865–8868/8870/7273–7274 | 已使用独立 sidecar 名和端口 |
| 更新通道 | `https://hdupdate.myseek.fun/hyperagent/latest.json` | 已配置独立清单路径与专用更新签名公钥 |
| Android/iOS 应用标识符 | `com.hyperagent.mobile` | 已写入 Capacitor、Android/iOS 校验配置 |
| Web Linux 安装身份 | `/opt/hyperagent-web`、`/etc/hyperagent-web`、`/var/lib/hyperagent-web`、`hyperagent-web.service` | 已设置独立安装目录、数据目录和 systemd 服务 |
| 官网和发行前缀 | `/hyperagent/`、OSS 前缀 `hyperagent` | 已改为 HyperAgent 的下载和发行路径 |
| GitHub 代码主页 | `https://github.com/hydroCoderClaud/HyperAgent` | 已更新运行时 User-Agent 中的代码主页 |
| 备案主体与申报材料 | 需由公司确认 | 待核实，不在仓库代码中臆定 |

此前对 `master` 已跟踪文本文件检索 `HydroAgent`、`hydroagent`、`hydro_agent` 和 `hydro-agent`，初步命中 257 个文件。该数字用于说明影响面，不能直接视为应修改文件数。测试、历史设计、归档文档、协议字段和兼容配置都需要单独判断。

## 身份决策矩阵

身份实现采用以下技术值。法律与备案相关字段仍待公司确认。

| 决策项 | 需确认的内容 |
| --- | --- |
| 法律与运营主体 | App 备案主体、软件著作权/商标主体、官网和隐私政策所列主体 |
| 产品展示名 | `HyperAgent`，所有平台统一 |
| 标识符 | 桌面 `com.hyperagent.desktop`，移动端 `com.hyperagent.mobile` |
| 数据路径 | `.hyperagent`，与 HydroAgent `.hydroagent` 分开，不自动导入旧产品数据 |
| 开发配置 | `HYPERAGENT_` 前缀，Runtime 与 Web 端口独立 |
| 网络与发行 | 更新/下载路径 `/hyperagent/`，OSS 前缀 `hyperagent`，代码主页为目标组织仓库 |
| 更新签名 | 生成 HyperAgent 专用 Tauri updater key pair，私钥不入库 |
| 发布通道 | 沿用版本号规则，目标仓库独立保存标签、Release 和 OSS 发行前缀 |

## 调整原则

### 用户可见品牌

将产品名、图标、窗口标题、应用列表名称、下载文件名、页面标题、登录页、帮助文案、错误提示、系统提示词、安装说明和发布产物展示统一为 HyperAgent。平台文案可带 Windows、macOS、Web 或 Android 等限定词，但主品牌保持一致。

### 技术兼容标识

用户可见的名字与程序协议标识分开处理。环境变量、HTTP 请求头、事件名、文件格式标识、localStorage 键、Runtime 包导入名、服务名、数据目录、安装注册信息、更新端点和下载路径可能被已有用户配置、项目资源、自动化脚本或已安装版本依赖。

对于每个技术标识，应明确选择“保持原值”“新旧双读/双写后迁移”“增加兼容别名”或“新版本切换并提供迁移”。没有对应迁移和验证时，不删除旧入口。

### 历史记录

发布历史和归档决策记录按当时事实保留。当前仍有效的使用文档和设计规范更新为 HyperAgent。`CHANGELOG.md` 通过新增条目记录本次身份调整，不改写旧版本的产品名和发布事实。

## 按产品面整理的工作范围

### 1. 应用程序身份

- 以 `product.config.json` 作为可统一字段的主要来源，检查 `productName`、`displayName`、`slug`、`appIdentifier`、图标路径、sidecar 名称、日志名和默认更新地址。
- 同步检查 `backend/app/product.py`、`frontend/src-tauri/tauri.conf.json`、前端页面标题、manifest、favicon、About 页面、启动器和发布脚本中复制维护的身份字段。
- 检查运行时系统提示词、日志前缀、窗口标题、错误提示、通知和下载提示中的当前产品名。
- 为任何不能统一到公共配置的字段记录具体原因和测试位置，避免出现页面显示 HyperAgent、安装包仍显示 HydroAgent 的混合状态。

### 2. 安装运行用户目录与安装包身份

- 核对 Windows 用户数据位置、macOS Application Support/容器路径、项目内 `.hydroagent` 目录、日志目录、安装来源记录和临时文件前缀。
- HyperAgent 使用 `.hyperagent`，不采用 HydroAgent 的 `.hydroagent` 数据、项目状态或安装来源记录。旧 HydroAgent 实例可继续使用原目录和端口。
- 迁移不得静默覆盖数据。需要定义冲突选择、迁移完成标志、备份位置、失败恢复和可重复执行行为。
- Windows 检查安装器、开始菜单项、卸载器、安装注册信息、快捷方式、安装文件名和更新器识别方式。
- macOS 检查 `.app`、`.dmg`、Dock 显示、Bundle 名称、应用标识符、签名、公证和 updater 包。
- 如果需要已有桌面用户原地升级，优先保持更新链路可识别旧安装。更换应用标识符或数据路径前，要先确定双版本共存和数据迁移方案。

### 3. 开发环境运行身份

- 检查 `scripts/start-ds.ps1`、`scripts/start-web.ps1`、其他开发启动入口的控制台标题、启动日志、前后端模式名和错误提示。
- 检查 `.env` 示例、IDE/任务配置、测试夹具、包元数据、Python distribution/import 名、前端 package 名、Cargo 配置、Runtime sidecar 文件名和本地缓存目录。
- HyperAgent 使用 `HYPERAGENT_` 环境变量，不回退读取共享主机环境中的 `HYDROAGENT_` 变量，避免两套程序串用配置。
- 本地启动、测试、构建和诊断命令要从新分支正常运行。内部技术包名可在品牌展示更新后单独评估，不因展示名更改而自动改动公开 API 或导入路径。

### 4. Windows 与 macOS 桌面版

- 检查 Windows x64 安装器名、产品显示名、卸载项、数字签名、更新 JSON、更新下载地址和发布附件名。
- 检查 macOS Apple Silicon 与 Intel 的应用名、DMG/归档名、Bundle ID、签名身份、公证、更新签名和版本页面。
- 根据 `docs/VERSIONING.md` 维护目标仓库独立的标签、版本、Release、OSS 和产物核验流程。需要在新组织仓库配置发布密钥与 OSS 凭据后才可正式发布。
- 先运行验证构建和安装/升级测试。正式发布仍须由对应正式 tag 触发，身份调整方案本身不授权发布。

### 5. Web 版本

- 检查 Web 工作区标题、浏览器标签、登录页、设置页、PWA/图标/manifest、邮件模板、访问日志、服务端提示和版本信息。
- 检查 Linux 自托管包、压缩包和解压目录、systemd unit、安装/卸载脚本、环境变量示例、服务名、日志与数据目录、容器镜像和下载页面。
- 检查官网 URL、Web 下载 URL、CSRF/CORS 来源、Cookie 配置、OAuth 回调、应用内链接、更新索引和 OSS 前缀。
- 为旧下载链接、旧更新索引和现有服务器配置定义继续服务、重定向或兼容读取的策略，并进行实际升级演练。

### 6. Android/iOS App 与备案

- 更新应用商店/系统展示名、启动图标、安装包文件名、下载页面、版本信息、隐私说明和客服/运营主体信息。
- Android 核对 `applicationId`、Manifest、资源字符串、APK 更新器、签名 keystore、版本代码和下载索引。更改 `applicationId` 后，旧包通常无法通过普通覆盖安装升级，必须按新 App 身份规划。
- iOS 核对 Bundle ID、Capacitor 配置、原生插件标识、Provisioning Profile、签名证书、TestFlight App 记录和隐私清单。Bundle ID 变化需要匹配的新 App ID 和签名配置。
- 备案前冻结应用名、运营主体、平台包名、官网/服务域名、隐私政策 URL 和图标。材料之间的名称和主体要一致。具体申报字段以届时备案平台要求为准。
- 在正式备案前，核查是否已有公开分发、测试用户、旧签名和商店记录。已有分发会影响是否可改包名以及用户升级路径。

### 7. 程序内文案、注释与测试

- 更新用户界面、提示词、说明文字、通知、日志中面向用户的产品称呼和仍有效的注释。
- 注释仅在描述现行品牌或现行行为时更新。协议说明和迁移注释应保留旧名称作为兼容语义。
- 更新因界面文案变化而失效的测试断言。测试中的协议值、历史数据、旧目录名和兼容入口应继续按行为验证，不做机械替换。
- 检查截图、快照、演示数据、错误日志样本、终端示例、JSON 示例和可访问性标签，避免可见界面遗留旧品牌。

### 8. 设计、使用和发布文档

- 更新 README、快速开始、安装说明、开发指南、Windows/macOS 安装手册、Web 自托管指南、App 使用手册、FAQ、官网和发布页。
- 更新当前有效的架构设计、产品配置说明、部署文档、备案材料模板和团队发布流程。
- 对历史设计文件名是否改名逐项判断。批量改文件名会影响 Markdown 相对链接、脚本引用和外部链接，应先检查引用并同步修正。
- 保留已发布版本说明、旧品牌决策、归档评审与 changelog 历史内容。

## 全库检索与分类

本轮按文件范围检索并处理用户界面、运行配置、发布脚本、测试和当前使用文档中的品牌命中。以下遗留命中已分类为内部兼容包名、原生插件注册标识或历史记录，不作为用户展示身份。

检索词至少包括以下形式：

- `HydroAgent`、`Hydroagent`、`hydroagent`、`HYDROAGENT`
- `hydro_agent`、`hydro-agent`、`Hydro Agent`
- `com.hydroagent`、`.hydroagent`、`hydroagent-runtime`、`hydroagent-desktop`
- `HYDROAGENT_` 环境变量、`X-HydroAgent-*` 请求头和 `hydroagent:` 事件名
- 仓库地址、更新域名、官网域名、OSS 前缀、下载 URL 和发布文件名
- 反向查找 `HyperAgent`、`hyperagent`、`HYPERAGENT`，确认既有兼容实现不会被覆盖或重复

每项命中按以下类别之一处理：

| 类别 | 默认处理 |
| --- | --- |
| 当前可见品牌 | 更新为 HyperAgent，并验证实际页面或安装产物 |
| 运行/协议/存储标识 | 保留或编写兼容迁移，完成测试后才能弃用 |
| 当前开发和发行配置 | 更新产品名、地址或产物名，并验证正常入口 |
| 测试数据和断言 | 按协议契约、预期展示或迁移行为分别更新 |
| 已发布历史与归档记录 | 保留原记录，只更新仍然有效的链接或标注 |
| 二进制、图标和打包产物 | 通过资源检查和构建产物检查，不依赖文本检索 |

完成标准是每个匹配项有处理结论，而非仓库中不再出现 `HydroAgent`。发布历史、源文档文件名、HydroAgent 数据夹测试样例和外部通道名称按历史语义保留。当前 iOS 原生插件名及 Python Runtime SDK 包名已分别调整为 HyperAgent 身份。

## 实施结果与部署前待办

- 桌面 Tauri 名称、Bundle ID、sidecar、数据目录、开发端口和 updater URL 已切换。
- updater 公钥使用新生成的 HyperAgent 专用 key。私钥保存在开发机 `C:\Users\ynzys\.tauri\hyperagent-release.key`，未加入仓库。
- Python Runtime distribution、SDK distribution、导入命名空间与 Linux Web 发行目录使用 `hyperagent-runtime` / `hyperagent_runtime`，与 HydroAgent 的 Runtime 包分开。
- 新 GitHub 仓库需配置 `TAURI_SIGNING_PRIVATE_KEY` Secret，内容来自上述私钥文件。若使用本地构建，更新 `.env.release.local` 指向该文件。
- 官网、Web、自托管 Linux、Android/iOS 下载路径及 package ID 已改为 HyperAgent 命名空间。
- 首次部署前仍需在目标域名/OSS 创建 `/hyperagent/` 路径，配置新仓库的 Android/iOS 签名密钥、Apple 签名材料、OSS 凭据和运行环境变量。
- GitHub Releases 需配置仓库变量 `HYPERAGENT_API_URL` 指向 HyperAgent 自己的 HTTPS 服务；桌面/Web 发布可不设置 `UPDATE_BASE_URL`，工作流会从 HyperAgent 更新端点推导 `/hyperagent/releases`。若设置该变量，必须指向 HyperAgent 的 `/hyperagent/releases` 路径。
- 桌面更新清单为空时，首个正式桌面 tag 从源代码版本 `0.2.103` 至少递增一个 PATCH，默认最早为 `0.2.104`。
- App 备案主体、备案名称、隐私政策和实际域名须由公司确认后提交备案。

## 实施顺序

1. 代码身份、桌面更新配置、Web 发行命名和移动端包标识已在 `HyperAgent` 分支更新。
2. 运行测试与各目标构建，核对 `HyperAgent` 与 HydroAgent 可同时运行且数据目录、服务、端口和发行路径互不覆盖。
3. 将该分支作为目标组织仓库的默认分支后，配置仓库签名、发布与 OSS 凭据。
4. 在目标网站/OSS 部署 HyperAgent 的下载页和独立 updater 清单，验证桌面更新、Android APK 更新和 Web 下载。
5. 确认公司主体和备案材料，再提交 App 备案。

## 验收清单

### 数据和安装兼容

- [ ] HyperAgent 独立安装和更新不会覆盖 HydroAgent 安装或数据。
- [ ] `.hyperagent` 与 `.hydroagent` 并存时，HyperAgent 不读取、迁移或修改 HydroAgent 文件。
- [ ] 用户显式指定的数据目录、数据库、密钥、项目文件、日志和安装来源记录保持可用。
- [ ] Windows 和 macOS 安装器、卸载信息、签名及更新包展示预期身份。

### 开发、桌面和 Web

- [ ] Windows、macOS Apple Silicon、macOS Intel 验证构建通过，产物名和应用元数据一致。
- [ ] Web 前后端测试、Linux x86_64/aarch64 打包与安装冒烟通过。
- [ ] 本地启动脚本、旧环境变量兼容、日志、安装配置和卸载脚本通过验证。
- [ ] 登录 Cookie、CSRF/CORS、OAuth、下载与更新地址在 HyperAgent 目标路径下可用。

### App 与备案

- [ ] Android APK 的 applicationId、显示名、签名和更新器检查结果一致。
- [ ] iOS IPA 的 Bundle ID、签名描述文件、版本和隐私清单检查结果一致。
- [ ] App 展示名、包名、运营主体、服务域名、隐私政策和备案材料已逐项核对。
- [ ] 若包标识符发生变化，旧用户升级、旧下载页和新旧 App 并存策略已有明确结论。

### 内容与范围

- [ ] 用户可见界面、安装帮助、网站、文档和发布产物无未经解释的旧品牌展示。
- [ ] 兼容字段、协议、数据迁移、历史发布记录和归档文档中的旧名称均有保留理由。
- [ ] 全库检索结果逐项完成分类，复查结果没有未处理项。
- [ ] 相关测试、平台构建、浏览器实际样式检查和 `git diff --check` 通过。

## 暂不在本方案中决定的事项

- 公司 App 备案主体、备案名称和隐私政策主体。
- 目标网站/OSS 实际创建与发布配置。
- 新组织仓库的签名和发布密钥配置。
- HyperAgent 正式发布的发布时间。

以上事项应由产品、运营和技术负责人确认后写入身份决策矩阵，再开始对应代码和配置修改。
