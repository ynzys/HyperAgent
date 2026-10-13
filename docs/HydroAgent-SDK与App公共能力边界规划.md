# HydroAgent SDK 与 App 公共能力边界规划

> 文档状态：架构基线规划，2026-10-09
>
> 目标：让同一套公共 Runtime 能同时支持 HydroAgent 桌面版和独立的专有 Web App。本文先确定职责、合同和迁移顺序，再进入代码抽取；在边界没有稳定前，不把桌面主执行链路整体迁移到 SDK。

## 1. 结论先行

公共 SDK 应该承载 Agent 的执行能力，而 App 负责把产品环境提供给执行能力。两者的关系应当是：

```text
                         ┌────────────────────────────┐
                         │      Public Runtime SDK    │
                         │                            │
                         │  contracts                 │
                         │  run lifecycle             │
                         │  model/provider execution  │
                         │  agent definition          │
                         │  capability/approval       │
                         │  event and cancellation   │
                         └──────────────┬─────────────┘
                                        │ ports / injected providers
                    ┌───────────────────┴───────────────────┐
                    │                                       │
          ┌─────────▼─────────┐                   ┌─────────▼─────────┐
          │ HydroAgent Desktop │                   │ Specialized Web App │
          │                    │                   │                    │
          │ UI / Tauri         │                   │ HTTP / Web UI       │
          │ Store / projects   │                   │ users / tenants     │
          │ LocalEnvStore      │                   │ env / secret store  │
          │ workspace tools    │                   │ web tool policy     │
          └────────────────────┘                   └────────────────────┘
```

公共 SDK 不知道桌面窗口、Tauri、项目路径、桌面 SQLite、Web 用户、租户、HTTP 请求或某个 App 的配置目录。SDK 应统一提供模型配置合同、校验、管理 API 和凭据生命周期抽象；App 不应重复实现这些通用流程，但要注入适合自身安全边界的存储和授权适配器。App 也不应重新实现模型调用、Agent 生命周期、事件序号、审批等待和取消语义。

这不是把所有代码都移动到一个新包，而是把依赖方向改成：

```text
App adapter ──依赖──> SDK contracts / ports
SDK core    ──依赖──> injected ports
SDK core    ──不得依赖──> app.*、桌面 Store、Web framework
```

## 2. 当前代码的真实耦合

当前桌面后端已经有大量可复用能力，但它们和桌面产品状态混在一起：

| 现有位置 | 当前职责 | 边界问题 |
|---|---|---|
| `backend/app/models.py` | `ModelProfile`、Provider、请求协议、传输模式、模型能力 | 数据模型本身可复用，但与桌面 API/Pydantic 视图和本地存储一起演进 |
| `backend/app/store.py` | Profile、模型能力、Conversation、Run、Approval、附件、项目等持久化 | 一个 Store 同时保存 App 数据和 Runtime 数据，公共 SDK 不能依赖它 |
| `backend/app/env_store.py` | 桌面本地密钥/环境变量保存 | 这是桌面凭据后端 adapter；公共 SDK 通过统一的凭据接口访问，不直接读取桌面 `.env` |
| `backend/app/agents.py` | 解析 `AGENT.md`、作用域覆盖、Agent 资源目录、脚本路径 | Manifest 和 Agent 定义可复用；目录、安装、覆盖范围和资源读取属于 App/资源适配器 |
| `backend/app/skills.py` | Skill 目录、来源、内容指纹、项目/全局范围 | Skill 描述合同可复用；目录扫描和项目路径属于 App |
| `backend/app/mcp.py` | MCP 配置、信任、启停、项目/全局 scope | MCP client 协议可复用；服务器配置、信任和进程管理属于 App policy |
| `backend/app/service.py:RuntimeService` | 启动恢复、项目/会话校验、Profile/Agent/Skill/MCP 解析、权限快照、排队、启动执行 | 同时承担 App orchestration 和 Runtime orchestration，是主要拆分点 |
| `backend/app/runtime.py:RunRequest` | Deep Agents 执行所需全部内部字段 | 包含 `thread_id`、`project_path`、Profile、工具包、附件读取器等桌面内部对象，不能成为公共合同 |
| `backend/app/runtime.py:DeepAgentsAdapter` | LangGraph/Deep Agents、Provider transport、工具和 checkpoint | 执行内核可进入 SDK；checkpoint 路径、桌面工具和本地路径必须通过 port 注入 |
| `backend/app/main.py` | HTTP 路由、桌面状态、配置 API、密钥管理 | 保留 App 层；只通过 SDK facade 调用 Runtime |

