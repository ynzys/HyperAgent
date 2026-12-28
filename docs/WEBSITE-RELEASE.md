# HyperAgent 官网发布

官网是独立静态站点，采用独立版本通道。官网页面、Docker 配置、发布工作流和打包脚本随 HyperAgent 主分支的同一个发布提交提交，正式发布由 annotated tag push 触发。

The release records below document historical HydroAgent website packages. New HyperAgent releases use the `/hyperagent/website/` OSS prefix described below.

## 版本与产物

- 标签格式：`website-vX.Y.Z`，首个版本为 `website-v0.1.0`。
- 官网版本独立于桌面/Web/Android 产品版本，不改动应用版本字段。
- CI 构建并启动 Docker 镜像，检查首页、下载页、样式和图标都可访问。
- 官网发布流程先从 OSS 收集最近 3 个桌面版本的更新清单，并从对应 GitHub Release 下载 macOS DMG，再生成 Windows/macOS 独立下载页和安装帮助页。
- CI 生成 `HyperAgent-website-X.Y.Z.zip`，其中包含 `website/` 页面、生成的桌面发行页、图标、Dockerfile、Nginx 配置和 Compose 文件。
- ZIP 和 `latest.json` 发布到 GitHub Release；ZIP 上传至 `oss://<bucket>/hyperagent/website/releases/website-vX.Y.Z/`。
- OSS 固定索引 `oss://<bucket>/hyperagent/website/latest.json` 指向最新包，并设置为不缓存。
- 桌面下载页随官网包更新，链接到桌面发行 OSS 中的安装包；无需由桌面发布工作流生成官网专页。
- 官网遵循[统一保留策略](VERSIONING.md#发布产物保留策略)。GitHub 保留最新 5 个正式 Release，OSS 保留最新 3 个版本和当前清单引用的包，Git 标签永久保留。
- 官网下载页中的 Windows/macOS 入口使用稳定 OSS 地址 `https://hdupdate.myseek.fun/hyperagent/website/desktop/`。官网包发布时镜像首页、下载页和资源到该前缀；每次桌面发布成功后，独立工作流自动刷新该前缀下的三个桌面版本页和安装帮助页。

首发 `0.1.0` 已完成：tag `website-v0.1.0` 指向提交 `17c33e5ed6db7af331d2e5a400bfdd0aa7509020`，CI run `44289036105` 成功。官网包 URL 为 `https://hdupdate.myseek.fun/hydroagent/website/releases/website-v0.1.0/HydroAgent-website-0.1.0.zip`，SHA-256 为 `5ac86237eb9c05fc3ff2a9024a1f53faa0e4fca6d173e0dc3be68e4914cb985a`；OSS `latest.json` 和下载 URL 已核对。

官网 `0.1.1` 已完成发布：tag `website-v0.1.1` 指向提交 `4b7af0b81104547f65a99510b33f709c58ba8fb0`，CI run `44300217902` 成功。官网包 URL 为 `https://hdupdate.myseek.fun/hydroagent/website/releases/website-v0.1.1/HydroAgent-website-0.1.1.zip`，SHA-256 为 `556b8d9aa04c397beff406b7c201ce16461a2e4f49bc2042ac1a82476352b248`；OSS `latest.json` 与下载包大小和 SHA-256 已核验一致。

官网 `0.1.2` 已完成发布：tag `website-v0.1.2` 指向提交 `aedfaca5083dc0574eb28f678a610019d02c2b57`，CI run [44306171445](https://github.com/ynzys/HydroAgent/actions/runs/44306171445) 成功。官网包 URL 为 `https://hdupdate.myseek.fun/hydroagent/website/releases/website-v0.1.2/HydroAgent-website-0.1.2.zip`，SHA-256 为 `ca984f57511cb4f35962561c32dcdcd1eb5b7ce90b2d139b2cd0e56b47d72b4f`，大小为 20,598 字节；OSS `latest.json` 与 Release 产物信息一致。

官网 `0.1.3` 已完成发布：tag `website-v0.1.3` 指向提交 `e6535b32083b77ec3effedec3d76a913b7e8432c`，CI run [44325515697](https://github.com/ynzys/HydroAgent/actions/runs/44325515697) 成功，Docker 构建与冒烟、OSS 上传、Release 发布及保留策略清理步骤均通过。官网包 URL 为 `https://hdupdate.myseek.fun/hydroagent/website/releases/website-v0.1.3/HydroAgent-website-0.1.3.zip`，SHA-256 为 `dbbce309fdd6a97e0d206441adbebfd481fd77141001617cea4e632afe8c9c67`，大小为 231,050 字节；GitHub Release 与 OSS `latest.json` 的 URL、SHA-256 和大小一致，OSS 仅保留最近 3 个版本。

官网 `0.1.4` 已完成发布：tag `website-v0.1.4` 指向提交 `d35c7cbe5f7e5e0aa4b2df727000b2392a8fb5ee`，CI run [44691519104](https://github.com/ynzys/HydroAgent/actions/runs/44691519104) 成功，Docker 构建与冒烟、OSS 上传、Release 发布及两项保留策略清理均通过。官网包 URL 为 `https://hdupdate.myseek.fun/hydroagent/website/releases/website-v0.1.4/HydroAgent-website-0.1.4.zip`，SHA-256 为 `d6d3659f79659dcd8f70a357aacb93a864a2b9ff0360e15534182b14e30803a0`，大小为 231,050 字节；GitHub Release 与 OSS `latest.json` 的 URL、SHA-256 和大小一致，OSS 仅保留最近 3 个版本。

官网 `0.1.5` 已完成发布：tag `website-v0.1.5` 指向提交 `1d67d15e163bf01f4b8c9453e39afab302822a7c`，CI run [44710935267](https://github.com/ynzys/HydroAgent/actions/runs/44710935267) 成功，页面生成、Docker 构建与冒烟、OSS 上传、GitHub Release 发布及保留策略清理均通过。官网包 URL 为 `https://hdupdate.myseek.fun/hydroagent/website/releases/website-v0.1.5/HydroAgent-website-0.1.5.zip`，SHA-256 为 `21ca75d546f2de1e2abf8d57a233633b36748acef4aa520b5ef2ee23718c7e6f`，大小为 253,958 字节；ZIP 内包含桌面总览、Windows/macOS 独立下载页和对应安装帮助页，GitHub Release 与 OSS `latest.json` 的 URL、SHA-256 和大小一致。

官网 `0.1.6` 已完成发布：tag `website-v0.1.6` 指向提交 `4275f5e1d8f09790e63e0a4efe254753ce48b297`，CI run [45745054674](https://github.com/ynzys/HydroAgent/actions/runs/45745054674) 成功，Docker 构建与冒烟、OSS 上传、GitHub Release 发布和保留策略清理均通过。官网包 URL 为 `https://hdupdate.myseek.fun/hydroagent/website/releases/website-v0.1.6/HydroAgent-website-0.1.6.zip`，SHA-256 为 `a561f9d9f41016a7d29cf6676f5ba816c5c7698c467830d8921156bd88b447c6`，大小为 254,068 字节；ZIP 中 Windows/macOS 下载与安装帮助页的页头品牌链接已验证会回到官网首页，下载页包含桌面 `0.2.83`；OSS `latest.json` 与 Release 资产一致。

官网 `0.1.7` 已完成发布：tag `website-v0.1.7` 指向提交 `15da269fbdd095b390d3cff043b0e0824d75da40`，CI run [45952002291](https://github.com/ynzys/HydroAgent/actions/runs/45952002291) 成功，桌面清单生成、Docker 构建与冒烟、OSS 上传、GitHub Release 和保留策略清理均通过。官网包 URL 为 `https://hdupdate.myseek.fun/hydroagent/website/releases/website-v0.1.7/HydroAgent-website-0.1.7.zip`，SHA-256 为 `57353a1373e2fdb3e5db53fdc898e3a073da41957a2ce25f398a28ec56ea7aba`，大小为 254,070 字节；ZIP 内 Windows/macOS 下载页均包含桌面 `0.2.84`，OSS `latest.json` 与直接下载包的大小及 SHA-256 一致。

官网 `0.1.8` 已完成发布：tag `website-v0.1.8` 指向提交 `5e512699ee26796891316041f26b98614bb4b7e2`，CI run [45955596456](https://github.com/ynzys/HydroAgent/actions/runs/45955596456) 成功，Docker 构建与冒烟、OSS 上传、稳定网站镜像、GitHub Release 和保留策略清理均通过。官网包 URL 为 `https://hdupdate.myseek.fun/hydroagent/website/releases/website-v0.1.8/HydroAgent-website-0.1.8.zip`，SHA-256 为 `e09d958b1ae9f31e39e025bc319b687cf4a2a17d2a765232f7d7cbf9fd282d10`，大小为 254,297 字节。OSS `latest.json` 与 Release 资产一致。稳定 Windows/macOS 下载页返回 HTTP 200，均列出桌面 `0.2.84`；下载页中的稳定链接已验证，Docker 包含 `back-to-top.js` 复制项，OSS 文件返回 200。

官网 `0.1.9` 已完成发布：tag `website-v0.1.9` 指向提交 `20206e8f6d567c8a0cf54d082b1683aaf5b38c9a`，CI run [47030341315](https://github.com/ynzys/HyperAgent/actions/runs/47030341315) 成功，桌面清单生成、Docker 构建与冒烟、OSS 上传、稳定网站镜像、GitHub Release 和保留策略清理均通过。官网包 URL 为 `https://hdupdate.myseek.fun/hyperagent/website/releases/website-v0.1.9/HyperAgent-website-0.1.9.zip`，SHA-256 为 `752e20d93784d40d26a44b71db4e3a0505611f8c12b37cc06b6f53011946b207`，大小为 254,128 字节；GitHub Release 资产摘要、OSS `latest.json` 和下载包 SHA-256 一致。

官网 `0.1.10` 已完成发布：tag `website-v0.1.10` 指向提交 `294a63207313944d1e4d496b943a2bcdddf7fff4`，CI run [50182674199](https://github.com/ynzys/HyperAgent/actions/runs/50182674199) 成功，Docker 冒烟、OSS 上传、稳定网站文件发布、GitHub Release 和保留策略清理均通过。官网包 URL 为 `https://hdupdate.myseek.fun/hyperagent/website/releases/website-v0.1.10/HyperAgent-website-0.1.10.zip`，SHA-256 为 `77673247d87731d2df768c7271a7f74ebe42573f0c68badf2bb5fbb96d67eb23`，大小为 258,711 字节；隐私政策页 `https://hdupdate.myseek.fun/hyperagent/website/privacy.html` 返回 HTTP 200，发布包中包含 `website/privacy.html`。

官网 `0.1.11` 已完成发布：tag `website-v0.1.11` 指向提交 `9351f3dd0803da2dd176d097d8b7f2eec044f06c`，CI run [#51364471651](https://github.com/ynzys/HyperAgent/actions/runs/51364471651) 由 tag push 触发并成功，桌面发行页生成、Docker 构建与冒烟、OSS 上传、稳定网站文件发布、GitHub Release 和保留策略清理均通过。官网包 URL 为 `https://hdupdate.myseek.fun/hyperagent/website/releases/website-v0.1.11/HyperAgent-website-0.1.11.zip`，SHA-256 为 `3f9ec7cdd403dd983f62350de938d5cd17d1c3a929089a89dfd5d7dda1876baa`，大小为 13,145,183 字节；GitHub Release 摘要、OSS `latest.json` 与从 OSS 直接下载的 ZIP 摘要一致。首页、HyperAgent OS 产品全景页、下载页、隐私政策页、样式、脚本、演示视频及稳定桌面下载页均返回 HTTP 200；首页包含 GitHub 源码入口和新版产品全景链接，下载页保留稳定桌面与 Linux Web 发行链接。OSS 保留 `website-v0.1.9`、`website-v0.1.10` 和 `website-v0.1.11`，`website-v0.1.8` 已清理。

官网 `0.1.8` 的桌面下载入口使用稳定 OSS 地址 `https://hdupdate.myseek.fun/hydroagent/website/desktop/`。每次桌面发布成功后，`Refresh stable desktop download pages` 工作流会自动重建并上传最近三个桌面版本和安装帮助页，无需重新发布官网 Docker 包。

官网 `0.1.12` 已完成发布：tag `website-v0.1.12` 指向提交 `3a6f7a8debfd1659cafe901d21b179bc351629cd`，CI run [#51375975767](https://github.com/ynzys/HyperAgent/actions/runs/51375975767) 由 tag push 触发并成功，桌面发行页生成、Docker 构建与冒烟、OSS 上传、稳定网站文件发布、GitHub Release 和保留策略清理均通过。官网包 URL 为 `https://hdupdate.myseek.fun/hyperagent/website/releases/website-v0.1.12/HyperAgent-website-0.1.12.zip`，SHA-256 为 `6e8a66b4397c5adcbc902143a119b742737aef1917f86cdef2e3e7c150787ed7`，大小为 13,145,577 字节；GitHub Release、OSS `latest.json` 与从 OSS 和 GitHub 下载的 ZIP 大小及摘要一致。首页、HyperAgent OS 产品全景页、下载页、隐私政策页、样式和稳定桌面下载页均返回 HTTP 200；首页及全站顶部导航包含新版 Web 演示入口。OSS 保留 `website-v0.1.10`、`website-v0.1.11` 和 `website-v0.1.12`，`website-v0.1.9` 已清理。

官网 `0.1.13` 已完成发布：tag `website-v0.1.13` 指向提交 `cca43dc3ea9631493376178501f60a04bcd62361`，CI run [#51586844265](https://github.com/ynzys/HyperAgent/actions/runs/51586844265) 由 tag push 触发并成功，桌面发行页生成、Docker 构建与冒烟、OSS 上传、稳定网站文件发布、GitHub Release 和保留策略清理均通过。官网包 URL 为 `https://hdupdate.myseek.fun/hyperagent/website/releases/website-v0.1.13/HyperAgent-website-0.1.13.zip`，SHA-256 为 `1e50afc41dbaa224ce9ac5af8aae14807c03e47a2022c3b57831d878591a199a`，大小为 13,498,884 字节；GitHub Release 资产摘要、OSS `latest.json` 与从 OSS 下载的 ZIP 大小及摘要一致，ZIP 包含案例页及全部七个案例素材。首页、案例页、样式、产品全景页、桌面下载页、隐私政策和七个案例素材均返回 HTTP 200；案例页保持客户名称与敏感组织信息匿名，并包含以 HyperAgent 为核心的总体架构与最新连接线样式。OSS 保留 `website-v0.1.11`、`website-v0.1.12` 和 `website-v0.1.13`，`website-v0.1.10` 已由发布工作流清理。

官网 `0.1.14` 发布取消：tag `website-v0.1.14` 指向提交 `998fa27ac4fd2d336251dce98d1ed1bc3d5b976b`，CI run [#51589571476](https://github.com/ynzys/HyperAgent/actions/runs/51589571476) 由 tag push 触发；页面生成、桌面发行页生成、发布包校验、Docker 构建与冒烟等前序步骤成功，但网站包上传 OSS 时长时间无响应，发布运行被取消。未生成 GitHub Release 或更新 OSS 索引，当前稳定版本仍为 `0.1.13`。`website-v0.1.14` 标签已占用，不得复用。

官网 `0.1.15` 已完成发布：tag `website-v0.1.15` 指向提交 `ad809b1d5ec8e000bb5e354bd6f321cfe6605d83`，CI run [#51593282095](https://github.com/ynzys/HyperAgent/actions/runs/51593282095) 由 tag push 触发并成功，页面生成、桌面发行页生成、发布包校验、Docker 构建与冒烟、OSS 上传、稳定网站文件发布、GitHub Release 和保留策略清理均通过。官网包 URL 为 `https://hdupdate.myseek.fun/hyperagent/website/releases/website-v0.1.15/HyperAgent-website-0.1.15.zip`，SHA-256 为 `0d898a255df6b0d68bf211b2691cd2d51abde40ccaca4eb1e135ab5f0adcde98`，大小为 13,498,800 字节；GitHub Release 与 OSS 的 ZIP 下载后摘要及大小一致，两份 `latest.json` 逐字节一致且均指向 `0.1.15`。首页、HyperAgent OS 产品全景页、项目案例页、下载页和隐私政策页均返回 HTTP 200，页脚已移除“为真实项目而构建。”标语，两份样式文件均包含新的三列页脚布局。OSS 源站保留 `website-v0.1.12`、`website-v0.1.13` 和 `website-v0.1.15`，`website-v0.1.11` 已由发布工作流清理。

## 发布步骤

1. 检查工作区、目标标签和待发布差异；官网发布只包含官网与官网发布流程所需文件。
2. 运行 `backend\.venv\Scripts\python.exe -m pytest backend\tests\test_prune_oss_website_releases.py`、`docker compose -f website/compose.yaml config` 和 `git diff --check`。
3. 更新本文档和 `docs/VERSIONING.md` 中官网当前版本与状态，提交发布流程及页面改动。
4. 将发布提交推送到 HyperAgent 仓库默认分支，在该提交上创建并推送 annotated tag：

   ```powershell
   git tag -a website-vX.Y.Z RELEASE_COMMIT -m "HyperAgent Website X.Y.Z"
   git push origin website-vX.Y.Z
   ```

5. 核对远端 tag 指向发布提交，跟踪 `Website Release` workflow 到结束。
6. CI 成功后核对 GitHub Release 的 ZIP 和索引文件，核对 OSS 版本目录、`latest.json` 与 ZIP SHA-256，再确认 OSS 仅保留最新 3 个版本。

工作流使用仓库变量 `OSS_ENDPOINT`、`OSS_REGION`、`OSS_BUCKET`、`UPDATE_BASE_URL`，以及密钥 `OSS_ACCESS_KEY_ID`、`OSS_ACCESS_KEY_SECRET`。`UPDATE_BASE_URL` 应指向 HyperAgent 的 `/hyperagent/releases`，未配置时工作流从产品更新地址推导；若变量仍指向 HydroAgent 路径，工作流会拒绝发布。

## Linux Docker 部署与升级

从 `latest.json` 读取最新版本包 URL，下载并解压：

```sh
curl -fsS https://hdupdate.myseek.fun/hyperagent/website/latest.json
unzip HyperAgent-website-X.Y.Z.zip
cd website
docker compose up -d --build
```

默认监听 TCP `8080`。域名对外提供服务时，在云防火墙开放端口，并通过 Nginx、Caddy 或云负载均衡器配置 HTTPS。后续版本替换官网目录后再次执行 `docker compose up -d --build`。运行状态与日志可用 `docker compose ps` 和 `docker compose logs -f` 检查。
