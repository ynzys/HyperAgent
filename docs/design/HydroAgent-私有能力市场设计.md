# HydroAgent 私有能力市场设计

> 状态：架构设计基线，尚未实现
>
> 目标：在现有 Skill、MCP、Agent 安装和运行机制之上增加一个 HydroAgent 私有市场，为桌面版与 Web 版提供统一的发现、版本、依赖、安装和管理体验。

## 1. 决策摘要

HydroAgent 不再为每个行业任务增加专用内置工具。产品内置能力只保留跨场景、稳定且属于 HydroAgent 公共运行基础的部分；具体服务和行业能力由私有市场分发。

市场管理三类可安装对象，但不把它们混成一种运行格式：

| 对象 | 包内标准 | 市场职责 | Runtime 职责 |
|---|---|---|---|
| Skill | Agent Skills 目录规范：`SKILL.md`、脚本和必要资源 | 展示、版本、校验、安装与更新 | 按现有 Skill 加载机制发现并运行其定义的流程/资源 |
| MCP 集成 | MCP 协议与连接方式；配置字段按 MCP 客户端能力声明 | 分发连接模板、服务说明、依赖和权限要求 | 继续由 MCP Manager/Adapter 管理配置、信任、连接、工具发现和会话生命周期 |
| Agent | HydroAgent 私有 `AGENT.md` schema | 分发 HydroAgent 工作流及其依赖 | 由 Agent Manager 解析并由 Runtime 装配权限、模型、Skill 和 MCP |

市场需要统一的外层清单、不可变版本和安装记录。外层清单不取代 Skill/MCP 标准，也不把 HydroAgent Agent 格式伪装成行业标准。

第一版市场定位为组织私有市场：官方/组织管理员维护目录和发布内容，普通用户从有权访问的目录中安装到允许的范围。初版可以从只读浏览、按项目安装开始；不应将 Web 服务端 `global` 目录直接当作用户个人目录。

## 2. 现状与目标差距

### 2.1 已有基础

- `SkillManager` 支持目录发现、全局/项目范围、本地目录和 Git 安装、Git 刷新、编辑、卸载及来源 provenance。Skill 按 `SKILL.md` 解析，并以目录内容 hash 识别变化。
- `AgentManager` 支持 distribution/global/project 范围、覆盖优先级、本地/Git 安装、刷新、编辑和卸载；`AGENT.md` 使用 `schema_version: 2`，能声明 Skill、脚本、MCP 和权限相关约束。Agent source 已预留 `market`。
- `McpManager` 管理标准 MCP 服务器配置、外部配置发现、启用/信任、工具 allow/deny list、scope、配置测试和发现信息；支持 stdio、SSE、Streamable HTTP 等传输。
- Web 管理 API 已提供 Skill、Agent、MCP 的管理员管理路由；Skill/Agent 有上传归档和 Git 安装。Web 项目所有权检查已经存在。
- 前端已有 Skills、Agents、MCP 设置与安装管理，不需要另造一套资源生命周期。

### 2.2 市场还缺少什么

1. **目录记录**：目前安装器从用户给定的 Git URL、本地目录或上传包工作，没有可浏览的市场条目、分类、搜索、详情、发布者和可见范围。
2. **通用包契约**：Agent 有 schema version；Skill 描述符合目录规范的主要形态但没有市场版本；MCP 当前核心是服务器运行配置，缺少可分发的集成卡片/模板契约。
3. **不可变版本和校验**：现有 Git 安装 provenance 记录 revision，但安装目录可被编辑；没有统一的精确版本锁、发行物摘要、签名/信任来源和更新预览。
4. **依赖解析**：Agent 可以声明资源依赖，但市场还没有在安装前解析依赖、给出缺项/冲突或按计划安装依赖的流程。
5. **安装账本**：来源信息分散在目录 provenance、MCP 配置和 Agent 元数据，缺少以市场条目为中心的已安装版本、目标 scope、目录来源和更新状态视图。
6. **Web 用户范围**：当前 Web `/admin/catalog/...` 写 API 是管理员 API；普通用户可见 Agent 和项目访问受授权限制，但尚无通用的账户级 Skill/Agent/MCP 安装空间。
7. **Web MCP 运行边界**：Web 服务端是 MCP 客户端。远程 MCP 可由服务器连接；stdio MCP 也会在服务器操作系统启动子进程，不能因为浏览器用户安装了条目就默认允许任意本机命令。
8. **Skill 脚本合同**：脚本应作为 Skill 资源随包分发。市场包可以包含并校验脚本，但“文件可安装”与“Runtime 能执行”是两个能力状态，需检查其实际执行入口、允许路径、命令/网络权限和 Web 限制，不得假设任意 Skill 脚本都会被自动调用。