已经实现的 `packages/hydroagent-runtime` 和 `DesktopRuntimeAdapter` 是边界验证基础，但不是最终抽取：当前 adapter 仍是桌面 RuntimeService 的桥接层，桌面主执行路径也仍然保持原样。

## 3. 四层目标架构

### 3.1 Contracts：跨 App 稳定的数据合同

这一层只放序列化安全、产品中立的类型。它不导入 FastAPI、Tauri、SQLite、Pydantic 桌面模型或 LangChain。

建议公共类型：

```python
ModelRef(
    provider="openai_compatible",
    model="qwen-plus",
    base_url="https://api.example.com/v1",
    request_protocol="chat_completions",
    temperature=0.2,
)

AgentDefinition(
    agent_id="specialist",
    version="1.0.0",
    instructions="...",
    model=ModelRef(...),
    capabilities=("builtin:web_search",),
    limits=AgentLimits(max_turns=40),
)
```

第一阶段应覆盖：

- `ModelRef`：Provider、模型 ID、Base URL、请求协议、温度、超时等非敏感参数；
- `ModelCapability`：上下文窗口、视觉输入等已探测能力及其来源；
- `CredentialRef`：凭据的逻辑引用或 resolver key，不包含明文；
- `AgentDefinition`：Agent ID、版本、指令、模型引用、能力声明、限制；
- `CapabilityDescriptor`：工具/能力 ID、版本、输入输出声明、是否需要审批；
- `ToolPolicy` 与 `ApprovalPolicy`：允许、拒绝、需要审批的决策；
- `SessionRef`、`RunRef`、`RunState`、`RunEvent`、`ApprovalRequest`；
- 稳定错误码和可回放事件合同。

合同的禁止内容：`thread_id`、`project_path`、`Store`、`Path`、桌面窗口句柄、HTTP Request、用户密码、API Key 明文、任意本地工具对象。

### 3.2 Runtime Core：独立的 Agent 执行和生命周期

Runtime Core 负责：

- 根据 `AgentDefinition` 创建一次执行；
- 解析模型并调用 Provider adapter；
- 管理 Run 状态机：queued、running、waiting_approval、succeeded、failed、cancelled；
- 事件序号、持久化、SSE/异步订阅所需的回放语义；
- 取消和协作式中断；
- Approval 请求、暂停、决定和拒绝；
- 输入、输出、工具调用和错误事件的公共脱敏；
- Run 快照：模型、Agent、能力和策略在入队时冻结，后续配置变化不影响已入队 Run。

Runtime Core 不负责：

- 用户登录、租户和权限主体；
- 桌面项目、Workspace、Conversation UI；
- Agent/Skill/MCP 的安装和目录扫描；
- API Key 明文的物理存储和 UI；
- 具体 App 的消息数据库、附件库和 HTTP 路由；
- 决定某个 App 是否允许 shell、文件系统、网络或 MCP。

### 3.3 Ports：由 App 注入的能力接口

Runtime Core 需要能力，但不拥有能力来源。必须通过明确的 port 注入：

| Port | SDK 需要什么 | 桌面实现 | Web 实现 |
|---|---|---|---|
| `CredentialResolver` | 根据 `CredentialRef` 取得一次性 secret | `LocalEnvStore`/系统密钥 | 环境变量、Secret Manager、租户密钥服务 |
| `ModelRegistry` / `ModelResolver` | 管理非敏感 Profile、校验配置并解析成可调用 Model | 桌面配置存储 adapter + 凭据 adapter | Web 配置库 adapter + 凭据 adapter |
| `CredentialStore` | 设置、替换、删除凭据；检查配置状态；按引用安全解析 | 本地加密文件/系统密钥链 adapter | Secret Manager/密钥服务 adapter |
| `AgentResolver` | 根据 Agent ID/version 取得冻结定义和资源引用 | AgentManager + Skill/MCP 适配器 | Web Agent registry 或代码内定义 |
| `ProviderTransport` | HTTP、proxy、超时、重试、流式响应 | 桌面系统/代理配置 | Web server 网络和服务端代理 |
| `CapabilityRegistry` | 提供允许的工具/能力实例 | workspace、MCP、附件、shell policy | Web 专有工具、远程 API、受限 MCP |
| `CheckpointStore` | 保存/恢复模型上下文检查点 | 桌面 runtime 目录或数据库 | Web 数据库/对象存储 |
| `RunStore` | Session/Run/Event/Approval 持久化 | 桌面 Store adapter | Web 数据库 adapter |
| `Clock`/`IdGenerator` | 测试和幂等 | 默认实现 | 默认或分布式实现 |

