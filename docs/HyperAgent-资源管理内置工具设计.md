# HyperAgent 资源管理内置工具设计

## 目标

Skill、MCP、Agent 和独立本地 Tool 的查询、管理工具仅在 Run 显式选择对应内置 capability，或由所选 Agent 的 manifest 声明时装配，不默认注入普通父会话。发行内置 Agent 中，只有「能力构建 Agent」声明 `builtin:tool-management`，用于创建、安装、更新和删除可供多个 Agent 引用的独立本地 Tool 包。其他内置 Agent 不因此获得独立 Tool 包管理权限。详细创作流程见[内置能力构建 Agent 设计](HyperAgent-内置能力构建Agent设计.md)。

## 首版边界

- 工具默认操作当前会话项目。桌面端也可按请求操作 global 目录；Web 普通用户只能操作项目资源，Web 管理员可操作 global 目录。Web 普通用户调用三个列表工具时，即使误传 `scope=global` 也会按 project 查询；其他 global 读取或写入不会被隐式降级，仍须通过管理员授权。
- Skill 工具：`list_skills`、`read_skill`、`create_skill`、`install_skill`、`update_skill`、`delete_skill`。GitHub 安装仅接受 HTTPS `github.com` 仓库 URL 或指向 Skill 目录的 GitHub tree/blob URL；ZIP 接受当前会话附件，桌面也接受本机 ZIP 绝对路径；目录来源可用相对当前项目的路径，Web 必须解析到项目内部，桌面还接受本机绝对路径。`install_skill` 用于新包，同名默认拒绝，只有显式设置 `replace_existing=true` 才整包替换。`update_skill` 只接受 ZIP 或目录，要求所选范围内已存在同名 Skill，并整包替换，清除新包中没有的旧文件。`create_skill` 用于新建单个 `SKILL.md`，不接收资源文件。
- Agent 工具：`list_agents`、`read_agent`、`list_builtin_capabilities`、`install_agent`、`update_agent`、`delete_agent`。安装要求完整的 `schema_version: 2` Agent 包。支持 Git/GitHub 仓库、会话 ZIP 附件；桌面还支持本机 ZIP 和目录；目录来源可用相对当前项目的路径，Web 必须解析到项目内部，桌面还接受本机绝对路径。Web Git 来源仅接受 HTTPS `github.com`，避免服务端 Git 客户端访问内网地址。安装依据 `AGENT.md` 的 name 定位，没有则安装；同名默认拒绝，只有显式设置 `replace_existing=true` 才整包替换并清除替换包未包含的旧文件。`update_agent` 仅接受 ZIP 或目录，并要求所选范围内已有同名 Agent；内置 distribution Agent 只读。列表和读取可查询内置 Agent，Web 端查询 distribution 要求管理员权限。`list_builtin_capabilities` 返回当前有效的 `builtin:*` ID。
- 独立本地 Tool 工具：由单独的 `builtin:tool-management` 授权，只供 Desktop Runtime 使用。发行内置 Agent 中只有 Capability Builder 声明该能力。用户自定义 Agent 也可按需声明，但不应仅为使用 `tools.bundled` 而申请该能力。
- Agent 自带 Tool：Agent manifest 的 `tools.bundled` 引用 Agent 包内工具目录。通过 `install_agent` / `update_agent` 随 Agent 包整体安装、替换和删除，不进入独立 Tool 目录，也不需要 `builtin:tool-management`。`tools.external` 引用的是已独立安装、已信任且已启用的 Tool 包，不会随 Agent 安装。
- 当前 Run 工具清单：`list_available_tools` 是项目 Run 自动提供的只读诊断工具，返回本次 Run 实际装配的工具名称、来源、描述和有效审批状态。它不是资源管理能力，也不等同于 `list_builtin_capabilities`。后者只回答 Agent manifest 可以声明哪些 builtin capability，不表示这些能力已在当前 Run 加载。
- 会话附件工具还提供 `copy_attachment_to_workspace`。用户明确要求保存或复制附件时，它把当前会话附件复制到当前项目工作区，默认使用附件原始文件名写入项目根，也可指定项目相对目录或文件名；已有文件不会覆盖。该工具仅在当前 Run 有工作区写权限时装配，受控访问下需要 Approval。
- MCP 工具：`list_mcp_servers`、`read_mcp_server`、`register_mcp_server`、`delete_mcp_server`。注册按所选范围内的 server ID 新建；同 ID 默认拒绝，只有显式设置 `replace_existing=true` 才覆盖。工具不接收环境变量或 Header 凭证；保存时强制 `enabled=false`、`trusted=false`。用户在 MCP 设置中补充凭证、测试连接、选择信任并启用。
- ZIP 包通过当前会话附件传入；管理 ZIP 的大小上限为 20 MiB。Web 的 Agent/Skill 目录来源必须解析到当前项目内部，Web 普通用户只能操作自己的项目资源；桌面端可用当前项目相对目录或本机目录，并管理全局或项目范围。包内名称决定 Skill/Agent 目标名称，MCP 以 server ID 决定目标。
- 查询类工具无需 Approval；写入类工具沿用当前 PermissionPolicy 的外部工具 Approval 行为。