## 3. 产品目标与非目标

### 3.1 目标

- 在一个市场体验中查找、查看、安装和更新 Skill、MCP 集成和 Agent。
- 复用现有 managers、验证器和运行时装配，避免平行实现资源扫描和执行机制。
- 对包来源、发行版本、依赖、兼容性、凭证需求和能力权限给出可检查的信息。
- 桌面版与 Web 版共享目录协议、详情视图和核心安装规划；平台差异由安装目标和执行 adapter 处理。
- 将 Agent 的专有格式明确定义为 HydroAgent 契约，并用 `schema_version` 管理兼容演进。
- 支持组织私有发布流程和组织范围目录，暂不以公开匿名社区为目标。

### 3.2 非目标

- 不重写 Skill 运行时、MCP 客户端或 Agent Runtime。
- 不把所有市场包统一改造成可执行插件，也不允许任意包代码在安装时执行。
- 不在市场中分发模型 API Key、OAuth refresh token 或其他用户凭证。
- 不默认自动升级已安装包，不在目录刷新时改变正在运行的 Run。
- 不把市场当成 HydroAgent 的云端运行环境；市场只分发声明和发行物，能力运行位置仍由桌面/Web Runtime 决定。
- 第一阶段不开放任意公网用户自助发布、付费交易或评分排名系统。

## 4. 概念与数据模型

### 4.1 目录、条目、版本、发行物

```text
MarketSource
  └─ MarketEntry (稳定身份；kind + entry_id)
       └─ Release (不可变版本；version + manifest + artifact digest)
            └─ Artifact (Skill/Agent 目录包，或 MCP integration descriptor)

Installation (某主体/项目在某 Runtime 安装了某个 Release)
  ├─ target scope
  ├─ resolved dependency lock
  ├─ package digest
  └─ user configuration state (只记状态和引用，不含明文凭证)
```

- **MarketSource**：HydroAgent 官方私有源、组织源或部署方配置的私有源。来源有稳定 ID、显示名、访问策略和刷新状态。
- **MarketEntry**：资源逻辑身份，例如 `skill:wechat-editor`、`mcp:wechat-publisher` 或 `agent:wechat-publishing`。身份在版本间稳定。
- **Release**：一个不可变发布版本。版本采用 SemVer 兼容策略；修订内容必须发新版本，不允许覆盖同版本内容。
- **Artifact**：Skill/Agent 使用规范目录归档；MCP 使用 HydroAgent 市场 integration 描述文件，最终转换为现有 MCP server config。
- **Installation**：安装到一个明确目标的实例记录。桌面个人安装、桌面项目安装、Web 项目安装、Web 管理员共享安装必须可区分。
- **Dependency lock**：记录安装/运行所选的精确 release ID 和 digest，避免同一个 Agent 随市场更新而悄悄改变有效依赖。

### 4.2 私有市场清单

清单是 HydroAgent 市场的外层合同，建议 JSON/YAML 可读、API 响应统一 JSON。它只表达市场语义，不重复包内标准字段。

```yaml
schema_version: 1
entry:
  id: wechat-publishing
  kind: agent                 # skill | mcp | agent
  name: wechat-publishing
release:
  version: 1.2.0
  hydroagent: ">=0.9.0 <2.0.0"
  artifact:
    format: hydroagent-agent-directory
    url: https://market.intra.example/artifacts/sha256/...
    sha256: "..."
  manifest_path: AGENT.md
  dependencies:
    skills:
      - id: wechat-editor
        version: "^2.1.0"
    mcp:
      - id: wechat-publisher
        version: "^1.0.0"
        required: true
  requirements:
    runtime:
      - mcp.remote_http
    credentials:
      - id: wechat.oauth
        scope: user_or_organization
  permissions:
    filesystem: project
    network: declared_services
    external_side_effects:
      - publish_content
  publisher:
    id: hydroagent-official
    key_id: market-release-2026
```