Port 的返回值必须是 SDK 合同或 SDK 内部抽象，不能返回桌面模型对象。所有 port 都应支持 fake 实现，方便 Web App 和合同测试。

### 3.4 App Adapter：产品存储和策略

App Adapter 做三类工作：

1. 把 App 的身份、项目、用户和配置映射为 SDK 的 `SessionContext`；
2. 依据 App policy 组装 `AgentDefinition`、模型 resolver、能力 registry 和凭据 resolver；
3. 把 SDK 的 Run/Event/Approval 映射到 App 的 API、UI、通知和审计记录。

桌面与 Web 的差异应在 adapter 中结束，而不是传播到 SDK：

- 桌面允许本地项目路径和本地 shell，Web 默认不允许；
- 桌面可以使用项目级 Agent/Skill/MCP，Web 使用租户级或应用内 registry；
- 桌面凭据可由本地 `.env` 管理，Web 凭据由部署环境或 Secret Manager 管理；
- 桌面 Session 可以映射到 Conversation，Web Session 可以映射到用户/租户会话；
- 两者都通过相同的 Run/Event/Approval 合同。

## 4. 模型能力边界

### 4.1 应抽取到公共 SDK 的部分

- Provider 枚举和别名归一化：OpenAI-compatible、Anthropic、Google GenAI；
- 请求协议：Chat Completions、Responses、Provider Native；
- Base URL 规范化和官方默认端点规则；
- 模型参数校验：model、temperature、超时、最大输出等；
- Provider adapter 的统一调用接口：非流式、流式、工具调用、结构化错误；
- `ModelCapability` 合同和 capability source；
- 代理模式的抽象：system/direct/proxy，但代理 URL 的来源属于 App；
- 模型调用错误到稳定 SDK 错误码的转换；
- 消息、工具调用、流式 delta 的内部中间合同。

### 4.2 SDK 统一管理、App 提供适配的部分

- 公共 SDK 提供 `ModelRegistry` / `ModelConfigService`：Model Profile 的统一 schema、增删改查合同、Provider/协议/参数校验、默认配置选择规则和能力探测接口；
- 公共 SDK 提供凭据管理合同：通过 `CredentialRef` 绑定凭据，支持设置/替换/删除、配置状态查询、脱敏视图和执行时解析；不同 App 调用同一套 API，不重复实现管理流程；
- SDK 定义 `ModelConfigStore` 与 `CredentialStore` ports，并可提供默认 SQLite、进程内或文件型实现（按安全要求选择）；
- App 注入实际持久化与密钥保护 adapter，并将 user/tenant/installation scope 作为明确上下文传入；SDK 不自行推断当前用户，也不绕过 App 授权；
- 执行时 SDK 通过 `CredentialResolver` 短暂取得 secret，并仅传给 Provider adapter。明文不出现在普通配置响应、Run 快照、事件、日志或异常中；
- 同一模型配置 API 可服务桌面设置页和 Web 管理页，UI 与产品授权由 App 各自负责。

因此，Key “由 SDK 管理”指统一管理其引用、绑定、生命周期、状态和调用路径，不等于所有宿主必须把明文存入同一个 SDK-owned 数据库。SDK 可提供安全默认实现；生产 Web 宿主通常注入 KMS/Secret Manager adapter，桌面可注入系统密钥链或本地加密存储。

### 4.3 必须留在 App 的部分

- Profile 管理 UI；
- 用户/租户身份、授权范围和配置可见性；
- 凭据物理后端的选择、密钥加密/托管策略和部署配置；
- 环境变量、系统密钥链或 Secret Manager 等具体后端 adapter；
- 默认 Profile 的产品选择；
- 当前用户/租户能看到哪些模型；
- Provider catalog 探测的触发权限和缓存位置；
- 桌面代理继承系统设置，Web 代理继承服务部署设置。

