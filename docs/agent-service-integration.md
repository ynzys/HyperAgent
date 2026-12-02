# 外接应用自动注册助手与 MCP（历史兼容协议）

> 本文保留旧的 App Key 集成合同，供仍未升级、且运行在保留旧协议的历史部署上的客户端参考。当前 Web profile 已关闭 `/agent/v1/*` 和 `X-HyperAgent-App-Key` 入口。新客户端应使用账号统一访问 Key（`Authorization: Bearer ha...`）和 Web API；请先阅读[统一访问 Key 使用与客户端接入指南](HyperAgent-Web统一访问Key使用与客户端接入指南.md)。历史 App Key 不会自动转换为新 Key，也不应把两者当作同一条凭据。

外接 Web 应用在自己的接入设置中保存配置时，可用 App Key 同步它自带的 Agent Profile 和 MCP。
该接口沿用 Agent Service 会话与正常 Run；无需另一套推理引擎，也不接收客户端指定的文件路径。

## 管理员授权

在 Web 设置 → 应用接入注册应用，为它开启 **管理本应用助手配置**。
新应用和升级前已有应用默认关闭；权限独立存储，不必轮换已有密钥。
管理接口 `PUT /admin/agent-service-apps/{app_id}/permissions`，请求体：

```json
{"manage_integration": true}
```

此接口使用正常管理端写请求认证。App Key 不能自助授予权限。
关闭管理权限会停止后续同步，但保留已安装配置和会话使用权限；撤销 App Key 则停止该密钥的所有调用。

## 应用同步接口

`GET /agent/v1/app` 使用 App Key 返回当前密钥所属应用的 `id`、`name`、`status` 和
`manage_integration`。不需配置管理权限，也不回传密钥、密钥标识或其他应用信息。
供外接应用在填写密钥和打开接入页时识别授权对象。

`PUT /agent/v1/integration`，请求头 `X-HyperAgent-App-Key: <应用密钥>`：

```json
{
  "agent_name": "specialized-geotech-assistant",
  "agent_content": "完整的 AGENT.md，包括 schema_version: 2 的 YAML frontmatter",
  "server_id": "geotech-workbench",
  "mcp_url": "https://geo.example.com/mcp",
  "mcp_bearer": "勘察后端读取的 MCP 凭据"
}
```

这些字段必须由外接应用的服务端发送，App Key 和 MCP 凭据不得写入浏览器代码。
接口只支持 Streamable HTTP。MCP 地址必须从 HyperAgent 服务器可达；本机可用回环地址，跨服务器用内网地址或域名。
URL 和凭据不允许 `${...}` 环境变量插值。请求不得携带 scope、project_id 或文件路径等额外字段。

Profile 必须拒绝全部原生工具，不得声明 builtin、skills、scripts 或 model；
只能 require 这次提供的单个 MCP server，scope 为 `project`，并显式列出需要的工具。
安装后该专属工程允许声明的 MCP 工具直接执行，不等待管理端工具审批。
开启管理权限等同于信任该应用提供的助手提示词、MCP 地址和工具；不授予全局配置管理能力。

服务端先在临时工程解析 Profile，连接 MCP 并发现工具，验证声明工具全部存在，再替换应用专属工程的配置。
替换前重新校验密钥和权限，避免连接期间撤销授权后仍写入。
验证失败不会覆盖原配置；替换阶段的写入或权限保存失败会尝试回滚文件。此流程不保证断电时的跨文件事务。
重复同步不会创建重复 server 或 Profile；升级可更新内容、凭据和 URL，已绑定的 agent_name/server_id 不可改名。
不同应用即使使用相同 server_id 和 Profile 名也互相隔离。

成功响应含 `status: ready`、`scope: project`、`project_id`、`agent_name`、`agent_version`、
`content_hash`、`server_id`、`tools`，不回传 MCP 凭据。
`GET /agent/v1/integration` 用同一 App Key 查询本应用最后一次成功安装的回执，不发起实时健康检查。

- 401：密钥无效、轮换或撤销。
- 403：未授予配置管理权限。
- 422：Profile、URL、MCP 连接、工具完整性或配置写入验证失败。

## 会话和兼容

应用专属工程由服务端根据 App ID 分配，所有该应用的会话继续使用同一工程。
新 Run 从专属工程解析 Profile 和 MCP；正在运行的 Run 保留冻结快照。
已有会话无需重建。已自动注册的应用若专属 Profile 缺失，发送消息会报错，避免回退到其他范围的同名 Profile。
未使用自动注册的旧勘察接入继续兼容原来的全局 Profile。

数据库 schema 升到 29，升级前自动备份，已有应用的密钥与会话保留，新增权限默认关闭。
部署后重启 HyperAgent 后端；外接应用也需升级到实现该协议的版本，再在其接入页保存同步。