此为方向性样例，不是最终字段冻结。需要满足：

- `kind` 只允许 `skill`、`mcp`、`agent`；各类型扩展字段有自己的 schema，禁止静默忽略未知安全字段。
- `entry.id` 是市场稳定身份，不等于服务器配置里的 `server_id`，也不一定等于 Skill/Agent 目录名。
- `artifact.url` 必须属于已配置可信来源或市场 API 域，下载后校验 digest；不能允许 manifest 用任意 URL 形成不受控 SSRF/文件读取路径。
- 市场清单声明能力上限与需求，不直接授予权限；实际授权由安装者、管理员策略和 Runtime 决定。
- 市场凭证需求只包含逻辑 ID、作用主体和配置状态 schema，不包含 secret 值。
- 对 Skill 中的脚本可列出路径、语言、入口用途、依赖和声明的网络/文件需求；审核元数据不是沙箱证明。

### 4.3 各类包内容

#### Skill

保持行业通用的 Skill 目录结构。包可以包含 `SKILL.md`、`scripts/`、`references/`、`assets/`、模板和其他必要资源。市场层保存版本、摘要、HydroAgent 兼容范围和审核信息。

- 保留现有 `name`、`description`、目录名匹配等标准校验。
- Skill 的脚本属于包的一部分。安装时只解包、校验、存储，不执行安装脚本。
- 对脚本运行能力单独声明和检查：哪些脚本被 Agent/Skill 调用、通过哪个执行器调用、相对 Skill 根目录的允许路径、运行时依赖、是否需要文件写入/网络/子进程。
- 如果当前 Runtime 只把脚本当资源暴露而没有通用调用入口，市场仍可安装该包，但详情要标明 `runtime_support: resource_only`，不得暗示它可直接执行。若后续支持脚本工具，应由 Runtime 明确增加统一受控执行器，而非包自行自注册。
- 桌面和 Web 执行同一脚本时能力不同：桌面可用的系统二进制、文件范围与凭证不能视为 Web 可用；发行版本需标注平台支持矩阵。

#### MCP 集成

MCP 协议和传输仍使用行业通用协议。市场新增的是可安装的**集成描述**，不是新的 MCP wire protocol。

集成描述需要包含：稳定市场 ID、显示信息、MCP server config 模板、支持传输、远程/本机运行方式、工具用途/可见权限、所需环境变量或 header 的逻辑说明、兼容/健康检查和凭证配置步骤。

- 对远程 MCP：模板含 URL 和可选 header 模板；secret 用命名引用配置，不进入发行物。
- 对 stdio MCP：需声明命令来源、包管理器/运行时要求、启动参数及文件/网络访问能力。市场安装不会静默执行 npm/pip 安装；需要独立的安装确认与运行信任。
- 安装 integration 后创建或更新现有 MCP 配置，再经过连接测试、工具发现和用户/管理员信任设置。市场版本不应覆盖用户后来调整的 allowlist、denylist、enabled/trusted 或凭证。
- 外部 MCP 服务端软件本身可能独立更新；HydroAgent 锁定的是集成模板版本及其配置，不应谎称锁定远端服务器实现。

#### Agent

Agent 继续使用 HydroAgent `AGENT.md` 私有 schema。市场包可包含 manifest、bundled Skills/scripts、模板和静态资源。

- `schema_version` 是 Agent manifest 解析契约版本；`release.version` 是市场发行版本，两者不同。
- Agent manifest 声明 required/preferred Skill、MCP 依赖。市场清单负责把逻辑依赖解析到精确 release 和集成 ID，再把安装后的实际资源映射为当前 Agent schema 可引用的 scope/name。
- Agent 包不自动安装 MCP、不注入 secret，也不能扩大父 Run/Runtime 的权限。
- 解决同名问题：市场 entry ID 唯一；本地 Skill/Agent 名继续服从现有 kebab-case 与 scope 规则；安装冲突必须在计划阶段解决，不能静默覆盖。

## 5. 发布、目录与信任

### 5.1 私有市场角色