## 工具目录

| 类型 | 内置能力 | 工具 | 行为 |
|---|---|---|---|
| Skill | `builtin:skill-management` | `list_skills`、`read_skill` | 按范围查询；读取 `SKILL.md` |
| Skill | `builtin:skill-management` | `create_skill` | 新建单个 Skill 说明 |
| Skill | `builtin:skill-management` | `install_skill`、`update_skill`、`delete_skill` | 安装新完整包；更新已有完整包；同名新安装默认拒绝；删除 |
| Agent | `builtin:agent-management` | `list_agents`、`read_agent`、`list_builtin_capabilities` | 按范围查询；读取 `AGENT.md`，列出只读内置 Agent 与有效 builtin ID |
| Agent | `builtin:agent-management` | `install_agent`、`update_agent`、`delete_agent` | 安装完整包；同名默认拒绝；显式授权后替换；删除；内置 Agent 只读 |
| 独立本地 Tool | `builtin:tool-management` | `list_tool_packages`、`create_tool`、`install_tool`、`update_tool`、`delete_tool` | 管理全局或项目工具包；供多个 Agent 显式引用；仅 Capability Builder 默认声明该能力 |
| MCP | `builtin:mcp-management` | `list_mcp_servers`、`read_mcp_server` | 返回不含凭证值的元数据 |
| MCP | `builtin:mcp-management` | `register_mcp_server`、`delete_mcp_server` | 按范围和服务器 ID 新增；显式授权后覆盖；删除 |

## 运行与安全

四个资源管理内置能力按需装配，不默认注入普通父会话、定时任务或 Runtime SDK。Web 的会话能力由服务端依据当前活跃账号角色和请求授权建立，管理员身份随 Run 快照传递并在工具调用时再次验证；普通用户不得通过工具参数提升为管理员。MCP 子配置不会自动连接或授权。保存操作经过各自 Manager 的现有解析、路径安全与原子替换逻辑。工具输出 MCP 元数据时会剔除 Header/环境变量值及启动参数，移除 URL userinfo，并清理查询参数和片段；工具注册 MCP 时不接受 URL 查询参数、片段或凭证字段。

受控访问策略会对写工具触发现有 Approval。Full access 继续遵循用户已选择的权限预设。助手需要先读取再修改，并在工具成功后才能告知用户保存完成。

## 后续扩展

资源列表、安装、覆盖与 MCP 注册已由内置工具实现。后续可支持 Skill 创作时附带资源文件、Agent 试用与版本历史，以及 MCP 凭证设置表单的会话内协作。扩展前仍需保持安装、信任、启用和凭证配置为不同状态。
