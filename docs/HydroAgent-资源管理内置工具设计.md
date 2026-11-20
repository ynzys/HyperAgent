# HydroAgent 资源管理内置工具设计

## 目标

在普通会话中暴露 Skill、MCP、Agent 的查询和注册能力。能力开发助手负责起草或修改内容；内置工具负责调用现有 Manager 校验并落盘。当前不单独建设创作工作台，也不把注册流程实现为子 Agent。

## 首版边界

- 工具默认操作当前会话项目。桌面端也可按请求操作 global 目录；Web 普通用户只能操作项目资源，Web 管理员可操作 global 目录。Web 普通用户调用三个列表工具时，即使误传 `scope=global` 也会按 project 查询；其他 global 读取或写入不会被隐式降级，仍须通过管理员授权。
- Skill 工具：`list_skills`、`read_skill`、`create_skill`、`install_skill`、`update_skill`、`delete_skill`。GitHub 安装仅接受 HTTPS `github.com` 仓库 URL 或指向 Skill 目录的 GitHub tree/blob URL；ZIP 接受当前会话附件，桌面也接受本机 ZIP 绝对路径；目录安装仅桌面支持。安装按包内 Skill 名称定位，没有则安装，同名默认整包覆盖并移除新包中没有的旧文件；仅显式设置 `replace_existing=false` 才拒绝覆盖。`update_skill` 只更新 `SKILL.md` 并保留其他资源；`create_skill` 用于新写入单个 `SKILL.md`，不接收资源文件。
- Agent 工具：`list_agents`、`read_agent`、`install_agent`、`update_agent`、`delete_agent`。安装要求完整的 `schema_version: 2` Agent 包。支持 Git/GitHub 仓库、会话 ZIP 附件；桌面还支持本机 ZIP 和目录。Web Git 来源仅接受 HTTPS `github.com`，避免服务端 Git 客户端访问内网地址。安装依据 `AGENT.md` 的 name 定位，没有则安装，同名默认整包覆盖并清除替换包未包含的旧文件；仅显式设置 `replace_existing=false` 才拒绝覆盖。`update_agent` 仅接受 ZIP 或桌面目录，并要求所选范围内已有同名 Agent；内置 distribution Agent 只读。列表和读取可查询内置 Agent，Web 端查询 distribution 要求管理员权限。
- MCP 工具：`list_mcp_servers`、`read_mcp_server`、`register_mcp_server`、`delete_mcp_server`。注册按所选范围内的 server ID 执行 upsert：没有则新增，同 ID 则覆盖，不需要额外覆盖参数。工具不接收环境变量或 Header 凭证；保存时强制 `enabled=false`、`trusted=false`。用户在 MCP 设置中补充凭证、测试连接、选择信任并启用。
- ZIP 包通过当前会话附件传入；管理 ZIP 的大小上限为 20 MiB。目录只能由桌面本地目录工具安装。包内名称决定 Skill/Agent 目标名称，MCP 以 server ID 决定目标。
- 查询类工具无需 Approval；写入类工具沿用当前 PermissionPolicy 的外部工具 Approval 行为。

## 工具目录

| 类型 | 内置能力 | 工具 | 行为 |
|---|---|---|---|
| Skill | `builtin:skill-management` | `list_skills`、`read_skill` | 按范围查询；读取 `SKILL.md` |
| Skill | `builtin:skill-management` | `create_skill`、`update_skill` | 新建 Skill 说明；更新已有说明并保留资源 |
| Skill | `builtin:skill-management` | `install_skill`、`delete_skill` | 从 GitHub、ZIP 或桌面目录安装；同名默认整包覆盖；删除 |
| Agent | `builtin:agent-management` | `list_agents`、`read_agent` | 按范围查询；读取 `AGENT.md`，可列出只读内置 Agent |
| Agent | `builtin:agent-management` | `install_agent`、`update_agent`、`delete_agent` | 安装完整包，同名默认整包覆盖；替换已有包；删除；内置 Agent 只读 |
| MCP | `builtin:mcp-management` | `list_mcp_servers`、`read_mcp_server` | 返回不含凭证值的元数据 |
| MCP | `builtin:mcp-management` | `register_mcp_server`、`delete_mcp_server` | 按范围和服务器 ID 新增或覆盖连接配置；删除 |

## 运行与安全

三个独立内置能力由桌面及 Web 的普通人工会话加入 Run 的 base chat 工具集合；定时任务和 Runtime SDK 不会默认获得这些管理工具。Web 的会话能力由服务端依据当前活跃账号角色和请求授权建立，管理员身份随 Run 快照传递并在工具调用时再次验证；普通用户不得通过工具参数提升为管理员。MCP 子配置不会自动连接或授权。保存操作经过各自 Manager 的现有解析、路径安全与原子替换逻辑。工具输出 MCP 元数据时会剔除 Header/环境变量值及启动参数，移除 URL userinfo，并清理查询参数和片段；工具注册 MCP 时不接受 URL 查询参数、片段或凭证字段。

受控访问策略会对写工具触发现有 Approval。Full access 继续遵循用户已选择的权限预设。助手需要先读取再修改，并在工具成功后才能告知用户保存完成。

## 后续扩展

资源列表、安装、覆盖与 MCP 注册已由内置工具实现。后续可支持 Skill 创作时附带资源文件、Agent 试用与版本历史，以及 MCP 凭证设置表单的会话内协作。扩展前仍需保持安装、信任、启用和凭证配置为不同状态。