| 角色 | 权限 |
|---|---|
| 市场浏览者 | 查看其可见的目录条目、版本说明、依赖和权限；下载前仍检查授权 |
| 安装者 | 将允许的条目安装到自己可管理的目标；不能发布或修改市场 release |
| 发布者 | 上传新版本、编辑草稿元数据、提交验证；不能自行改变组织信任策略 |
| 审核者/市场管理员 | 审核包与权限声明、发布/撤回 release、管理来源和可见范围 |
| HydroAgent 部署管理员 | 配置 Web 可用 Runtime 能力、运行策略和组织共享安装范围 |

桌面单用户部署可将当前本机用户同时视为安装者和私有源管理员，但发布凭据应与本地运行密钥分开。组织 Web 部署通过服务器身份/组织角色授权。

### 5.2 发布流水线

1. 发布者上传规范目录包和市场清单草稿。
2. 服务端验证归档安全、包体大小/文件数、无符号链接或 reparse point、目录结构、manifest、版本和依赖声明。
3. 对 Skill/Agent 运行静态解析与依赖检查；对 MCP 描述验证模板，不在发布阶段连接未知外部地址或执行 stdio 命令。
4. 检查声明权限；高影响能力（如发布内容、发消息、删除文件、执行 shell）要求审核者确认。
5. 生成不可变 artifact、SHA-256 digest 和发布签名/签章，保存审计信息。
6. 审核通过后进入可见目录；撤回只能阻止新安装/更新，不得自动删除现有用户安装。

私有市场减少匿名发布风险，但不消除供应链、账号被盗、内部误发布或包更新攻击。摘要、签名、角色分离和可追溯审计仍是基本要求。

### 5.3 版本语义与更新

- Release immutable：同一个 `(source_id, entry_id, version)` 永远对应相同 digest。
- 版本选择支持精确版本、兼容范围和锁定文件；默认安装最新兼容稳定版，但安装完成立即锁定到精确版本。
- 更新页面展示旧/新版本、文件摘要差异、依赖变动、新权限、新凭证要求和冲突。新增权限必须再次明确授权。
- 不自动安装 breaking major；是否自动提醒由用户/组织策略控制。
- Skill/Agent 用户手工编辑后标记为 `modified`。市场更新提供升级预览和三种选择：保留本地改动、覆盖、取消；第一版可以只支持保留/覆盖整体，不要求文本三方合并。
- MCP 配置有用户可编辑字段与市场管理字段：更新只提出模板变更，不覆盖 secret、信任、工具 allowlist/denylist 和运行状态。
- rollback 指向之前安装的精确 artifact/release，保留当前配置，并允许用户确认恢复。

## 6. 安装与依赖事务

统一安装由 Market Install Planner 编排，最终写入仍委托给三个 manager。计划阶段只读，不写文件或启动进程。

```text
选择条目/版本/目标
  -> 获取清单并校验来源/签名/digest
  -> 解析依赖图与兼容性
  -> 展示目标变化、权限和缺失配置
  -> 用户确认
  -> 下载到 staging
  -> 校验包及各 manager manifest
  -> 建立/更新 MCP 配置草稿（不自动 trusted）
  -> 安装 Skill/Agent 到目标 scope
  -> 写安装锁与回执
  -> 若中途失败，回滚已写入部分
```

要求：

- 依赖解析须检测循环、冲突版本、缺失不可见依赖和 scope 不兼容；optional dependency 明确标注。
- 写操作尽量采用暂存目录 + 原子替换。跨 Skill/Agent/MCP 多个 manager 目前没有共同事务；Install Planner 必须保存前态并做补偿回滚，或按安全顺序先落内容再提交安装账本。
- 失败回执指出失败阶段和回滚结果。未完全回滚时标记 `needs_repair`，不能显示成成功安装。
- 同一个安装请求提供幂等键；重复请求返回已有安装状态，不复制目录或创建重复 MCP server。
- 安装不会调用 MCP 连接测试以外的任意用户代码。连接测试本身是外部网络/进程动作，应有超时、日志脱敏和明确触发。
- 已运行/已排队 Run 按现有 Run 快照语义继续使用其解析时的资源版本；安装更新只影响新 Run。

### 6.1 目标冲突规则

