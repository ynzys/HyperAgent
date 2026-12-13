# HyperAgent 内置能力构建 Agent 设计

> 状态：首版已实现，待真实会话验收。
> 定位：让用户通过对话创建、修改、验证并安装 Skill、Agent 或 MCP 配置。创建深度由用户决定。

## 1. 目标

内置「能力构建 Agent」帮助用户把自然语言需求变成可用的 HyperAgent 资源。它不是固定模板生成器，也不要求每次都创建完整的大包。用户可选择只创建最小入口文件，也可要求补齐 references、脚本、模板、测试和说明文档。

Agent 通过已有文件读写能力实际创建资源，并在安装前检查资源结构和运行时规范。资源管理工具负责查询、保存、安装、更新和删除。Agent 不绕过 Manager 直接改写资源注册表。

作用域遵循客户端现有授权边界：Web 普通用户只能读写当前账号可访问项目中的资源；Web 管理员可使用现有授权管理全局资源；桌面端可操作全局和项目作用域，不受 Web 管理员角色限制。Web 包目录来源使用相对当前项目的路径，并由后端校验解析后的目录仍位于项目根目录内。

目标资源分为三类：

| 资源 | 首版支持 | 交付形式 |
|---|---|---|
| Skill | 完整支持 | `SKILL.md`，可选 `references/`、`scripts/`、`assets/` 等包内资源 |
| Agent | 完整支持 | `AGENT.md`，可选包内 Skills、脚本、结构化 Tool、模板和参考资料 |
| MCP Server | 支持配置已有 Server；暂不生成自定义 Server 源码 | 受管 MCP Server 配置，通过现有设置和注册工具保存 |

## 2. 产品形态

首版提供一个内置 Agent：**能力构建 Agent**。用户可直接运行，把「创建一个 Skill」或「帮我配置这个 MCP」交给它。Agent 在开始写入前确认资源类型、作用域、目标名称、用途和期望完成度。信息充分时不重复询问。

完成度采用自然语言协商，不预设强制等级。常见交付深度如下：

- 最小可用：规范清单、简洁正文和必要配置。
- 可复用包：增加参考资料、脚本、模板及包内依赖。
- 可验证交付：增加针对目标任务的检查步骤或测试，并实际运行可用的验证。

这些是沟通示例，不是新的资源格式。用户可以指定任意范围，也可以要求 Agent 先评估后建议。

## 3. 执行流程

```text
理解目标与交付范围
  -> 选择 Skill、Agent 或 MCP 配置
  -> 收集必要信息并确认资源作用域
  -> 读取现有规范、目标目录和同名资源
  -> 在项目工作区内创建或修改完整文件树
  -> 按对应格式检查文件、引用、路径和权限声明
  -> 向用户展示将保存/安装的资源和同名覆盖影响
  -> 调用现有资源管理工具保存或安装
  -> 读取结果并报告已验证内容与未验证项
```

修改已有资源时必须先读取当前版本，保留与用户目标无关的资源。需要覆盖同名资源时，按现有工具的覆盖语义处理，并在操作前说明将被替换的目标。删除不是创建流程的默认步骤。

工具调用的返回结果是保存成功的依据。文件写入成功不能单独证明资源已注册；安装成功也不能单独证明资源可运行。

## 4. Skill 创作

Skill 是可加载的方法、约束、知识和资源。Agent 按需求创建完整目录，而非把所有内容都塞进 `SKILL.md`。

```text
<skill-name>/
├── SKILL.md
├── references/       # 需要按需查阅的资料
├── scripts/          # 可重复执行的辅助程序
└── assets/           # 模板、静态输入或其他交付资源
```

只创建实际需要的目录。`SKILL.md` 负责说明适用场景、工作流程、资源索引和必要约束；较长的参考内容放入 `references/`，可执行逻辑放入脚本，并说明输入、输出和运行前提。Agent 不应为了显得完整而生成无用途的文件。

