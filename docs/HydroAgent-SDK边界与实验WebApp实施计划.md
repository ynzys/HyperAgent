# HydroAgent Runtime Package 与实验性 Web App 实施计划

> 公共能力抽取和 SDK/App 职责的完整边界，以 [HydroAgent SDK 与 App 公共能力边界规划](./HydroAgent-SDK与App公共能力边界规划.md) 为准；本文保留既有 SDK 实验记录。当前 Web 交付顺序和多用户设计以 [HydroAgent Web 模式与多用户改造详细设计](./HydroAgent-Web模式与多用户改造详细设计.md) 为准。

> 状态：M0/M1/M2 已完成；桌面 Runtime adapter 已实现并通过回归测试。SDK/Runtime 实验保留但不阻塞 Web 第一版；Web App 改为直接通过 HTTP 复用 HydroAgent Python Web Server，具体方案见新的 Web 模式设计文档。
>
> 当前基线：HydroAgent `0.2.52`，桌面端是现有消费者；本计划增加第二个独立消费者：一个位于 HydroAgent 仓库之外的实验性专有 Web App。
>
> 本文定义阶段 2 的目标和实施边界。阶段 2 指“版本化 Runtime package + 独立 Web App”，不要求立即把 Runtime 拆成远程服务，也不要求物理拆分 Foundation/App 数据库。

## 1. 目标

本轮要交付两个结果：

1. HydroAgent 提供一个可独立安装、版本化、没有桌面依赖的 `hydroagent-runtime` Python package；
2. 在 HydroAgent 仓库之外建立一个实验性专有 Web App，使用该 package 完成一条真实的 Agent 业务闭环。

实验 Web App 是第二个消费者，用来验证 Runtime 与 App 的边界是否足够稳定。它不是 HydroAgent Desktop 的 Web 皮肤，也不读取桌面端数据库、配置或用户数据。

目标关系如下：

```mermaid
flowchart LR
    Runtime["hydroagent-runtime\n版本化 Runtime package"]
    Desktop["HydroAgent Desktop\nTauri + React"]
    Web["specialized-agent-web\n独立 Web App"]
    Desktop --> Runtime
    Web --> Runtime
```

## 2. 阶段 2 的定义

阶段 2 不是“把所有后端代码一次性重写成 SDK”，而是建立一个最小、清晰、可发布的公共 Runtime 层。

### 2.1 必须具备

- package 有独立的 `pyproject.toml`、版本号和构建产物；
- 外部 Web App 可以只安装 package，不安装 Tauri、React 或 HydroAgent Desktop；
- 外部 App 只依赖公开的 `RuntimeFacade`、数据模型、事件模型和异常合同；
- Runtime 配置、数据根和密钥来源可以显式注入；
- 桌面端和 Web App 都可以复用 Run、Event、Approval、取消、失败和恢复语义；
- 有独立的 package 测试和外部消费者合同测试；
- package 升级通过版本号和兼容策略管理。

### 2.2 本轮不要求

- Runtime 立即变成独立 REST/SSE 服务；
- Foundation 与 App 物理拆库；
- 多租户、远程执行、容器沙箱或云端队列；
- Runtime Registry / Agent Pool；
- MCP OAuth、插件市场、自定义 Tool 市场或完整 M5b；
- 把所有现有 `backend/app` 模块立即迁移到新目录；
- 让实验 Web App 复刻 HydroAgent Desktop 的全部功能。

## 3. 三类边界

### 3.1 Runtime 公共层

Runtime 层负责通用执行事实：

- Session、Conversation、Message、Run；
- Run 状态机、事件序列和 SSE 语义；
- 模型 Provider 与模型配置解析；
- Agent Profile 装配；
- Capability Resolver 和 Run 快照；
- Approval、取消、失败、恢复和重试边界；
- 必要的附件和工具执行合同；
- Runtime checkpoint 和运行时资源生命周期。

Runtime 层不得假设调用方一定是桌面应用，也不得把 Tauri、浏览器 localStorage、本机目录选择或桌面 UI 状态写入公共合同。

### 3.2 App 层

每个 App 自己负责产品语义：

- 用户登录和身份；
- 业务数据库和业务对象；
- 专有 Agent 的业务流程、提示词和结果模型；
- 页面、路由和产品交互；
- 业务级权限和审计；
- 部署配置、域名和通知。

