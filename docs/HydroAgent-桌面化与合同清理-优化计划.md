# HydroAgent 桌面化与合同清理 优化计划

> 状态：历史计划，已于 2026-07-29 对齐。原始阶段描述停留在 S2，不能再作为当前实现状态。
>
> 当前实际状态：合同清理中的 `thread_id` 对外泄漏已移除；`canonical_path` 仍作为 v0 本机 Project 语义冻结至 S6；Tauri 开发壳、原生目录选择、项目/会话管理、右侧预览区、设置页、模型能力和上下文统计均已完成。运行时 Registry/池化、`WorkspaceRef` 迁移和可分发桌面包仍未实施。实现事实见 [当前实现与持久化边界](HydroAgent-当前实现与持久化边界.md)。此后陆续完成：Shell 面板可调节、预览区最大化切换、Native 预览安全加固、图片预览缩放/拖拽平移/徽章位置修复、Profile 模型手动增删（含后端删除接口）。
> 本文是一次围绕「Web UI 去留、桌面化、未来 Web/协同」的探查结论与可执行计划，不改变既有设计文档的路线，只补充「现在做什么、什么推迟、推迟到哪个节点」。

## 1. 本次探查的问题链

按讨论顺序，本轮回答了以下问题：

1. Web UI 是否为了兼容 Web + App？——不是。它是第一阶段最省事的交付形态；架构本意是将 UI 做成本机 API 上的薄层，未来换 Tauri 桌面壳。
2. 做成 Web + 本地目录双兼容难度大吗？——取决于「Web」的含义。单用户远程访问同一本机后端不难；多用户 SaaS 难，且难点不在「Web」，而在「本地目录」概念在服务端不成立。
3. 现阶段是否应直接桌面化？——在完成当前合同清理后，应做「开发壳」这一半（Tauri 窗口 + 原生目录选择），推迟「分发 + Python 打包」那一半；它不得阻塞 S3-S5。
4. Tauri 能否解决原生目录选择？——能，且比浏览器 File System Access API 干净得多，正好替换现有后端 tkinter hack。
5. 套 Tauri 壳是否可行？——可行性高，dev 壳约半天到一天，不碰数据模型与业务逻辑。
6. 未来扩展 Web 服务 / 协同 AI 是否要另外架构？——分叉「部署 + 产品表面」，共用「领域核心」；不是重写。
7. Foundation 可复用、遇真实需求再抽象是否可行？——可行，锚点是「第二个消费者 / 冻结合同」即 S6，而非「Web 需求出现时」。

## 2. 核心结论

### 2.1 Web 与「协同」是两件正交的事

- **多 Agent 协同**（多个 AI 配合完成一件事）：不需要新架构。deepagents 的 subagent 可在一个 Run 内完成，现有 `RuntimeAdapter` + Run/Event 合同装得下。
- **多用户 Web 托管**：难点是「本地目录」在服务端不成立（`canonical_path` + `LocalShellBackend`），需补租户、鉴权、sandbox、密钥服务。
- **多人实时协同**（多真人 + AI 共享会话）：最硬，直接打破两条数据模型硬不变量——「同一 Conversation 同时最多一个活动 Run」「一条 Conversation 对应一个 thread_id」。属于运行模型层面的改变。

难度排序：**多人协同 > 多用户 Web 托管 > 多 Agent 协同**。

### 2.2 三层架构：只有两层需要分叉

| 层 | 内容 | 本地 vs Web/协同 |
|---|---|---|
| 领域核心 | 数据模型、Run 状态机、Event/SSE 合同、RuntimeAdapter 端口 | 共用一套，不重写 |
| 部署/基础设施 | 存储并发、身份/租户、密钥、sandbox、workspace 来源 | 必须分叉 |
| 产品形态 | UI、协作 UX、workspace 语义 | 不同产品 |

「另外架构」的正确含义是：**同一领域核心，分叉部署 + 分叉产品**。Web 协同产品本质是 Foundation SDK 的第二个 app。

### 2.3 「遇真实需求再抽象」成立的前提

