# HyperAgent 官网 Docker 部署

这是独立的静态官网容器，包含官网首页、HyperAgent OS 产品全景页、案例页、下载页、隐私政策页、样式脚本与演示素材，不包含 HyperAgent 应用服务。

## 启动

在服务器安装 Docker Engine 和 Docker Compose 插件后，将 `website/` 目录复制到服务器：

```sh
docker compose up -d --build
```

默认监听服务器的 `8080` 端口。可通过环境变量修改端口：

```sh
HYPERAGENT_SITE_PORT=80 docker compose up -d --build
```

然后访问 `http://服务器公网地址:端口/`。若使用域名，建议在主机防火墙开放对应端口，并在 Nginx、Caddy 或云负载均衡器上配置 HTTPS 反向代理。

## 管理

官网桌面下载页的固定地址为 `https://hdupdate.myseek.fun/hyperagent/website/desktop/index.html`。macOS 与 Windows 页面分别位于 `macos-download.html` 和 `windows-download.html`。成功发布桌面版后，GitHub Actions 会自动更新最近三个桌面版本的页面，官网主下载页指向这些稳定地址。

产品全景页固定地址为 `https://hdupdate.myseek.fun/hyperagent/website/hyperagent-os.html`，对应文件 `hyperagent-os.html`、`hyperagent-os.css`、`hyperagent-os.js`。

案例页地址为 `https://hdupdate.myseek.fun/hyperagent/website/case-study.html`，展示变压器设计与企业协同 AI 项目实践。

隐私政策页固定地址为 `https://hdupdate.myseek.fun/hyperagent/website/privacy.html`，可用于 App Store Connect 的 App 隐私政策 URL。技术支持入口可使用官网首页的联系区域：`https://hdupdate.myseek.fun/hyperagent/website/index.html#contact`。

```sh
docker compose logs -f
docker compose down
```

更新页面文件后，重新构建并替换容器：

```sh
docker compose up -d --build
```