桌面端的本地目录、Tauri 原生能力、本机设置和桌面数据目录属于 Desktop Adapter；实验 Web App 不应依赖它们。

### 3.3 部署适配层

部署适配层负责把 Runtime 接到不同环境：

- `RuntimeConfig`：数据根、日志、模型配置、运行模式；
- `SecretStore`：桌面本地 `.env`、Web App 的服务端 Secret Manager 或测试内存实现；
- `WorkspaceBackend`：本地工作区、远程对象存储或专有 App 的受限资源；
- `EventSink` / `EventSubscriber`：进程内订阅，未来可替换为服务端 SSE 或消息队列；
- `RuntimeStore`：当前 SQLite 实现，未来可替换为服务端存储。

第一阶段只实现本地/单进程适配器，但接口不能把本机路径和桌面数据根固化成唯一方案。

## 4. 推荐仓库与目录结构

### 4.1 HydroAgent 仓库

```text
HydroAgent/
├── packages/
│   └── hydroagent-runtime/
│       ├── pyproject.toml
│       ├── src/
│       │   └── hydroagent_runtime/
│       │       ├── __init__.py
│       │       ├── facade.py
│       │       ├── contracts.py
│       │       ├── events.py
│       │       ├── errors.py
│       │       ├── config.py
│       │       └── adapters/
│       └── tests/
│           ├── test_facade_contract.py
│           ├── test_events.py
│           └── test_lifecycle.py
├── backend/
│   └── app/
│       └── desktop_api/
├── frontend/
└── docs/
```

`packages/hydroagent-runtime` 是目标公共层。现有 `backend/app` 可以在迁移期间继续保留内部实现，但新 Web App 不得直接导入它的内部模块。

迁移初期允许 package 内部通过兼容桥复用现有实现，前提是兼容桥不把桌面路径、桌面路由和桌面专用状态暴露给公共合同。后续再逐步把实现模块迁入 package。

### 4.2 实验 Web App 仓库

```text
specialized-agent-web/
├── app/
│   ├── api/
│   │   ├── routes_auth.py
│   │   ├── routes_business.py
│   │   └── routes_runs.py
│   ├── agent/
│   │   ├── profile/
│   │   ├── prompts/
│   │   └── workflow.py
│   ├── domain/
│   ├── runtime_adapter.py
│   ├── settings.py
│   └── main.py
├── web/
├── migrations/
├── tests/
│   ├── test_business_api.py
│   ├── test_runtime_consumer_contract.py
│   └── test_auth_boundary.py
├── pyproject.toml
└── README.md
```

专有 Web App 的 `runtime_adapter.py` 是唯一允许接触 Runtime package 的位置之一。业务代码使用自己的领域服务，不直接调用 Runtime 内部对象。

## 5. 公共 Runtime 合同

第一版不公开现有 Store 的全部方法，也不公开 LangGraph 对象。建议先提供以下最小合同：

```python
class RuntimeFacade:
    async def create_session(self, request: CreateSessionRequest) -> SessionRef: ...
    async def start_run(self, request: StartRunRequest) -> RunRef: ...
    async def get_run(self, run_id: str) -> RunState: ...
    async def subscribe_events(self, run_id: str, after: int | None = None): ...
    async def cancel_run(self, run_id: str) -> None: ...
    async def decide_approval(self, request: ApprovalDecisionRequest) -> None: ...
```

实际类型名称可以随实现调整，但必须满足以下规则：

- 对外只返回稳定 ID、状态、时间、序号和必要的业务安全字段；
- 不返回 LangGraph `thread_id`；
- 不返回 API key、完整 Header、内部文件路径或未经脱敏的 Runtime 配置；
- 事件序号可用于断线续传和重复消费去重；
- 终态、取消、审批和失败语义与桌面端保持一致；
- 所有跨边界异常都有稳定的错误类型或错误码。

建议的核心类型包括：

```text
RuntimeConfig
CreateSessionRequest / SessionRef
StartRunRequest / RunRef / RunState
RunEvent
ApprovalRequest / ApprovalDecisionRequest
RuntimeError / RunNotFound / ApprovalRequired / ConflictError
```

## 6. 配置、数据与密钥隔离

阶段 2 必须明确“同一 Runtime 代码”不等于“共用同一数据根”。