- 新安装遇到同名资源：默认拒绝并指出冲突项，用户选择替换或换 scope。
- `AgentManager` 的 project > global > distribution 覆盖优先级保持不变，但安装前显示将生效的版本和被覆盖项。
- Skill 同名不同 scope 可并存，安装计划展示 `/skill global/...`、`/skill project/...` 对应关系。
- MCP `server_id` 必须在目标 scope 唯一。市场 ID 与 server_id 解耦，映射可由安装者指定；重复安装默认更新同一集成实例，不创建重复条目。

## 7. 桌面版与 Web 版

### 7.1 共用层

- 同一市场条目/Release schema、签名验证和包校验规则。
- 同一搜索、筛选、详情、版本选择、依赖计划、权限确认、安装历史 UI 组件。
- 同一 manager facade 命令：`search/list/detail/plan/install/update/uninstall/rollback`。
- Adapter 决定目录、存储、凭证引用、运行时能力和可用安装 scope。

### 7.2 桌面版

- 安装目标：`user`（对应当前本机用户，概念上替代含糊的 global 展示名）或 `project`。底层第一阶段可映射既有 global/project manager。
- 可从私有市场下载；也保留开发者/高级管理中的本地目录、手动 Git 和上传能力。市场用户主流程不要求知道 Git URL。
- 本地 Skill 包脚本仍按受控 Runtime 路径运行；有桌面系统访问需求时必须通过现有文件/命令权限和审批，不因包被签名而自动放权。
- stdio MCP 可以本机运行，但安装依赖和启动服务分别确认；credential reference 由本机 Secret/环境存储 adapter 解析。
- 本机离线可安装已缓存并校验过的 release；目录新鲜度与包可用状态分别呈现。

### 7.3 Web 版

Web 的关键区别是下载、存储和执行都在服务器端。浏览器上传的是包内容，不是可被服务端读取的用户本机路径。

建议的安装 scope：

| Web scope | 所有人 | 运行时可见性 | 第一阶段策略 |
|---|---|---|---|
| `project` | 已授权项目的 owner/成员策略 | 仅该项目的 Run | 作为普通用户市场安装的首选目标；仍需确认 Runtime 对应目录是按 project 隔离 |
| `account` | 当前账户 | 该账户有权访问的项目 | 需要新增用户级资源根和每 Run 身份解析；不是当前 manager 现成的 global |
| `organization` | 组织管理员 | 组织授权的项目/用户 | 管理员安装；需显式可见性和启用策略 |
| `instance` | HydroAgent 部署管理员 | 整个 Web 实例 | 映射当前 Web 管理 API 的全局资源，仅管理员可修改 |

不得把 Web 的 `global` 直接展示成“我的个人安装”：它存于实例服务端 `STATE_ROOT`，对所有用户可能有运行影响。未建设 account scope 和普通用户写 API 前，普通 Web 用户只能安装到已授权且确实按用户隔离的 project scope；instance/organization 安装由管理员完成。

#### Web MCP 限制

- 远程 HTTP MCP：只允许管理员/组织策略许可的域名或 connector；凭证放服务端 Secret Store，并按用户/项目引用；不能将普通用户输入直接作为服务器任意 URL，以免 SSRF。
- stdio MCP：进程运行在 Web 主机，不是浏览器或用户电脑。普通用户市场安装默认不可启用任意 stdio 命令；仅允许管理员审核的预装 connector/镜像和受限运行器。不能从市场包里安装依赖或执行命令。
- SSE/HTTP 仍有服务端网络访问风险；配置、测试与调用都受出站网络策略、超时、审计和 secret 脱敏控制。
- 用户级 secret 需要用户到 credential resolver 的安全绑定；若部署目前只有 instance-wide env store，则该集成只能标记管理员共享凭证，不能冒充每用户连接。

### 7.4 API 权限

现有 `/admin/catalog/skills`、`/admin/catalog/agents`、`/admin/catalog/mcp` 管理接口保留为管理员维护接口，不把目录读取和安装权限强行塞进这些端点。

新增市场 API 按职责分离：

```text
GET  /market/sources
GET  /market/entries?kind=&query=&category=&source=
GET  /market/entries/{entry_id}
GET  /market/entries/{entry_id}/releases
POST /market/install-plans
POST /market/installations
GET  /market/installations?project_id=&scope=
POST /market/installations/{id}/update-plan
POST /market/installations/{id}/update
POST /market/installations/{id}/rollback
DELETE /market/installations/{id}

POST /admin/market/sources
POST /admin/market/releases/validate
POST /admin/market/releases
POST /admin/market/releases/{id}/publish
POST /admin/market/releases/{id}/withdraw
```

