# HydroAgent Web Linux 部署与兼容性

## 当前发行基线

原生 Web 部署包支持 Linux x86_64 和 aarch64，要求：

- Python 3.11 或更高版本；
- Python `venv` 模块（Debian/Ubuntu 通常来自 `python3-venv`）；
- Python `ensurepip`（Debian/Ubuntu 需要安装与 Python 版本匹配的 `python3.X-venv`，例如 `python3.12-venv`）；
- systemd；
- SQLite 3.35 或更高版本（由 Python 的 `sqlite3` 模块提供）。

Node.js 只在构建前端时使用，安装运行 Web 服务不需要 Node.js。FFmpeg 由现有 Python 依赖提供；ClamAV 仍是可选的宿主机能力。

## 发行内容

运行 `python scripts/build-web-release.py --architecture x86_64` 或 `--architecture aarch64` 会先构建 `frontend/dist`，然后生成：

```text
.build/web-release/hydroagent-web-<version>-linux-x86_64.tar.gz
```

归档包含 Python Web 后端、生产前端静态资源、公共 Runtime SDK、systemd unit、配置模板和安装脚本。Web API、Web 管理界面和 Agent Service 网关在同一个 Python 服务进程中运行。

## GitHub CI 发布

`.github/workflows/web-linux-package.yml` 用于 PR 和手动验证。共享的 `.github/workflows/web-ci-tests.yml` 会先运行完整前端测试与 Web 构建、完整后端测试和依赖一致性检查；随后 x86_64、aarch64 原生 runner 分别构建包，从最终 tar.gz 解包后安装包内 Python 依赖，执行 `pip check` 和 Web UI/API/Agent Service 冒烟测试，再上传两个 Actions artifact。它不会发布 GitHub Release 或修改 OSS。

正式发布使用独立的 `.github/workflows/web-release.yml`，避免触发桌面版的 Tauri 发布链。创建并推送 `web-v<版本>` 标签后，CI 会先运行共享功能测试，再在 Ubuntu 22.04 x86_64 和 Ubuntu 24.04 aarch64 原生 runner 上构建、检查服务器依赖、解包发行归档、安装目标端 Python 依赖并执行依赖一致性与 Web UI/API/Agent Service 网关冒烟测试，然后：

- 将 x86_64、aarch64 两个归档上传为 GitHub Release 资产；
- 将归档上传到 `hydroagent/web/releases/<标签>/`；
- 将当前 Web 版本清单上传到 `hydroagent/web/latest.json`。

命名约定如下：桌面发行继续使用 `v<版本>`，Web Linux 发行使用 `web-v<版本>`；归档名称为 `hydroagent-web-<版本>-linux-x86_64.tar.gz` 或 `hydroagent-web-<版本>-linux-aarch64.tar.gz`。两种标签属于不同发布通道，即使它们暂时共享同一个源代码版本号，也不会互相覆盖 GitHub Release 或 OSS 对象。

OSS 发布使用仓库已有的 `OSS_ENDPOINT`、`OSS_REGION`、`OSS_BUCKET` 变量，以及 `OSS_ACCESS_KEY_ID`、`OSS_ACCESS_KEY_SECRET` 密钥。普通分支 push 不会发布 OSS；手动运行 workflow 时必须显式勾选 `publish_oss`。

示例：

```bash
git tag web-v0.2.52
git push origin web-v0.2.52
```

桌面版继续使用 `v<版本>` 标签和现有 `release.yml`，两套发布链互不触发。

## 安装和目录

```bash
tar -xzf hydroagent-web-<version>-linux-x86_64.tar.gz
cd hydroagent-web-<version>-linux-x86_64
./check-server.sh
sudo ./install.sh
systemctl status hydroagent-web
```

安装后：

- 程序：`/opt/hydroagent-web`；
- 配置：`/etc/hydroagent-web/web.env`；
- 数据和 HydroAgent 自己管理的 `.env`：`/var/lib/hydroagent-web/data`；
- 服务端项目根目录：`/var/lib/hydroagent-web/projects`；
- 日志：`/var/log/hydroagent-web`。

生产 Web 服务需要允许额外受信任的 HTTPS 客户端来源时，在 `web.env` 中设置精确来源列表，例如 `HYDROAGENT_WEB_CSRF_ORIGINS=https://mobile.example.com`。多个来源用逗号分隔；这些来源同时用于 CORS 与登录 CSRF 校验，不接受路径、通配符或 HTTP 来源。

首次部署可在 `web.env` 配置服务端商户 API Key：

```bash
HYDROAGENT_PAYHYDRO_API_KEY=<PayHydro 商户 API Key>
```

默认支付接口为 `https://pay.hydrocoder.com/api/v1`；自托管网关可用 `HYDROAGENT_PAYHYDRO_BASE_URL` 覆盖。默认充值档位为 1、5、10、20、50、100 元；可用逗号分隔的分金额列表通过 `HYDROAGENT_PAYHYDRO_TOPUP_AMOUNTS_FEN` 调整。API Key 只由 HydroAgent 后端读取。服务启动后，管理员也可在“用户与计费 > Token 费用 > 扫码充值服务”中配置、查看、复制或清除 API Key，并修改 HTTPS 服务地址；该页面仅管理员可访问，后台配置立即生效。通过 `web.env` 修改时仍需重启 `hydroagent-web`。

默认监听 `127.0.0.1:8766`。对外提供服务时，需要由运维人员增加反向代理、HTTPS 和访问控制。当前 Web 模式仍然是受控部署形态，尚未提供公网多用户登录与资源 owner 隔离。

## 与桌面发行的关系

Linux Web 包不使用 Tauri、Rust 或桌面 Runtime sidecar，也不修改现有 Windows/macOS 桌面发行链。桌面发布仍由 `.github/workflows/release.yml` 管理；Web Linux 包由 `.github/workflows/web-linux-package.yml` 单独构建和验证。

## 当前平台结论

| 平台 | Web 源码基础 | 本轮发行状态 |
|---|---|---|
| Linux x86_64 | Python/FastAPI/SQLite 跨平台代码 | 已建立 tar.gz + systemd 流程 |
| Linux aarch64 | Python/FastAPI/SQLite 跨平台代码 | 已建立 tar.gz + systemd 流程 |
| Windows | Web 源码可运行，已有开发脚本 | 暂不纳入本轮服务器发行包 |
| macOS | Web 源码具备基础兼容性 | 暂不纳入本轮服务器发行包 |
