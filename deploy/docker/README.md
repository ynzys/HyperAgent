# HyperAgent Web 离线部署

Intel / AMD 64 位处理器下载 amd64，ARM 64 位下载 arm64。Windows 需要 Docker Desktop 开启 Linux 容器，Linux 需要 Docker Engine。提前安装带 --wait 和 --wait-timeout 的 Docker Compose v2。可用 docker version 查看 Server 架构。

1. 核对下载页的 SHA-256，解压到独立目录。需要更改端口时将 .env.example 复制为 .env 并修改 WEB_PORT 或 PUBLISH_PORT。
2. Windows 双击 start.cmd，Linux 在解压目录执行 sh start.sh。首次启动从 image.tar 导入，不需要联网拉取或构建。访问 http://localhost:8866（改端口后使用实际端口）。
3. 在此目录执行 docker compose exec web cat /state/data/initial-admin-credentials.json 获取首次管理员信息。登录改密后执行 docker compose exec web rm /state/data/initial-admin-credentials.json。查看日志使用 docker compose logs web。
4. 停止使用 stop.cmd 或 sh stop.sh。配置和用户数据、项目、发布快照及日志保存在 Docker 命名卷 hyperagent-web_state 中。不要执行 docker compose down -v。升级前停止服务并备份卷、.env，以及本地实际使用的 compose.override.yaml 或 compose.override.yml；解压新版到新目录，复制旧 .env，审阅并保留仍然需要的本地覆盖配置，再执行 upgrade.cmd 或 sh upgrade.sh。保持同一 Compose 项目名。回退请配合恢复升级前备份。

默认是仅供本机试用的 web-development 配置，不能直接对外开放。生产部署需在同机配置 HTTPS 反代、支持 SSE，并在 .env 设置 web-installed、公开 HTTPS 来源和 SMTP，参考 .env.example。不要共享 .env。容器没有宿主机工具或任意文件访问权限。

默认只在本机回环发布两个端口：WEB_PORT（8866）用于 HyperAgent Web，PUBLISH_PORT（8870）用于已发布静态网站。发布专用域名的 Nginx/Caddy 继续反代到 `http://127.0.0.1:${PUBLISH_PORT:-8870}`。容器内真正接收静态站点流量的只读公开监听为 `0.0.0.0:18870`；管理接口仍只监听容器回环 `127.0.0.1:8870`，经宿主机映射访问 `/_publisher/status` 或 `/_publisher/control` 会被拒绝（403）。不要把 PUBLISH_PORT 直接开放到公网，公开入口应经 HTTPS 反向代理。

离线指应用安装。云端模型、邮件、在线工具仍需相应网络，断网推理需另备可达的本地模型。ClamAV 病毒库随镜像更新，断网环境定期导入包含新病毒库的版本。

## 升级与本地覆盖配置

停止旧服务并完成卷与配置备份后，在解压好的新版目录执行 `sh upgrade.sh --from <旧版目录>` 或 `upgrade.cmd --from <旧版目录>`。脚本会在新版目录尚无 `.env` 时复制旧 `.env`；如果既没有现有 `.env` 也没有 `--from`，升级会直接拒绝，防止把旧部署误启动成另一套空卷。全新安装应使用 `start.sh` 或 `start.cmd`，不是升级脚本。

如果旧目录使用了 `compose.override.yaml` 或 `compose.override.yml`，而新目录尚未放入同名文件，升级会停止并提示先审阅。脚本不会静默照搬可能依赖旧镜像行为的覆盖配置。确认旧覆盖已经完全过时后，可以显式增加 `--drop-previous-overrides`；例如旧版为解决 publisher 端口而创建的转发 override，升级到原生支持 publisher 的新版后应丢弃，而不再复制。

本地覆盖若包含 `command` 或 `entrypoint`，升级脚本默认拒绝继续，因为这会覆盖新镜像的默认启动命令。优先改用正式支持的 `.env` 配置；确认差异并仍需保留时，可显式设置 `HYPERAGENT_UPGRADE_ALLOW_COMMAND_OVERRIDE=1` 后重试。`PUBLISH_PORT` 和正式 publisher 映射不需要 Compose 覆盖，也不应再通过自定义启动命令维持已发布网站。

## 从 Linux 原生 Web 版迁移（可同时升级）

适用于同一台 Linux 上通过 install.sh 安装的 systemd 服务，默认程序目录 /opt/hyperagent-web、配置 /etc/hyperagent-web/web.env、数据和项目 /var/lib/hyperagent-web/{data,projects}。需要 python3 3.11+、本机标准 Docker Engine 套接字、Docker Compose v2 和同版或更高版本的对应架构离线包。外部项目、指向目录外的符号链接、非标准数据目录及 systemd 覆盖项需要单独处理。迁移会停止原生发布器并复制发布快照；正式 Docker 包会把已发布静态站点映射到宿主机 `127.0.0.1:${PUBLISH_PORT:-8870}`，沿用原生发布端口设置。原来的域名反向代理若指向宿主机 `127.0.0.1:8870` 可继续使用；云防火墙、DNS 和反代本身仍需按原拓扑核对。如旧部署依赖网站直连 IP，请确认新映射与反代路径后再切换。

校验 ZIP 后解压到可信的新目录，不要先执行 start.sh 或创建 .env。进入该目录后执行以下命令。

    sudo bash migrate-linux.sh --check
    sudo bash migrate-linux.sh

第一条可选，只核对环境、配置、版本和空间，不停服，也不试升级数据库。第二条请在维护窗口执行，先暂停外部流量和自动任务。脚本沿用原端口、HTTPS 公开地址、SMTP、允许的主机及 CSRF 来源，保持 web-installed 模式。请核对检查时列出的额外配置。容器内的 localhost 指容器自身，使用宿主机 SMTP 或本地模型时请调整地址。

脚本停服后在 /var/backups/hyperagent-web/native-* 保存 state.tar、web.env 和 services.txt。备份含密钥，请限制访问。新卷名为 hyperagent-web-migrated-随机值_state，容器内仍使用 /var/lib/hyperagent-web，保留历史绝对路径。原生目录不会挂到容器。升级仅在副本上执行，校验两个数据库、主要记录数和项目路径，首页和健康检查通过后才禁用原服务自启。请用原账号验证历史会话、项目文件、邮件和模型，再恢复流量。

迁移后执行 sudo sh stop.sh、sudo sh start.sh。升级时务必把生成的 .env 原样复制到新目录，再执行 sudo sh upgrade.sh。该文件保存项目名、卷挂载位置、发布端口及生产配置。查看实际数据目录使用 sudo docker compose exec web printenv HYPERAGENT_WEB_DATA_DIR。不要执行 docker compose down -v。早期版本可能要求用本地 compose.override.yaml 和自定义 command 转发 publisher；新版已原生支持该链路，升级时应移除旧转发覆盖，避免与新端口映射重复。

常规失败时脚本先关闭迁移容器，再按原状态恢复服务，保留备份和迁移卷。若 Docker 无法停止、断电或脚本被强制终止，请先确认容器已停止，再根据 services.txt 恢复原服务。若原来两项均已启用并运行，手动回退可执行以下命令。回退不会合并切换后 Docker 内产生的数据，切勿用升级后的数据库覆盖旧库。

    sudo docker compose down
    sudo systemctl enable --now hyperagent-publisher.service hyperagent-web.service