### 4.4 推荐公共合同

```python
class CredentialResolver(Protocol):
    async def resolve(self, ref: CredentialRef) -> ResolvedCredential: ...

class CredentialStore(Protocol):
    async def put(self, scope: ConfigScope, ref: CredentialRef, secret: SecretInput) -> None: ...
    async def delete(self, scope: ConfigScope, ref: CredentialRef) -> None: ...
    async def status(self, scope: ConfigScope, ref: CredentialRef) -> CredentialStatus: ...

class ModelConfigStore(Protocol):
    async def list_profiles(self, scope: ConfigScope) -> list[ModelProfile]: ...
    async def save_profile(self, scope: ConfigScope, profile: ModelProfile) -> None: ...
    async def delete_profile(self, scope: ConfigScope, profile_id: str) -> None: ...

class ModelResolver(Protocol):
    async def resolve(self, ref: ModelRef) -> ResolvedModel: ...

class ProviderAdapter(Protocol):
    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelDelta]: ...
```

`ModelRef` 可以进入 Run 快照；Profile 中只保存 `CredentialRef`，不保存 secret。`ResolvedCredential` 只能短暂存在于 Runtime 内存，不进入事件、日志、Run snapshot 或普通配置响应。配置接口返回是否已配置、凭据引用/标签等脱敏信息，不回显 Key。

## 5. Agent 能力边界

### 5.1 Agent 的公共本体

Agent 是“指令 + 模型引用 + 能力声明 + 限制”的版本化定义，不是某个目录对象：

```python
AgentDefinition(
    agent_id="release-planner",
    version="1.0.0",
    instructions="负责整理软件发布计划……",
    model=ModelRef(...),
    capabilities=(
        CapabilityRef("knowledge.search"),
        CapabilityRef("document.draft"),
    ),
    limits=AgentLimits(max_turns=40),
)
```

这部分应该由 SDK 校验、冻结和执行。Agent 的内容可以来自代码、数据库、Git、`AGENT.md` 或 Web registry，但来源不应进入 Runtime Core 的控制流。

### 5.2 Agent 资源和能力的归属

| 能力 | 公共 SDK | 桌面 App | Web App |
|---|---|---|---|
| Agent manifest schema | 校验器和版本合同 | 目录/安装/覆盖 | registry/数据库/代码部署 |
| Instructions | 冻结到 Run snapshot | 从 AgentManager 提供 | 从 Web registry 提供 |
| Skill 内容 | `SkillRef`、hash、只读内容接口 | global/project Skill 目录 | Web registry 或对象存储 |
| MCP | MCP client/call 合同 | server config、trust、进程生命周期 | 远程 MCP allowlist、租户策略 |
| 文件/命令工具 | Tool contract、审批语义 | workspace policy、shell sandbox | 默认禁用，改用受限 Web tool |
| 附件 | 输入内容/metadata 合同 | 本地附件存储与解析 | object storage、上传授权与扫描 |
| Subagent | delegation contract、预算、取消 | 桌面 Agent catalog | Web Agent registry |

Agent 定义不应包含绝对路径、可执行脚本路径或已解析的桌面工具对象。资源引用必须是逻辑 ID + 内容 hash；实际内容由 `ResourceResolver` 提供。

### 5.3 能力安全默认值

SDK 的默认策略必须是 deny-by-default：

- 未声明的能力不能被 Agent 调用；
- 需要外部副作用的能力必须声明 approval requirement；
- SDK 不因为桌面 App 允许 shell 就默认向 Web App 开放 shell；
- App policy 可以收窄 Agent 声明，但不能静默扩大 Agent 权限；
- 能力调用事件只输出脱敏摘要，不输出 token、headers、完整本地路径或任意文件内容。

## 6. Session、Conversation、Project 的边界

这三个概念必须分开：

| 概念 | 归属 | 含义 |
|---|---|---|
| `Session` | SDK | 一组 Run 的公共执行上下文和生命周期容器 |
| `Conversation` | App | 桌面聊天记录或 Web 对话页面的产品对象 |
| `Project` | App | 桌面项目/Workspace 或 Web 租户/知识域 |
| `Run` | SDK | 一次不可变输入和冻结配置的执行实例 |
| `Message` | App 或 SDK adapter | 面向 UI 的聊天记录；SDK 只需要受控的 Run input/output |