### 6.1 桌面端

```text
Desktop App
  └── %USERPROFILE%\.hydroagent 或开发专用数据根
```

桌面端可以继续使用本地 `.env`、SQLite 和 Tauri 配置，但这些都由 Desktop Adapter 负责提供。

### 6.2 实验 Web App

```text
specialized-agent-web
  ├── 自己的业务数据库
  ├── 独立 Runtime 数据根
  ├── 独立日志目录
  └── 独立服务端 SecretStore
```

实验 Web App 不得读取桌面端的：

- `foundation.sqlite3`；
- `runtime/langgraph.sqlite3`；
- `%USERPROFILE%\.hydroagent\.env`；
- 桌面端开发数据根；
- 桌面端写令牌。

### 6.3 Workspace

专有 Web App 第一版默认不开放本地 Shell 和任意宿主目录。若业务确实需要文件输入，使用专有 App 自己管理的上传目录或受限 WorkspaceBackend，不能把 `canonical_path` 直接作为 Web API 参数。

## 7. 桌面端的迁移策略

桌面端不需要改成 Web App，也不需要依赖实验项目。它的作用是作为第一个现有消费者，验证迁移不会破坏当前产品。

推荐顺序：

1. 新增 Runtime package 和兼容桥；
2. 让 package 合同覆盖一个最小 Run 流程；
3. 为桌面端增加 package contract adapter；
4. 保留现有桌面 API 路由，对外行为不变；
5. 将桌面 API 的 Runtime 调用逐步切到 package；
6. 桌面端和实验 Web App 同时通过 contract tests；
7. 稳定后发布第一个预览版本。

桌面 UI、Tauri 配置和桌面专用 API 可以继续留在现有位置，不需要为了本轮目标全部重排。

## 8. 实验 Web App 的最小产品范围

实验 Web App 不追求复制 HydroAgent 的通用能力。它只验证一个专有 Agent 的完整业务闭环。

建议首批范围：

- 一个明确的业务输入页面；
- 一个专有 Agent Profile 或等价配置；
- 一次 Run 的启动和流式状态展示；
- 结果页面或报告持久化；
- 取消 Run；
- 必要时处理一个 Approval；
- 失败、重试和刷新恢复；
- 一项可验证的 Web/模型能力，例如受控 Web Research 或专有资料分析。

首批不开放：

- 任意文件系统访问；
- 任意 Shell；
- 用户自定义 MCP Server；
- 通用 Skill 市场；
- 多 Agent 市场；
- 让终端用户配置模型 API key。

## 9. 实施里程碑

### M0：基线盘点和合同清单

目标：把当前代码中的 Runtime 能力、桌面能力和暂不支持能力列清楚。

交付：

- Runtime 公共合同清单；
- 桌面专属依赖清单；
- Web App 不可依赖清单；
- 现有 Run、Event、Approval、取消和恢复行为的测试映射；
- `hydroagent-runtime` 的版本和发布策略。

验收：没有未决的“外部 App 是否可以调用”问题；每个公开类型都有归属和用途。

**实施快照（2026-10-09）**：`backend/app/service.py` 中的 `RuntimeService` 构造过程绑定 `Store` 并执行启动恢复、清理和修复；`backend/app/runtime.py` 中的 `RunRequest` 直接暴露 `thread_id`、`project_path`、Profile、能力和附件等内部执行字段。因此它们不会直接成为公共 SDK 合同。GitNexus 对两者的调用关系报告不完整（`lower-bound`，影响风险为 `UNKNOWN`），迁移时需保留兼容面并扩大源码/测试检查。桌面 sidecar 入口是 `backend/runtime_entry.py`，不是公共 Python import 包。

现有 `backend/pyproject.toml` 继续以 `hydroagent-runtime` 发行，必须保持这个发行名以兼容已经安装的桌面后端用户。新的 `packages/hydroagent-runtime` 采用独立 `pyproject.toml` 和 `src` 布局，发行名为 `hydroagent-runtime-sdk`，Python 导入名仍为 `hydroagent_runtime`。两者不能通过同一个 pip distribution 名互相升级或覆盖。当前公开的是配置、数据合同、异常类型和 `RuntimeFacade` Protocol；Protocol 仅声明边界，不代表可执行 Runtime 已交付。

### M1：Runtime package 骨架