创建后检查 frontmatter、名称和目录一致性、说明是否准确、资源引用是否存在、脚本是否可读，以及正文是否能引导模型正确使用资源。用户要求时，Agent 可在可用环境中运行脚本或专项检查，并报告实际结果。

现有 `create_skill` 只保存单个 `SKILL.md`，适用于最小 Skill 或仅修改正文。完整资源包必须先在工作区组装，再通过安装/保存入口整体注册，保证附属文件一起落盘。若当前平台的安装入口不能接收 Agent 生成的目录或归档，实施阶段需增加一个基于结构化文件树的包保存入口，不能退化为只保存 `SKILL.md`。

## 5. Agent 创作

Agent 是独立执行主体，包内至少包含符合当前 schema 的 `AGENT.md`。根据用户选择的深度，还可包含包内 Skill、脚本、模板和参考资料。

```text
<agent-name>/
├── AGENT.md
├── skills/<skill-name>/SKILL.md
├── scripts/
├── references/
└── assets/
```

Agent 读取并遵循随包 `hyperagent-resource-authoring` Skill 与 `references/agent-manifest.md`，并与 `hyperagent-agent-authoring` 保持同一格式要求。创建时必须使用完整 schema v2 映射模板，校验唯一 YAML 键、SemVer、外部 Skill 作用域 ID、有效 builtin ID、MCP 状态、脚本目录和包内路径。工具白名单只声明允许使用的工具，不得扩大父 Run 已授予的权限。

Agent 的委派说明面向主 Agent，正文面向执行中的 Agent。两者不可混写。用户要求 Agent 具备文件操作、命令执行或网络能力时，构建 Agent 应解释相应权限和运行前提，并按目标任务最小化白名单。

Agent 清单可通过 `tools.external` 引用已独立安装、信任并启用的 Tool 包，也可通过 `tools.bundled` 声明 Agent 包内自带的 Tool 包。随包 Tool 与 Agent 一起安装和更新，不注册到独立 Tool 目录，也不要求 Agent 声明 `builtin:tool-management`。Capability Builder 是当前唯一默认声明 `builtin:tool-management` 的发行内置 Agent，该 capability 只用于管理可供多个 Agent 共享的独立 Tool 包。其他内置 Agent 不因此获得独立 Tool 管理权限。

Agent 包由现有 `install_agent` / `update_agent` 注册。发行内置 Agent 只读，不能被能力构建 Agent 覆盖。同名安装默认拒绝，只有用户明确授权后才设置 `replace_existing=true`。对新建 Agent 的验证至少包括清单解析、包内引用完整性、外部依赖预检和安装结果；执行任务级验收需要用户提供的目标项目和测试任务。

## 6. MCP 配置与自定义 Server

### 6.1 首版：配置已有 Server

MCP 本身是外部工具服务的配置和连接来源。首版能力构建 Agent 可以根据用户提供的信息注册或修改已有 MCP Server 配置，使用 `list_mcp_servers`、`read_mcp_server` 和 `register_mcp_server` 等现有工具。同 ID 注册默认拒绝，只有用户明确授权替换时才设置 `replace_existing=true`。

配置至少需要明确名称、传输类型及连接参数。stdio 需要命令、参数和必要环境变量引用；远程服务需要 URL 和传输类型。现有注册工具不接收凭证，Agent 不编造或保存秘密。新配置遵循现有安全合同，初始保持禁用和不信任，由用户在 MCP 设置中补充凭证、测试连接、信任并启用。

HTTP/SSE/Streamable HTTP 在这里是远程 MCP Server 的连接配置，不是要由能力构建 Agent 生成、部署和托管的 Server 包。首版支持配置已有远程服务，但不生成其服务端代码。

### 6.2 后续：可选的自定义 stdio Server 创作

