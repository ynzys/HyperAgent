# HydroAgent 官网 Docker 部署

这是独立的静态官网容器，只包含官网 HTML、CSS 和图标，不包含 HydroAgent 应用服务。

## 启动

在服务器安装 Docker Engine 和 Docker Compose 插件后，将 `website/` 目录复制到服务器：

```sh
docker compose up -d --build
```

默认监听服务器的 `8080` 端口。可通过环境变量修改端口：

```sh
HYDROAGENT_SITE_PORT=80 docker compose up -d --build
```

然后访问 `http://服务器公网地址:端口/`。若使用域名，建议在主机防火墙开放对应端口，并在 Nginx、Caddy 或云负载均衡器上配置 HTTPS 反向代理。

## 管理

```sh
docker compose logs -f
docker compose down
```

更新页面文件后，重新构建并替换容器：

```sh
docker compose up -d --build
```