目标：建立可构建、可安装的 package。

交付：

- package `pyproject.toml`；
- `src/hydroagent_runtime` 公共入口；
- 版本号和构建命令；
- 不导入 frontend/Tauri 的 import smoke test；
- package 单独安装测试。

验收：在没有 frontend 和 Tauri 依赖的环境中可以安装并导入 package。

**实施状态**：已完成独立 wheel 构建、公共包 editable 安装、导入检查和 3 项包合同测试。发行身份已修正为 `hydroagent-runtime-sdk`：桌面后端继续保留 `hydroagent-runtime`，避免公共包覆盖已安装的桌面后端。当前是合同/API 骨架，不包含可执行 Runtime Adapter；因此 M1 完成仅表示包可构建、可独立导入，M2 仍需接入可运行的 headless Facade 并通过完整消费者生命周期测试。

### M2：Facade、配置和事件合同

目标：把外部消费者真正需要的执行能力收敛到稳定入口。

交付：

- `RuntimeFacade`；
- `RuntimeConfig` 和显式数据根；
- Session/Run/Event/Approval 公共模型；
- 稳定错误码；
- 事件序号、`after` 续传和终态语义；
- 不暴露 `thread_id` 和敏感配置的测试。

验收：一个 headless Python consumer 可以完成创建 Session、启动 Run、读取事件、取消和处理 Approval。

**实施状态（2026-10-09）**：已加入 `InProcessRuntime`。它使用消费者显式提供的 `RuntimeConfig.data_dir` 建立独立 SQLite 数据根，持久化 Session/Run/Event/Approval；提供事件 `after` 续传、幂等键、取消、Approval 等待/决定和终态回放。Agent 执行器通过 `RunContext` 注入，只能发出公共事件、检查取消或请求 Approval，不接触桌面 `Store`、`thread_id` 或本机路径。

### M3：桌面消费者接入

目标：确保 package 边界不会破坏现有桌面端，并让现有执行器可通过公共合同被调用。

交付：

- Desktop Adapter；
- 现有桌面 API 的兼容接入；
- 关键后端回归测试；
- 桌面开发启动和已有质量门禁通过。

**实施状态（2026-10-09）**：已加入 `backend/app/runtime_sdk_adapter.py`。`DesktopRuntimeAdapter` 将公共 Session/Run/Event/Approval 操作映射到现有 `Store` 与 `RuntimeService`，保留取消、审批和事件续传能力；状态和错误被投影为 SDK 合同，事件中的路径、密钥和内部 action payload 做保守过滤。adapter 采用注入方式，不改变桌面现有 API、SSE 路由或安装包依赖；桌面回归 176 项、SDK 测试 7 项通过。

验收：桌面聊天、审批、取消、恢复和 SSE 回放行为与迁移前一致。

### M4：预览 package 发布

目标：让 package 可以被外部仓库以版本依赖安装。

交付：

- `hydroagent-runtime 0.3.0a1` 或等价预览版本；
- wheel 构建和安装验证；
- CHANGELOG 和升级说明；
- package API 兼容策略；
- 外部消费者模板或最小合同样例。

验收：干净环境只安装 package，即可运行 headless contract test。

### M5：实验 Web App

目标：在独立仓库实现一个真实专有 Agent 产品闭环。

交付：

- 独立 Web 前端和业务 API；
- 独立业务数据库；
- 独立 Runtime 数据根和 SecretStore；
- 专有 Agent 配置和业务流程；
- Run 状态、事件流、取消、错误和刷新恢复；
- 不依赖 HydroAgent Desktop 的部署脚本。

验收：专有 Web App 可以在没有 HydroAgent Desktop、frontend 和 Tauri 的环境中启动并完成一轮真实业务任务。

### M6：第二消费者验收与边界收口

目标：用实验 Web App 反向验证 package 是否真的可复用。

验收重点：

- 外部 App 只使用公开 package API；
- 升级 package 后业务代码无需访问内部模块；
- Runtime 数据与业务数据相互隔离；
- 一个 App 的取消、失败和恢复不会污染另一个 App 的数据根；
- 事件断线续传、重复消费和终态回放正确；
- 桌面端和 Web App 的合同测试同时通过。

## 10. 测试计划

### Package 单元测试