- 该推迟的是**机制**（remote workspace、租户、sandbox）——真实代码成本，无需求不写。
- 现在该守的是**合同干净**（不把「本地」焊进数据模型或公开 API）——几乎免费，撤销很贵。
- 「以后」的截止点是 **S6（提取与第二消费者检查）**，不是模糊的「Web 需求出现时」。S6 之前单一消费者 + 同仓 + 数据量极小，任何抽象都可原子完成。

## 3. 跑道剩余评估（backend/app/store.py + service.py）

### 3.1 已完成的公开合同清理

- **`thread_id` 泄漏（已清理）**：`ConversationDetail` 与前端 `Detail` 已不再包含 `thread_id`。内部绑定仍保留在 `runtime_bindings`，由 Runtime Adapter 使用；`backend/tests/test_store.py` 断言详情响应不含该字段。
- **`canonical_path` 在当前 `Project` 模型**（`store.py:729`）：它是 v0 HyperDesktop 的本机兼容数据，不得再被当作目标 Foundation 的公开模型。现有本机 App API 与 SQLite 可暂时保留该字段，以避免在单一消费者阶段触发 Project 路径链路的高风险迁移；从现在起冻结，不新增跨层或未来 SDK 消费者。它作为**文件系统概念**被真正触碰仅三四处：`open_project`（`store.py:195-196`）、`project_tree`（`main.py:166`）、`_execute` 传给 adapter（`service.py:206`）。

### 3.2 被正确封装的本地假设（该推迟，勿动）

- 进程内锁/任务表：`service.py:39-42` 的内存 dict，按 conversation_id 键——单进程假设，封装在 `RuntimeService` 内。
- 单写 SQLite：`threading.local()` + WAL + `BEGIN IMMEDIATE`。
- 无身份/租户：两文件中**无任何** `user_id`/`tenant_id`——是**缺失**而非**污染**，将来加列为 additive migration。
- 亮点：`service.events()`（`service.py:232-242`）轮询持久化事件日志 + 每订阅者独立游标，天然多订阅者/多机友好，已是正确形态。

### 3.3 判断

历史上有两类债：`thread_id` 已完成从公开详情合同删除；`canonical_path` 已冻结为 v0 应用语义，并在 S6 统一迁移。后者的存储与运行时改造现在不做，避免在 Project 路径链路上引入结构性风险。

## 4. 优化计划

### 4.1 已完成：清理 `thread_id` 合同泄漏

**影响排查结论（引用级全链路）：** GitNexus 评估为 MEDIUM：`ConversationDetail` 有 12 个直接导入/构造关联，`conversation_detail()` 有 5 个直接调用者，但没有受影响执行流；已逐一确认仅 `test_store.py:21` 读取 `.thread_id`，前端没有字段访问。

| 文件 | 改动 | 性质 |
|---|---|---|
| `backend/app/models.py:173` | 删除 `ConversationDetail.thread_id` 字段 | 纯删 |
| `backend/app/store.py:347` | 删除 `SELECT thread_id` 查询 | 纯删 |
| `backend/app/store.py:365` | 删除构造参数 `thread_id=...` | 纯删 |
| `frontend/src/api.ts:8` | 删除 `Detail` 类型中 `thread_id` 字段 | 纯删，前端无逻辑依赖 |
| `backend/tests/test_store.py:21` | 改为直接 `store.binding(id)` 断言 binding 存在 | 等价替换 |

- 内部 `thread_id` 用途保持不变（`service.py:156,161,205`、`runtime.py` 全部、`store.py:99` schema、`binding()`）——这些是 Foundation 内部映射 checkpoint 的合规用法。
- 验证：`pytest backend/tests/test_store.py`，并跑一次前端 `tsc -b` 确认类型无残留引用。

### 4.2 当前守门：冻结 `canonical_path`，不迁移

- 当前 `Project.canonical_path` 只视为 HyperDesktop v0 的本机应用数据；它不构成将来 Foundation `Project` 的公开字段定义。
- 不新增以路径为输入或输出的 Foundation 合同，不把路径继续传入新的 Core 服务、Capability 合同或第二消费者示例。
- 现有 `open_project`、目录树和运行时 adapter 保持不变；这不是一次 `WorkspaceBackend` 预实现。
- S6 再做一次有迁移的收口：`Project` 保留领域中立元数据，新增 workspace 引用；本机实现为 `LocalWorkspace(canonical_path)`，再将目录树与运行时根目录解析移到 `WorkspaceBackend`。