桌面可以采用 `session_id -> conversation_id` 映射，Web 可以采用 `session_id -> user/tenant conversation` 映射，但 `conversation_id` 不能出现在公共 SDK 必填合同中。`project_path` 更不能从 App 边界进入公共请求。

## 7. 持久化和恢复边界

Runtime 必须保证 Run 生命周期可恢复。这里需要明确：公共 SDK **有自己的 Runtime 存储域**，但它不拥有桌面/Web 的全部业务配置存储。

### 7.1 两个存储域

```text
SDK Runtime Store                         App Config / Product Store
────────────────────                     ──────────────────────────
Session                                   用户、租户、项目
Run 状态                                  Conversation / 聊天记录
Run Event 序列                            Model Profile 展示信息
Approval 状态                             Agent 来源、安装和目录
幂等键                                   Skill / MCP 配置
RunPlan / 能力快照                        Credential 引用和密钥
checkpoint 引用                           附件、知识库、审计和 UI 状态
恢复/中断记录                             Web/桌面产品设置
```

SDK Runtime Store 是执行引擎正常工作的必要部分；App Config Store 是产品对配置和业务数据的权威来源。两者可以在同一个数据库文件或同一个数据库集群中部署，但逻辑 schema、迁移责任和访问接口必须分开，不能因为物理上共存就让 SDK 依赖 App 的 `Store`。

### 7.2 SDK 自己负责的存储内容

SDK 应提供 `RuntimeStore` port 和至少一个参考实现 `SQLiteRuntimeStore`，负责：

- SDK 定义 `RunStore` 接口：Session、Run、Event、Approval、幂等键；
- SDK 提供 SQLite `InProcessRuntime` 作为单进程参考实现，数据根必须由宿主显式传入；
- 每个 Runtime instance 有独立的 schema/namespace，不能默认写入 HydroAgent 桌面数据目录；
- Session、Run、Event、Approval、幂等键和终态恢复记录由 Runtime Store 持久化；
- Run 入队时冻结 ModelRef、AgentDefinition hash、Capability policy 和 runtime version；
- checkpoint 与事件日志分开，不能把模型上下文 checkpoint 当作 App 聊天记录；
- SDK 负责 schema version、迁移、并发写入、事件 sequence 和恢复语义；
- SDK 不保存明文 API Key、OAuth token、用户密码或完整 HTTP headers。

`RuntimeStore` 的最小接口示意：

```python
class RuntimeStore(Protocol):
    async def create_session(self, record: SessionRecord) -> None: ...
    async def create_run(self, record: RunRecord) -> None: ...
    async def append_event(self, record: EventRecord) -> EventRecord: ...
    async def events_after(self, run_id: str, sequence: int) -> list[EventRecord]: ...
    async def save_approval(self, record: ApprovalRecord) -> None: ...
    async def set_run_status(self, run_id: str, status: RunStatus, *, error_code: str | None = None) -> None: ...
```

实际接口可以按实现细化，但不能把 `sqlite3.Connection`、桌面 `Store` 或 ORM session 暴露给公共消费者。

### 7.3 SDK 配置服务与 App 存储 adapter

SDK 不只定义模型合同，也提供 Profile 与凭据的统一配置服务；App 负责身份授权、UI 和物理存储 adapter：

- 桌面与 Web 都调用 SDK 的 `ModelConfigService` 管理 Profile、校验字段、设置默认项和绑定 `CredentialRef`；
- SDK 经 `ModelConfigStore` port 保存非敏感 Profile，经 `CredentialStore` port 管理凭据生命周期；桌面和 Web 提供各自的后端 adapter；
- 桌面 adapter 可使用桌面 Store 与系统密钥链/本地加密存储；Web adapter 可使用 Web 数据库与 Secret Manager/KMS；
- SDK 对外只返回脱敏的 Profile 和凭据状态；执行时凭据 resolver 才短暂读取明文 secret；
- App 将授权后的 `ModelRef`、`AgentDefinition` 和 `CapabilityPolicy` 交给 Runtime；SDK 将这些值的不可变快照写入自己的 Runtime Store；
- App 修改 Profile 或 Agent 后，只影响新 Run，已入队 Run 继续使用自己的快照。

