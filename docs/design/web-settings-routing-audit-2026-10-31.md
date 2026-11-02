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

账号、SMTP、MFA、权限审批和 API Key 原本已使用 Web 认证接口，继续保留。外观设置沿用浏览器本地偏好。通用环境变量编辑、已存密钥明文读取、打开服务器本地目录/文件、选择本地安装目录、全局桌面事件流、桌面更新等不向 Web 暴露；Skills/Agents 使用 Git 安装，MCP 使用 JSON 文档导入。

## 边界与相关修复

- 前端通用桌面请求函数在 Web 模式下直接拒绝执行，防止后续遗漏分流后悄悄回到桌面接口。
- 后端 Web 模式拒绝旧桌面路径，管理员也不能通过旧路径访问。历史路由清单共 170 条，其中健康检查保留，其余旧路由统一验证为不可达。桌面模式保留原行为。
- Web API 使用账号 Session、角色/项目所有权和写操作 CSRF 校验，不要求桌面 Runtime token。补齐 MCP 测试/刷新和模型能力删除的 CSRF 校验。
- Web 的 IM、模型、SMTP 等配置共用同一个 `LocalEnvStore` 实例，避免两个旧缓存交替重写同一 `.env`、导致凭据丢失。Web 数据目录不触碰桌面数据目录。部署环境变量仍可作为平台凭据来源，不等同于读取桌面配置目录。
- 定时任务的“立即运行”复用 Web 聊天的授权、模型范围、并发和额度检查；状态返回沿用原桌面语义，无运行时返回空状态，运行中/待审批/成功/失败使用同一组值。无效时区更新返回请求错误并保留原配置。
- 项目资源、附件、系统文件打开等关联入口同时检查，Web 不再显示依赖服务器本地图形界面的操作。

## 验证入口

- `frontend/src/__tests__/api.web-settings.test.ts`：各配置读写 URL、Cookie、CSRF、无桌面 token 请求；桌面密钥和本地 UI 操作拒绝访问。
- `frontend/src/__tests__/api.test.ts`：桌面请求与 token 行为回归。
- `backend/tests/test_web_settings.py`：角色/CSRF、目录保存重读、MCP 脱敏、任务所有权与运行准入、全部旧路由不可达、真实 Web 初始化后凭据交叉持久化和桌面目录不变。
- `backend/tests/test_web_auth.py`：上下文、应用设置、Web 搜索、音视频和模型配置读写；普通用户模型目录按授权过滤。
- `backend/tests/test_web_mode.py`：Web/桌面启动使用独立存储根目录。

修改后需重新加载后端代码；前端开发服务可热更新，静态部署需重新构建前端并刷新页面。本次不调整端口，不修改现有账号数据。