- 浏览权限由 source visibility 决定；安装写操作检查会话、CSRF、目标项目 ownership、访问 Key project 限制和可安装 kind/scope。
- Web 普通用户 API 必须调用现有 `require_owned_project`；管理员安装也不得跳过目标资源状态检查。
- 发布/撤回需管理员或明确的 publisher role；审计 actor、时间、源、版本和 digest。
- Desktop Runtime API 不承担 Web account auth，但必须用现有 Runtime write token/localhost trust 模型保护任何安装写操作。

## 8. UI 与用户流程

在现有 Settings 增加一个市场入口，另保留 Skills、Agents、MCP 作为“已安装资源/高级配置”管理入口。避免把市场再拆成三套互不相认的商店。

市场页面关注发现和安装：

- 类别 tabs：全部、Skills、MCP 集成、Agents；搜索、来源/类别/兼容性筛选。
- 条目行/详情：名称、用途、作者/组织、版本、适用平台、来源可信状态、最后更新。
- 详情显示：包含文件/脚本概况、依赖树、权限声明、需要的凭证、桌面/Web 可用状态、兼容版本、变更记录。
- 安装流程分步选择 release、target scope/project、依赖策略，展示新增/更新内容和能力请求，然后确认。
- 安装中展示阶段和可恢复错误；成功后给出“打开 Agent/查看 Skill/配置 MCP”的后续入口。
- 更新页展示可更新、被修改、本地锁定、依赖阻塞、Web 平台不支持和凭证未配置等状态。
- 所有按钮复用当前全局控件 token；市场布局以扫描列表、详情区和依赖检查为主，不使用营销式大 Hero 或卡片嵌套。

MCP 的凭证配置可在安装后进入现有 MCP 设置；市场安装不把 secret 放在包详情或安装回执中。Agent/Skill 的现有编辑、目录打开和手工 Git 安装留在已安装管理/高级操作，不应占据市场的主流程。

## 9. 存储与服务边界

建议先引入独立的 `market` 域，而不是把所有状态追加到三个资源 manager 的私有 provenance 文件：

```text
MarketCatalogProvider       # 私有 HTTP 目录/本地开发目录读取、缓存、ETag
MarketArtifactStore         # 不可变包存储与 digest 校验
MarketManifestValidator     # 市场和类型 schema、签名、兼容性校验
MarketDependencyResolver    # 依赖图和精确版本 lock
MarketInstallPlanner        # 只读计划、冲突和权限 diff
MarketInstallService        # stage / manager adapter / receipt / rollback
MarketInstallationStore    # 安装、版本锁、可见范围、状态和审计
SkillInstallAdapter         # 委托 SkillManager
AgentInstallAdapter         # 委托 AgentManager
McpInstallAdapter           # 转 MCP config；不自动 trust/enable
DesktopMarketAdapter       # 本地路径、桌面 secret/credential reference
WebMarketAdapter           # account/project/org/instance auth、隔离存储和 Secret Store
```

市场目录可由内网 HTTPS 服务提供。桌面版与 Web 版共用 API 契约，但 Web 后端访问组织目录的凭证保存在服务端；桌面用户使用其配置的组织身份或短期只读 token。市场鉴权凭据和 MCP 运行凭证是两个独立信任域。

持久化可分两阶段：桌面第一版把本地目录缓存与 SQLite/JSON 安装账本放入稳定 market state；Web 使用数据库保存来源、release、权限、安装主体和项目绑定，包体放受限对象存储/文件存储。必须可备份、迁移、审计和清理。不要让客户端传绝对服务端文件路径。

## 10. 安全、运行和审计

### 10.1 安装安全

- 拒绝路径穿越、绝对路径、重复归档路径、符号链接/reparse point、特殊设备文件、超限文件数/大小/解压总量和压缩炸弹。
- 所有包先写入 staging，解压路径必须保持在 staging 根下；检验清单、包内 manifest、目录名和 digest 后再进入 manager。
- 内容摘要采用 SHA-256；私有目录发布时签名并保留 key ID。签名校验失败、来源未知或已撤回 release 不能无提示安装。
- Git/URL 来源安装保留为高级/开发模式；市场安装以固定 release artifact 为准，不执行浮动 branch 的 HEAD。
- 保存包内文件列表与 digest，安装完成后 Runtime 可核对已安装文件是否被本地修改。