因此，“模型和 Agent 独立于 App”表示配置 API、定义和执行合同由公共 SDK 统一提供；这不要求所有 App 使用同一物理数据库或密钥托管服务。多个 App 共享实现和合同，同时通过 scope 与 adapter 保持各自的用户/租户隔离及安全策略。

### 7.4 三种部署方式

| 模式 | Runtime Store | 适用场景 |
|---|---|---|
| Embedded SQLite | SDK 自带 SQLite 文件，宿主显式传 `data_dir` | 实验 Web App、桌面单进程、开发测试 |
| App database adapter | SDK 使用 App 注入的 SQLite/Postgres adapter | 需要统一事务或已有数据库的 App |
| Distributed runtime store | Postgres + queue + object storage/checkpoint backend | 多实例 Web 服务、长任务和水平扩展 |

首版 Web App 使用 Embedded SQLite 是合理的；进入多用户或多实例部署时，再切换 `RuntimeStore` 和任务调度实现，不改变公共 Run/Event 合同。

### 7.5 桌面和 Web 的具体连接方式

- 桌面：`DesktopRuntimeAdapter` 可以先把已有 `Store` 的相关表投影成 `RuntimeStore`，但不把整个 Store 作为 SDK 依赖；后续可将 Runtime 表逐步迁入 SDK-owned SQLite。
- Web：`InProcessRuntime` 直接使用自己的显式 `runtime-data`，用户/租户/Agent/Profile 数据另存 Web Config Store；不能把 Web 业务表塞进 SDK Runtime 表。
- 两边都可以共享同一个 SQLite/Postgres 实现，但必须通过 SDK port 接入，不能依赖彼此的 repository class。

### 7.6 当前实现与目标的差距

当前 `InProcessRuntime` 已经实现了 SDK Runtime Store 的最小 SQLite 参考实现：Session、Run、Event、Approval、幂等、取消和终态回放都在独立数据根中。下一步需要把它显式命名为参考 `SQLiteRuntimeStore`，并逐步把 `InProcessRuntime` 的状态机与存储接口分离。

当前 `DesktopRuntimeAdapter` 仍然通过桌面 `Store` 读取 Run 和事件，这是迁移过渡方案，不是最终边界。最终目标是：桌面和 Web 都通过 `RuntimeStore` port 接入，桌面 `Store` 只保存桌面业务数据。

Runtime 重启后，未完成 Run 应进入稳定 `interrupted`/`runtime_restarted` 语义，不假装继续执行。

当前 `InProcessRuntime` 仍然可以保留为 Web App 的本地参考实现；在分布式 Web 部署前，需要将存储和任务调度抽成 port。

## 8. 当前桌面代码的拆分目标

不直接重写 `RuntimeService`，按以下顺序拆解：

### 8.1 从 `models.py` 提取 provider-neutral contracts

提取并测试：

- `ModelProvider`、`RequestProtocol`、`TransportMode`；
- Provider/base URL/protocol/transport 归一化；
- `ModelRef`、`ModelCapability`；
- 错误和 capability source。

保留在桌面：

- `ModelProfile` 的桌面 ID、名称、默认项、创建时间；
- `api_key_configured`、本地 env 绑定；
- Desktop API request/response models。

### 8.2 从 `agents.py` 提取 Agent manifest schema

提取并测试：

- Agent ID/version/name/description/instructions；
- capability refs、skill refs、MCP requirements、limits；
- manifest parser 和 schema version；
- content hash/frozen definition。

保留在桌面：

- distribution/global/project 目录；
- 覆盖优先级和安装/删除 Git；
- 项目路径到 Agent root 的映射。

### 8.3 拆出 `RuntimeService._prepare_start`

拆成四步，且每一步有单独 port：

```text
App request
  ↓
AppContextResolver         # project/user/conversation policy
  ↓
AgentResolver + ModelResolver + CapabilityRegistry
  ↓
RunPlanBuilder              # 生成冻结的公共 RunPlan
  ↓
RuntimeCore.start(plan)     # 排队、执行、事件、取消、审批
```

`RunPlanBuilder` 的输出可以包含 profile/agent/capability snapshot，但不能包含 Store、Path、thread_id 或本地 callable；执行所需的 runtime handles 通过内部 port 解析。