- 公共模型序列化和反序列化；
- RuntimeConfig 数据根和 SecretStore 注入；
- Run 状态转换；
- 事件序号、断线续传和去重；
- Approval 决策、取消和终态竞争；
- 敏感字段脱敏；
- 不导入桌面模块。

### Desktop 回归测试

- 普通聊天；
- 工具审批和恢复；
- Run 取消；
- SSE 回放；
- 重启恢复；
- 现有后端和前端质量门禁。

### 外部 Web App 合同测试

- 干净环境安装 package；
- 创建会话并启动专有 Run；
- 读取增量事件和终态事件；
- 刷新后从 `after` 继续读取；
- 取消和失败恢复；
- Approval 通过/拒绝；
- Runtime 数据根与业务数据库隔离；
- 不依赖 Tauri、桌面目录和桌面 `.env`。

### 发布前检查

- package wheel 内容审查；
- `pip install` 后 import smoke；
- `git diff --check`；
- GitNexus 变更影响检查；
- 桌面端质量门禁；
- 实验 Web App 独立启动和最小业务冒烟。

## 11. 安全和可靠性要求

- Web App 的浏览器请求不能直接获得 Runtime 写令牌；
- 用户身份和业务权限由 Web App 管理；
- Runtime 只接收已校验的业务请求，不接收任意本机路径；
- Runtime 的 API key 只由服务端 SecretStore 读取；
- 日志、事件和异常不得记录完整 API key、Authorization Header 或内部路径；
- 外部 App 的业务 ID 与 Runtime ID 分开映射；
- 取消必须绑定具体 Run，不能通过 Conversation 或模型配置误取消其他任务；
- Runtime 数据根必须按应用或部署实例隔离；
- 不因 package 复用而默认开放 Shell、MCP 或工作区写入。

## 12. 未来服务化的兼容方向

阶段 2 的 Facade 应保留未来替换为 HTTP Client 的可能性：

```text
业务代码
   ↓
WebAppRuntimeAdapter
   ├── InProcessRuntimeAdapter   # 阶段 2
   └── HttpRuntimeAdapter        # 阶段 3
```

业务层只依赖 Adapter 合同。将来 Runtime 独立服务化时，替换 Adapter，不重写专有 Agent 的业务领域和 Web 页面。

阶段 3 需要额外增加：

- Runtime 服务认证和服务间授权；
- REST/SSE API 版本；
- 多租户隔离；
- 队列和 Worker；
- 远程附件和对象存储；
- 限流、重试、观测和部署编排。

这些不是阶段 2 的验收条件。

## 13. 主要风险与控制措施

| 风险 | 控制措施 |
|---|---|
| package 只是重新包装内部模块，边界仍不稳定 | 只允许外部 App 使用 Facade 和公开合同；增加 import lint 和消费者合同测试 |
| 为了 SDK 一次性迁移全部后端 | 采用兼容桥，按实际消费者需求渐进迁移 |
| 桌面端回归 | 先迁移最小 Run 路径，保留现有 API，逐批切换并跑完整回归 |
| Web App 误用桌面路径和密钥 | `RuntimeConfig` 显式注入；Web App 自有数据根和 SecretStore |
| 过早设计多租户和远程服务 | 阶段 2 只做单部署、单进程和独立仓库 |
| Runtime Pool 提前引入并污染隔离 | 暂不实现 Pool；先完成边界、生命周期和第二消费者验证 |
| 公共合同被专有业务反向定制 | 专有业务模型留在 Web App，不进入 Runtime package |

## 14. 当前决策

本项目下一阶段按以下顺序推进：

1. SDK/App 边界冻结和 Runtime package 骨架；
2. Facade、配置、存储和事件合同；
3. 桌面端消费者接入与回归；
4. 预览 package 发布；
5. 独立仓库实验 Web App；
6. 第二消费者验收和边界收口；
7. 根据真实使用数据再评估 Runtime Pool 和服务化。

长期后置事项：飞书办公 capability、图片 OCR、钉钉/企业微信、MCP OAuth、自定义 Tool 市场、深度审计的完整版本、跨 Provider Research、物理数据库拆分和多租户服务化。

本计划的完成标准不是“抽出了最多代码”，而是：**桌面端和一个独立 Web App 可以依赖同一套版本化 Runtime 合同，双方拥有各自的 UI、业务数据、配置和部署方式。**
