# HydroAgent Web Linux 部署包

Web 原生部署包支持 Linux x86_64 和 aarch64，要求 Python 3.11 或更高版本、Python venv/ensurepip（Ubuntu/Debian 通常是匹配版本的 `python3.X-venv` 包）和 systemd。Node.js 只参与构建前端，安装后不再需要 Node.js。

```bash
./check-server.sh
sudo ./install.sh
systemctl status hydroagent-web
```

`install.sh` automatically installs ClamAV on systems with `apt-get`, `dnf`, `yum`, or `pacman`, initializes the virus database, and performs a real scan probe before starting the service. Set `HYDROAGENT_INSTALL_CLAMAV=0` to disable this behavior and require a manual ClamAV installation.

安装程序会创建 `hydroagent-web` 系统用户，并将程序安装到 `/opt/hydroagent-web`。运行数据和项目目录位于 `/var/lib/hydroagent-web`，日志位于 `/var/log/hydroagent-web`，服务配置位于 `/etc/hydroagent-web/web.env`。

默认只监听 `127.0.0.1:8766`。对外提供服务时，应在反向代理层配置 HTTPS，并明确设置 `HYDROAGENT_WEB_HOST`、允许来源和访问控制。当前 Web 模式仍是受控部署形态，未提供公网多用户登录和资源归属隔离。

模型 API Key、Agent Service App Key 等运行时密钥由 HydroAgent 自己持久化到 `/var/lib/hydroagent-web/data/.env`，不应写入发行包或 systemd unit。

首次启动时，如果数据目录中还没有活动管理员，服务会自动创建 `admin`，并将随机初始密码写入 `/var/lib/hydroagent-web/data/initial-admin-credentials.json`。使用 `sudo cat` 读取该文件并首次登录后立即修改密码，再删除该文件。文件由 `hydroagent-web` 服务账户持有且权限为 `0600`；已有管理员时重启不会重置密码。也可以在首次启动前通过 `/etc/hydroagent-web/web.env` 设置全部 `HYDROAGENT_WEB_BOOTSTRAP_ADMIN_LOGIN`、`_EMAIL`、`_DISPLAY_NAME` 和 `_PASSWORD` 变量，显式指定初始账号密码；首次登录后删除这些配置并重启服务。


Web 与发布器分别由 `hydroagent-web.service` 和 `hydroagent-publisher.service` 管理。停止或重启 Web 服务会回收其 Run/MCP 子进程；已发布网站继续由独立发布器提供。需要停止发布器时执行 `systemctl stop hydroagent-publisher`。升级安装程序会重启发布器，并保留已发布的网站快照；卸载会停止两个服务，保留数据目录。

安装或升级时，可以用 `HYDROAGENT_WEB_CSRF_ORIGINS` 为 App 指定额外的 HTTPS 来源；安装器会将其写入 `/etc/hydroagent-web/web.env`，并在启动服务前验证格式。多个来源用逗号分隔。示例：

```bash
sudo env HYDROAGENT_WEB_CSRF_ORIGINS=https://mobile.example.com ./install.sh
```

不传该变量时，安装器保留现有 `web.env` 配置。

Web 启动入口为 SSE 等连接设置 10 秒退出等待上限；systemd 在 40 秒停止期限后回收剩余子进程。`HYDROAGENT_PUBLISH_SUPERVISED=1` 禁止 Web 服务在自身 cgroup 中派生独立发布器。发布路径/端口可通过 `HYDROAGENT_PUBLISH_DIR` / `HYDROAGENT_PUBLISH_PORT` 同时配置给两个 unit。