### 10.2 执行安全

- 私有签名说明发布来源，不意味着自动授权所有权限。
- Skill prompt、脚本、Agent 指令和 MCP server tool description 均是不可信输入，可能诱导工具调用；统一接受 Runtime policy 与审批。
- 脚本的执行主体、工作目录、可写目录、环境变量、网络和子进程权限要显式定义。市场第一版不宣称已有通用沙箱；若执行器无法落实所需限制，则 Web/桌面显示不可运行或只提供资源下载。
- MCP install、enable、trust、工具 allowlist 与执行审批是独立状态。目录安装不能把 `trusted=true` 作为副作用。
- 外部发布/写操作 Agent 必须在实际执行路径获得用户授权；市场声明用于预先告知，不替代运行时审批。

### 10.3 运行时版本固定

- 入队 Run 时记录实际 Agent、Skill、MCP 配置版本/摘要、market entry/release ID、依赖 lock 和权限快照。
- 运行中更新不能改变当前 Run 的 Agent/Skill 文件内容。需确保现有 Run snapshot/Skill hash 记录不只是 hash 元数据，而是内容能在审批恢复或重放期间稳定解析；若当前目录原地替换会影响恢复的 Run，则安装更新应采用版本目录+活动指针或延迟更新策略。
- MCP 连接配置/远端服务可能动态变化，Run 审计记录连接配置 fingerprint、server ID、发现工具及 allowlist；远端实现不受本地锁定保证。
- 卸载有正在运行或审批挂起的 Run 正在依赖该资源时，提示延迟清理或先停止关联 Run，不能破坏恢复能力。

## 11. 兼容与迁移

- 现存 local/git/external/builtin Skill、Agent、MCP 配置继续可见、可运行，不要求用户先迁移到市场。
- 现有来源 provenance 保持有效；市场安装新增 `market` 来源/market release ID，不修改已安装旧目录的 hash 语义。
- 现有 MCP server JSON 仍是 Runtime 权威配置；market descriptor 只生成/维护其来源记录与默认模板。
- 现有 Agent `schema_version: 2` 与市场 `schema_version: 1` 分别演进。
- 用户手工添加或复制进目录的 Skill 仍显示为 external/unmanaged；可通过“导入到私有市场”发布，不应因市场存在就停止扫描。
- 内置 distribution Agent 与市场安装 Agent 继续按现有覆盖优先级工作；安装前必须显示冲突。
- Web 已有管理员上传/Git安装 API继续可用，可后续改由 MarketInstallService 共用实现；过渡期不能悄悄改变授权语义。

## 12. 分期实施

### M0：合同和平台边界

- 冻结市场 entry/release schema、Skill/MCP/Agent adapter 映射与 scope 术语。
- 盘点 Skill 脚本的真实运行/引用路径，明确哪些是资源、哪些能执行。
- 验证当前 Web project Skill/Agent 目录对项目隔离；验证 MCP 凭证存储和 MCP Runtime 是否按用户/项目隔离。
- 决定私有目录服务部署形态、认证方式、发布者/审核角色。

### M1：只读私有目录与统一市场 UI

- 官方/组织目录提供版本列表和不可变 artifact 下载。
- 市场浏览、搜索、详情、兼容性、依赖和权限显示；不允许未知条目直接安装。
- Desktop/Web 共用展示 schema；根据 Adapter 显示各自可安装 scope 与平台支持。

### M2：安装计划和 Skill/Agent 安装

- 完成 staging、digest/signature 校验、依赖计划、冲突确认和安装回执。
- 接入 SkillManager/AgentManager，保存精确版本 lock、来源和可重现 artifact。
- 私有市场脚本作为 Skill 目录内容完整分发；当前 Runtime 不支持的脚本能力明确标示，不执行安装 hook。
- Web 首先仅对授权项目开放普通用户安装；instance/organization 仍由管理员控制。

### M3：MCP 集成目录

