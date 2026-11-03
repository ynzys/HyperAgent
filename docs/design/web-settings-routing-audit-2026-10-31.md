# Web 配置链路检查（2026-10-31）

## 范围与结论

逐项检查原设置页中的 11 类服务端配置：上下文、应用设置、Web 搜索、模型、音频转写、视频理解、Skills、Agents、MCP、定时任务、IM。另检查账号、API Key、外观、环境变量和更新入口。

问题不只发生在上下文：其中 10 类旧配置入口仍依赖桌面 HTTP 路径，Web 模式下可能被拒绝，或依赖管理员兼容入口。本次补齐显式 Web API；已有 Web 模型接口继续使用并补充校验。复用原设置组件及底层 Store/Manager；Web 与桌面的 HTTP 认证边界、存储根目录分离。

## 路由对应

下表 Web 路径均带 `/api/web/v1` 前缀。模型、目录配置和平台配置由管理员维护；普通用户的模型和 Agent 使用目录继续按授权投影。定时任务按项目所有权授权。

| 配置 | 桌面路径 | Web 路径 |
| --- | --- | --- |
| 上下文 | `/context-settings` | `/context-settings` |
| 应用设置 | `/application-settings` | `/admin/settings/application` |
| Web 搜索 | `/web-settings` | `/admin/settings/web` |
| 模型 | `/model-profiles` | `/models` |
| 音频转写 | `/audio-transcription-profiles` | `/admin/settings/audio-profiles` |
| 视频理解 | `/video-understanding-profiles` | `/admin/settings/video-profiles` |
| Skills | `/skills` | `/admin/catalog/skills` |
| Agents | `/agents` | `/admin/catalog/agents` |
| MCP | `/mcp/servers` | `/admin/catalog/mcp/servers` |
| 定时任务 | `/schedules` | `/schedules` |
| IM 通道 | `/im/channels` | `/admin/settings/im/channels` |

账号、SMTP、MFA、权限审批和 API Key 原本已使用 Web 认证接口，继续保留。外观设置沿用浏览器本地偏好。通用环境变量编辑、桌面密钥明文读取接口、打开服务器本地目录/文件、选择服务器本地安装目录、全局桌面事件流、桌面更新等不向 Web 暴露；Skills/Agents 使用 Git 或 ZIP 上传安装，MCP 使用 JSON 文档导入。管理员显式查看或复制供应商密钥改用专用 Web 接口，不能读取任意环境变量。

## 2026-11-03 能力补齐

1. 聊天使用目录改走 `/skills`、`/agents`、`/mcp/servers`；管理员配置目录仍使用 `/admin/catalog/*`。服务授权开启后，普通用户可以使用共享资源和自己项目的资源；Agent 继续取账号授权与 Key 范围的交集，项目目录校验所有权。使用目录只投影必要元信息，去掉 Git 来源、MCP 启动命令、URL、env/header 配置等管理数据。
2. API Key 页使用上述 Agent 目录，并合并可见项目内的 Agent 选项；默认继承账号授权，指定范围只会收窄权限。
3. 模型、Tavily、音频、视频的已保存密钥支持管理员主动显隐和复制。接口分别为 `/models/{id}/api-key`、`/admin/settings/web/tavily-api-key`、`/admin/settings/audio-profiles/{id}/api-key`、`/admin/settings/video-profiles/{id}/api-key`；只允许管理员 Session，响应及客户端请求禁止缓存。仅查看不会将密钥作为替换值写回，读取失败不会复制星号掩码。
4. Agents 设置的 Web 安装页同时提供 ZIP 上传和 Git 仓库，沿用既有管理员安装接口。
5. 登录页增加“忘记密码”，邮件链接 `/#/reset-password?token=...` 优先于自动登录展示重置页。复用已有 CSRF、限流、通用邮件响应、一次性令牌与会话撤销，不重复实现认证逻辑。
6. 设置增加管理员专属“用户管理”，支持停用、恢复、删除账号。停用撤销登录和 Key；恢复不复活旧凭据。删除需管理员当前密码及界面确认，数据按既有删除队列清理。当前登录账号禁用停用/删除按钮，后端继续保护最后一个管理员。
7. “用户管理”按账号自动列出项目名称，选择目标账号后确认转移。查询接口 `/admin/accounts/{id}/projects` 只返回项目元信息；写入复用 `/admin/projects/{id}/owner`，成功后触发工作区项目可见性刷新。

新增 Web 路由集中在 `backend/app/web_settings_extensions.py`，设置页与密码恢复页分别独立为 `WebAccountManagement`、`WebPasswordRecovery`，避免继续将全部功能堆入账号组件。桌面 API 和存储链路沿用原实现。

## 边界与相关修复

- 前端通用桌面请求函数在 Web 模式下直接拒绝执行，防止后续遗漏分流后悄悄回到桌面接口。
- 后端 Web 模式拒绝旧桌面路径，管理员也不能通过旧路径访问。历史路由清单共 170 条，其中健康检查保留，其余旧路由统一验证为不可达。桌面模式保留原行为。
- Web API 使用账号 Session、角色/项目所有权和写操作 CSRF 校验，不要求桌面 Runtime token。补齐 MCP 测试/刷新和模型能力删除的 CSRF 校验。
- MCP 基础配置与 JSON 配置默认脱敏；管理员主动切换显隐时，通过对应 Web 读取接口的 `reveal_sensitive=true` 查看所选服务器的 env/header 值。普通用户不可访问，项目配置仍校验所有权，响应使用 `Cache-Control: private, no-store`，桌面接口规则保持不变。
- Web 的 IM、模型、SMTP 等配置共用同一个 `LocalEnvStore` 实例，避免两个旧缓存交替重写同一 `.env`、导致凭据丢失。Web 数据目录不触碰桌面数据目录。部署环境变量仍可作为平台凭据来源，不等同于读取桌面配置目录。
- 定时任务的“立即运行”复用 Web 聊天的授权、模型范围、并发和额度检查；状态返回沿用原桌面语义，无运行时返回空状态，运行中/待审批/成功/失败使用同一组值。无效时区更新返回请求错误并保留原配置。
- 项目资源、附件、系统文件打开等关联入口同时检查，Web 不再显示依赖服务器本地图形界面的操作。

## 验证入口

- `frontend/src/__tests__/api.web-settings.test.ts`：各配置读写 URL、Cookie、CSRF、无桌面 token 请求；桌面密钥和本地 UI 操作拒绝访问。
- `frontend/src/__tests__/api.test.ts`：桌面请求与 token 行为回归。
- `backend/tests/test_web_settings.py`：角色/CSRF、目录保存重读、MCP 脱敏、任务所有权与运行准入、全部旧路由不可达、真实 Web 初始化后凭据交叉持久化和桌面目录不变。
- `backend/tests/test_web_auth.py`：上下文、应用设置、Web 搜索、音视频和模型配置读写；普通用户模型目录按授权过滤。
- `backend/tests/test_web_mode.py`：Web/桌面启动使用独立存储根目录。
- `backend/tests/test_web_settings_boundary.py`：通过主应用完整中间件验证新增接口可达、未登录拒绝、管理员项目列表及普通用户目录/项目隔离。修复七项补齐时遗漏主服务白名单导致 Skills、MCP 和账号项目列表返回 404 的回归；仅路由级测试不足以覆盖此问题。

修改后需重新加载后端代码；前端开发服务可热更新，静态部署需重新构建前端并刷新页面。本次不调整端口，不修改现有账号数据。