### 4.3 已完成：Tauri dev 壳

目标：把 UI 从浏览器搬进桌面壳，并在桌面路径上使用原生目录选择。浏览器开发回退暂保留后端 tkinter 目录选择，待浏览器入口退出主验收路径后再删除。**不含**打包/签名/自动更新/Python bundling。

- 加 Tauri 脚手架（需 Rust 工具链，`src-tauri/`，`devUrl` 指向 `127.0.0.1:7173`，后端 dev 期手动起）。
- `main.py:33` CORS 白名单增加 Tauri origin（Windows 为 `http://tauri.localhost`）。
- 前端 `chooseProjectFolder()` 在 Tauri 内改为「Tauri dialog `open({directory:true})` + 现有 `/projects/open`」；浏览器开发模式继续调用 tkinter 端点作为回退。
- `EventSource`（`api.ts:61`）与文件树 HTTP 在 webview 内正常工作，不动。
- 记账点（暂不改）：`api.ts:1` 写死的 `const API = "http://127.0.0.1:8765"` 是未来 sidecar 化时后端地址注入的接缝。

此项在完成 4.1 后可与 S3-S5 并行，必须复用同一 React UI 和本机 HTTP/SSE API；它不得阻塞切片推进，也不改变 Foundation 合同。

### 4.4 阶段顺序与交付门槛

| 时点 | 交付 | 退出条件 |
|---|---|---|
| 已完成 | 公开 `thread_id` 清理、`canonical_path` 冻结、Tauri dev 壳、项目/会话工作台、设置与上下文统计、工具权限管理、原生工具挂载、审批链路 | 详情 API 无 runtime key；浏览器与 Tauri 复用本机 HTTP/SSE API；原始项目目录不被删除；PermissionPolicy 预设管理可用；原生 interrupt → Approval → resume 完整 |
| S3 | Run 回放、失败/取消/恢复 | 审批 resume 链路已实现；以"只依赖规范事件重放完成 Run"为标准完成关闭 |
| S4 | Approval 状态机与拒绝语义 | 刷新后审批仍可恢复，拒绝无副作用；当前原生 interrupt → WAITING_APPROVAL → resume 链路已验证 |
| 已完成并行项 | Tauri dev 壳和原生目录选择 | 与浏览器复用同一 UI/API；不含分发和 Python 打包 |
| S5 | 按需能力、内置 `web_research`、后续 MCP provider 验证 | 普通聊天无额外工具；联网研究作为内置能力可追溯；MCP 不作为第一版用户可见入口 |
| S6 | `WorkspaceRef` / `WorkspaceBackend` 迁移、提取和第二消费者检查 | Foundation `Project` 无本地路径；第二类 App 只经公开合同工作 |
| S6 后 | Python sidecar、安装包、签名、更新 | 由稳定的桌面生命周期和发布需求驱动 |

### 4.5 守门原则（贯穿 S3–S6，几乎免费）

1. 未来 Foundation 公开合同保持**领域中立**：不出现 `thread_id`、本地路径、`tenant_id` 假设。当前本机 App API 的 `canonical_path` 是已冻结的 v0 例外，不得再扩展。
2. 本地专属逻辑留在**实现层与 adapter**，勿爬进 Core 公开面。
3. 尽量长时间保持 **Foundation 单一消费者**，以维持「改核心 + 改消费者」可原子完成的窗口。

### 4.6 推迟到 S6 / 真实需求（现在不写）

- `WorkspaceBackend` 抽象（Project 由绑 `canonical_path` 改为绑 workspace 引用；本地为 `LocalWorkspace`）——迁移门轴已定位在三四处，数据量可控；但必须与 S6 的公开合同提取和第二消费者检查一并完成。
- 身份/租户列、密钥服务化、sandbox backend、多机锁/任务队列。
- Python 后端打包、签名、跨平台安装、自动更新。
- 多人实时协同（打破单活动 Run 的新运行模型）——真需求出现再设计。

## 5. 一句话总结

桌面化现在只做不改变合同的开发壳，分发留待 S6 后；Web/协同靠「同核心、分叉部署+产品」而非重写。当前删除 `thread_id`，冻结 `canonical_path`；S6 才将它迁移为 workspace 引用并完成第二消费者检查。
