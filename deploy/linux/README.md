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
