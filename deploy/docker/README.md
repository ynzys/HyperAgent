# HyperAgent Web 离线部署

Intel / AMD 64 位处理器下载 amd64，ARM 64 位下载 arm64。Windows 需要 Docker Desktop 开启 Linux 容器，Linux 需要 Docker Engine。提前安装带 --wait 和 --wait-timeout 的 Docker Compose v2。可用 docker version 查看 Server 架构。

1. 核对下载页的 SHA-256，解压到独立目录。需要更改端口时将 .env.example 复制为 .env 并修改 WEB_PORT。
2. Windows 双击 start.cmd，Linux 在解压目录执行 sh start.sh。首次启动从 image.tar 导入，不需要联网拉取或构建。访问 http://localhost:8866（改端口后使用实际端口）。
3. 在此目录执行 docker compose exec web cat /state/data/initial-admin-credentials.json 获取首次管理员信息。登录改密后执行 docker compose exec web rm /state/data/initial-admin-credentials.json。查看日志使用 docker compose logs web。
4. 停止使用 stop.cmd 或 sh stop.sh。配置和用户数据、项目、发布快照及日志保存在 Docker 命名卷 hyperagent-web_state 中。不要执行 docker compose down -v。升级前停止服务并备份卷和 .env，解压新版到新目录，复制旧 .env，执行 upgrade.cmd 或 sh upgrade.sh。保持同一 Compose 项目名。回退请配合恢复升级前备份。

默认是仅供本机试用的 web-development 配置，不能直接对外开放。生产部署需在同机配置 HTTPS 反代、支持 SSE，并在 .env 设置 web-installed、公开 HTTPS 来源和 SMTP，参考 .env.example。不要共享 .env。仅映射 Web 端口，独立网站发布端口未开放，容器没有宿主机工具或任意文件访问权限。

离线指应用安装。云端模型、邮件、在线工具仍需相应网络，断网推理需另备可达的本地模型。ClamAV 病毒库随镜像更新，断网环境定期导入包含新病毒库的版本。

## 从 Linux 原生 Web 版迁移（可同时升级）

适用于同一台 Linux 上通过 install.sh 安装的 systemd 服务，默认程序目录 /opt/hyperagent-web、配置 /etc/hyperagent-web/web.env、数据和项目 /var/lib/hyperagent-web/{data,projects}。需要 python3 3.11+、本机标准 Docker Engine 套接字、Docker Compose v2 和同版或更高版本的对应架构离线包。外部项目、指向目录外的符号链接、非标准数据目录及 systemd 覆盖项需要单独处理。独立网站发布器会停止，脚本复制发布快照，但不会映射网站端口。依赖此服务的用户请先安排替代访问方式。

校验 ZIP 后解压到可信的新目录，不要先执行 start.sh 或创建 .env。进入该目录后执行以下命令。

    sudo bash migrate-linux.sh --check
    sudo bash migrate-linux.sh

第一条可选，只核对环境、配置、版本和空间，不停服，也不试升级数据库。第二条请在维护窗口执行，先暂停外部流量和自动任务。脚本沿用原端口、HTTPS 公开地址、SMTP、允许的主机及 CSRF 来源，保持 web-installed 模式。请核对检查时列出的额外配置。容器内的 localhost 指容器自身，使用宿主机 SMTP 或本地模型时请调整地址。

脚本停服后在 /var/backups/hyperagent-web/native-* 保存 state.tar、web.env 和 services.txt。备份含密钥，请限制访问。新卷名为 hyperagent-web-migrated-随机值_state，容器内仍使用 /var/lib/hyperagent-web，保留历史绝对路径。原生目录不会挂到容器。升级仅在副本上执行，校验两个数据库、主要记录数和项目路径，首页和健康检查通过后才禁用原服务自启。请用原账号验证历史会话、项目文件、邮件和模型，再恢复流量。

迁移后执行 sudo sh stop.sh、sudo sh start.sh。升级时务必把生成的 .env 原样复制到新目录，再执行 sudo sh upgrade.sh。该文件保存项目名、卷挂载位置及生产配置。查看实际数据目录使用 sudo docker compose exec web printenv HYPERAGENT_WEB_DATA_DIR。不要执行 docker compose down -v。

常规失败时脚本先关闭迁移容器，再按原状态恢复服务，保留备份和迁移卷。若 Docker 无法停止、断电或脚本被强制终止，请先确认容器已停止，再根据 services.txt 恢复原服务。若原来两项均已启用并运行，手动回退可执行以下命令。回退不会合并切换后 Docker 内产生的数据，切勿用升级后的数据库覆盖旧库。

    sudo docker compose down
    sudo systemctl enable --now hyperagent-publisher.service hyperagent-web.service