### 8.4 将 `RunRequest` 分成公共计划和内部执行上下文

目标：

```text
Public RunRequest / RunPlan
  - run_id
  - session_id
  - prompt/input
  - AgentDefinition snapshot
  - ModelRef snapshot
  - CapabilityPolicy snapshot

Internal ExecutionContext
  - checkpoint handle
  - cancellation token
  - resolved credential
  - Provider client
  - tool runtime handles
  - App resource resolvers
```

`thread_id`、`project_path`、`SkillSources`、`McpManager`、`ToolBundle`、attachment reader 都只能出现在内部上下文或 adapter 实现中。

## 9. 两个消费者的目标组装方式

### 9.1 HydroAgent Desktop

```text
Desktop API
  → DesktopSessionAdapter
  → DesktopModelResolver(Store + LocalEnvStore)
  → DesktopAgentResolver(AgentManager + SkillManager + McpManager)
  → DesktopCapabilityRegistry(project policy + attachments + workspace tools)
  → Public Runtime Core
  → Desktop event/API adapter
```

桌面先保持现有主路径。第一步是让上述 resolver 能以旁路方式生成 `RunPlan`，与旧 `RuntimeService.start` 对比；验证稳定后，才迁移单一能力或单一入口。

### 9.2 Specialized Web App

```text
Web API
  → WebSessionAdapter(user/tenant)
  → WebModelResolver(config DB + Secret Manager)
  → WebAgentResolver(registry/code)
  → WebCapabilityRegistry(专有工具 allowlist)
  → Public Runtime Core
  → SSE/API adapter
```

Web App 不安装桌面后端，不读取桌面 SQLite，不调用 `app.main`，不依赖 `thread_id` 和项目路径。专有 Agent 的定义、模型引用和能力 allowlist 都由 Web App 自己提供给公共 Runtime。

## 10. 版本和依赖策略

建议将发行层次固定为：

| 包 | 作用 | 依赖 |
|---|---|---|
| `hydroagent-runtime-sdk` | 公共合同、Runtime Core、可测试参考实现、ports | Python 基础依赖；Provider/数据库按 extra 提供 |
| `hydroagent-runtime-sdk[openai]` | OpenAI-compatible Provider adapter | 对应 LangChain/HTTP 客户端 |
| `hydroagent-runtime-sdk[anthropic]` | Anthropic adapter | Anthropic 客户端 |
| `hydroagent-runtime-sdk[google]` | Google GenAI adapter | Google 客户端 |
| HydroAgent Desktop distribution | 桌面 App + Desktop adapters + UI | 可继续发行名 `hydroagent-runtime`，不能被 SDK wheel 覆盖 |
| Specialized Web App | 独立 App | `hydroagent-runtime-sdk` 版本依赖 |

公共包不能反向依赖 HydroAgent Desktop distribution。桌面发行包是否内置 SDK，应通过明确 dependency 或 vendored runtime 处理，但不能让两个发行包共享同一个 distribution 名称。

## 11. 分阶段实施计划

### M0：边界基线（当前阶段）

- 固化本文职责矩阵和禁止依赖；
- 列出当前 `RuntimeService._prepare_start` 的耦合点；
- 为公共合同、ports、adapter 建立命名规则；
- 不改桌面主执行路径。

验收：桌面和 Web 的职责能用同一张矩阵解释，所有新增公共类型都有归属。

### M1：公共 Model/Agent contracts

- 从桌面模型归一化函数提取 provider-neutral 模块；
- 增加 `ModelRef`、`CredentialRef`、`AgentDefinition`、`CapabilityDescriptor`；
- 增加 manifest parser 与快照 hash；
- 只保留纯数据和校验，不接 Store、不读环境变量。

验收：SDK 在无 HydroAgent import、无桌面数据库、无 API Key 的环境可以解析和冻结模型/Agent 定义。

### M2：Provider 和 resolver ports

- 实现 `CredentialResolver`、`ModelResolver`、`AgentResolver`、`CapabilityRegistry`、`ProviderAdapter`；
- 把 API Key 获取限制在 resolver；
- Provider 流式、工具调用和错误映射进入 SDK；
- 用 fake provider 完成模型调用合同测试。

验收：一个 headless consumer 可以使用 fake 或真实 provider 执行 Agent；事件中无 secret。

### M3：Runtime Core 接入 RunPlan