- 定义 MCP integration descriptor 与安全模板参数。
- 接入 MCP Manager；安装后需用户完成凭证/连接测试并显式配置 trust、enable、tool allowlist。
- 桌面提供远程与受控 stdio；Web 先支持批准的远程连接及管理员预装 connector，用户自定义任意 stdio 暂不开放。

### M4：更新、回滚和 Web 用户隔离

- 增加 update plan、权限 diff、可回滚发行物、修改检测、冲突/修复状态。
- 若产品需要 account scope，先实现身份隔离的资源目录和凭证 resolver，再开放账户级安装；不复用实例 global 假装账户级。
- 对正在运行/审批挂起的 Run 做版本固定/延迟替换支持。

### M5：发布与组织治理

- 发布者工作区、自动验证、审核/发布、撤回、版本审计和密钥轮换。
- 组织目录同步、可见范围、允许源策略、签名策略和支持的 Runtime 平台矩阵。
- 视需求增加导入现有 Git/归档资源到私有市场的发布流程。

## 13. 核心验收标准

- 同一 Skill/Agent release 的 digest 在桌面与 Web 安装后可验证一致，manifest 由现有 parser 接受。
- 安装计划能在任何写入前展示目标、版本、依赖、冲突、脚本/runtime 支持、MCP 权限和凭证要求。
- 一个 Agent 的依赖在解析后被固定到精确 release；市场上游发布新版本不改变已安装结果。
- MCP 市场安装绝不自动将服务器标为 trusted，也不把包内 secret 写进 MCP 配置。
- Web 普通用户无法安装/读取他人项目资源，无法修改 instance scope，不能以任意 URL/stdio 命令触发服务器端请求/执行。
- 归档攻击样例（路径穿越、symlink/reparse、重复项、超限包）被拒绝且不留下半安装状态。
- 更新失败可恢复旧目录/配置或明确标记 `needs_repair`；重复请求幂等。
- 桌面与 Web 对“本机目录、实例全局、个人账户、项目资源”的标签和行为没有歧义。
- 新 Run 的审计快照能指出实际 Agent/Skill/MCP release 和权限；审批恢复不被目录更新破坏。

## 14. 尚需产品决策

以下问题不阻塞架构方向，但应在 M0 冻结：

1. 私有市场是 HydroAgent 官方运营一个组织市场、每个组织部署自己的市场，还是客户端可配置多个来源？建议合同支持多个 source，产品首发只配置官方/组织批准源。
2. 市场服务与 HydroAgent Web 是同一部署还是独立服务？建议 API 与 artifact 存储解耦，首个部署可以同进程/同域。
3. Web 普通用户的 Skill/Agent 是否仅允许项目级安装，还是必须有账户级共享安装？建议先项目级，等资源与 Secret Store 的身份隔离具备后再做 account scope。
4. Skill 脚本的目标运行合同是什么？沿用 Agent `scripts.bundled` 路径、让 Skill 自己声明脚本入口，还是建设通用脚本执行器？建议首发只打包与展示声明，调用仍遵循已存在的 Agent/Runtime 路径，不引入自动发现执行。
5. MCP 首发支持哪些连接方式？建议桌面远程 HTTP + 已验证 stdio，Web 远程 HTTP + 管理员批准服务；Web 任意 stdio 延后。
6. 包签名由市场服务密钥签发还是由组织发布者签名？建议两者分层：发布者身份签名 + 市场发布批准回执；客户端至少校验市场认可的签名链与 digest。

## 15. 代码映射参考

- Skill 管理与包树校验：`backend/app/skills.py`
- Agent manifest、目录和依赖声明：`backend/app/agents.py`
- MCP 服务器配置与 transport：`backend/app/mcp.py`
- 桌面/Runtime API 路由：`backend/app/main.py`
- Web 账号、项目授权和管理员目录 API：`backend/app/web_auth.py`
- 前端 Skill/Agent/MCP API 分流：`frontend/src/api.ts`
- 前端现有资源管理页：`frontend/src/SkillSettings.tsx`、`frontend/src/AgentSettings.tsx`、`frontend/src/McpSettings.tsx`
- Agent 资源与 Runtime 装配设计：`docs/HyperAgent-外部Agent资源模型与装配设计.md`
- Web 多用户授权基线：`docs/HydroAgent-Web服务与统一访问Key总体设计-2026-10-26.md`