若后续要让 Agent 从零实现 MCP Server，应先支持本地 **stdio** 包。stdio Server 能作为用户项目中的普通程序源码和依赖清单交付，并由现有 MCP 配置指向本地启动命令。Agent 可按明确需求创建工具 schema、处理逻辑、依赖、README 和测试。

该阶段应限制支持的语言/SDK与项目模板，并提供本地启动和协议握手验证。未经用户明确要求，不安装依赖、不执行生成代码，不将配置自动标记为 trusted 或 enabled。Agent 不能把 stdio 描述为沙箱，运行命令仍受现有 `execute` 权限与审批策略约束。

不生成 HTTP 版自定义 Server。远程 Server 需要部署地址、证书、认证、网络可达性和运维生命周期，属于部署配置或服务端项目，不应伪装成一个本地 MCP 配置动作。用户如明确要求开发并部署远程 MCP 服务，应作为独立的软件开发任务处理。

### 6.3 首版边界决策

首版纳入 MCP 配置已有 Server，不纳入自定义 MCP Server 源码创作。stdio 自定义 Server 作为后续可选能力，待确定受支持语言、模板和执行验证环境后再立项。这样 MCP 不会缺席能力构建工作流，同时也不会把配置已有服务误称为创建 Server。

## 7. 工具与权限

能力构建 Agent 使用现有 native 文件工具创建工作区文件，并使用资源管理内置工具完成注册：

| 操作 | 主要工具 |
|---|---|
| 查阅规范、读取现有资源 | `read_file`、`glob`、`grep`、`list_skills`、`list_agents`、`list_mcp_servers`、对应 `read_*` |
| 创建或修改包文件 | `write_file`、`edit_file` |
| 注册 Skill / Agent / MCP 配置 | `install_skill`、`install_agent`、`update_skill`、`update_agent`、`register_mcp_server` |
| 按明确要求删除资源 | 对应 `delete_*` 工具 |
| 运行脚本或测试 | `execute`，仅在用户权限允许且确有必要时 |

Agent 的 native 工具白名单随 Agent manifest 显式声明，并受父 Run 权限上限约束。读取后写入、覆盖、安装和命令执行遵循当前 PermissionPolicy 与 Approval。MCP 配置内容和工具输出仍按资源管理工具现行脱敏规则处理。

实现前需验证当前运行时是否能将文件工具指向资源包暂存目录，并让 Skill/Agent 安装工具从同一暂存树完成注册。若不能跨桌面/Web 共用完整资源包路径，应新增结构化文件树的包保存接口，而不是扩大宿主 shell 使用范围。

## 8. 验收标准

- 用户可以指定资源类型、范围和交付深度，Agent 按指定范围创建，不擅自生成无需求的附属文件。
- Skill 可创建仅含 `SKILL.md` 的最小资源，也可创建包含 references、scripts 等文件的完整包，并整体安装。
- Agent 可创建符合当前 schema 的完整包，校验工具声明与包内依赖，且不会绕过权限上限。
- MCP 可配置已有 stdio 或远程 Server；注册后初始状态保持 disabled/untrusted，凭证仍由设置流程管理。
- 同名覆盖在执行前可见，更新不会无意丢失需要保留的包内资源。
- Agent 能区分文件生成、资源注册、脚本执行和真实运行验收，并如实报告每一阶段结果。
- 整个工作流可通过对话直接运行，无需用户手工复制生成内容到设置页。

## 9. 实施拆分

1. 补齐 Skill 与 Agent 完整资源包的暂存、校验和跨平台注册闭环。
2. 创建内置能力构建 Agent，授权必要的文件读写和资源管理工具，并按 schema 发布为只读 distribution Agent。
3. 增加 Skill、Agent 和 MCP 配置三类真实任务验收，覆盖新建、修改、同名冲突、审批、失败恢复和验证报告。
4. 单独评估自定义 stdio MCP Server 创作，确定首批语言、依赖策略、执行审批和握手测试方式。