- 将现有生命周期 Runtime 改为消费冻结 `RunPlan`；
- 将 `RunRequest` 内部字段移入 `ExecutionContext`；
- 抽离 checkpoint、RunStore、事件总线 port；
- 保留当前 `InProcessRuntime` 作为单进程实现。

验收：Web App 可以不依赖桌面 backend 执行真实专有 Agent，取消、审批、回放和幂等测试全部通过。

### M4：Web App 真实模型和专有 Agent

- Web 配置存储和 Secret Manager adapter；
- 专有 Agent registry；
- Provider 配置 UI/API；
- 专有工具 allowlist；
- 真实流式模型端到端测试。

验收：Web App 只安装 SDK 和自身依赖即可部署，能够切换模型配置而不修改桌面代码。

### M5：桌面旁路验证

- Desktop resolver 生成 `RunPlan`；
- 新旧执行路径对比事件、状态、审批和权限快照；
- 先迁移不涉及项目工具的基础聊天 Run；
- 继续保持桌面安装升级兼容。

验收：桌面核心回归与旧路径一致，发现差异可通过 feature flag 回退。

### M6：按能力迁移桌面

- 逐步迁移模型、Agent、MCP、Skill、附件和 workspace tool；
- 每项能力都通过 Desktop adapter 注入；
- 最后才删除旧 RuntimeService 内重复逻辑。

验收：桌面主链路全面使用公共 Runtime，公共 SDK 不出现桌面依赖。

## 12. 测试和门禁

### SDK 合同测试

- ModelRef/AgentDefinition 校验、版本和 hash；
- Provider stream、tool call、错误映射；
- CredentialResolver 不泄露 secret；
- Run snapshot 冻结；
- Session/Run/Event/Approval/取消/幂等/after 回放；
- Runtime 重启和 interrupted 语义。

### Web App 测试

- 无 HydroAgent `app.*` import；
- 只依赖发布版 SDK；
- 真实配置 resolver + fake provider；
- HTTP/SSE/取消/Approval；
- 多用户或多租户隔离；
- 浏览器冒烟和移动布局。

### Desktop 回归

- 现有 API contract、Runtime、Run cancellation、progress、approval、MCP、Skill、附件和恢复测试；
- 新旧 RunPlan 对比测试；
- 安装包 smoke，确认 SDK distribution 不覆盖桌面 distribution；
- 迁移期间保留 feature flag 和回退路径。

## 13. 明确禁止的捷径

1. 不把 `RuntimeService` 或 `RunRequest` 直接 re-export 成公共 SDK。
2. 不让 SDK 读取桌面 `Store`、`.env`、项目路径或 `app.main` 全局对象。
3. 不把 API Key 放进 `ModelRef`、Run 请求、事件 payload 或 Run snapshot。
4. 不把 `AGENT.md` 的绝对目录、脚本路径和 `SkillSources` 直接暴露给 Web App。
5. 不让 Web App 通过安装桌面发行包来获得 Runtime。
6. 不在桌面迁移前删除旧路径；先旁路生成 RunPlan，再对比和逐项切换。
7. 不把“SDK 统一的模型/凭据配置服务”与“某个 App 的 Profile 管理 UI 和物理存储后端”混为一层。

## 14. 当前下一步

下一项研发任务应是 **M1 公共 Model/Agent contracts**，而不是给当前实验 Web App 直接接某个模型 SDK：

1. 建立 `packages/hydroagent-runtime/src/hydroagent_runtime/model_contracts.py`；
2. 建立 `agent_contracts.py` 和无路径的 manifest parser；
3. 从 `backend/app/models.py` 提取并复用 Provider/Protocol 归一化规则；
4. 为 Desktop 和 Web 各写一个 resolver fake；
5. 让实验 Web App 用 `AgentDefinition + ModelRef + fake provider` 运行；
6. 再接真实 Provider 和 Web 配置存储；
7. 桌面保持旧主路径，等 M2/M3 通过后再旁路验证。

这样才能真正达到目标：模型配置合同、模型与凭据管理流程以及 Agent 执行能力属于公共 SDK；用户/租户授权、配置 UI、凭据物理存储后端、Agent 来源和项目状态由各自 App 适配；桌面版和 Web 版共享同一套能力，而不是复制两套模型管理和 Agent 框架。
