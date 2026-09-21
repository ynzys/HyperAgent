# HydroAgent 概念与常见问题

> 状态：持续维护的知识文档。
> 用途：记录设计与实现过程中的常见疑问；本文优先解释边界和机制，不替代代码、测试或正式设计稿。
> 当前系统的存储、合同与交付状态以 [当前实现与持久化边界](HydroAgent-当前实现与持久化边界.md) 为准。
> 当前版本：`0.2.44`。Skill M2、MCP M3 基础版、M4 内置 Web Access/Web Research 基础闭环、UI 统一基线和自动升级第一阶段均已完成；官方 Tavily MCP 可作为 Web Research 的独立备用通道。M5a 已提供 `industry-intelligence` 内置 Agent（AGENT.md 目录式、`builtin` 来源）、AgentSettings、直接运行、委派多选和 delegate 模式中的显式 `@agent` 指定；macOS 同时发布 dmg 手动安装包与 updater `.app.tar.gz`，且发行物已完成 Apple Developer ID 签名与 notarization，首次启动不再需要手动放行。跨 Provider Research 编排不是当前产品能力；MCP OAuth、可回放深度审计、版本化 Skill 运行时和 M5b 自定义 Tool 仍属后续项。

## 1. 先建立一个正确的心智模型

```text
Project = 一个已显式打开的本地工作目录，以及它在 HydroAgent 中的稳定身份
Conversation = Project 下的一条独立聊天历史
Run = 用户发送一条消息后触发的一次完整 Agent 执行
thread_id = 该 Conversation 在 LangGraph 中恢复 checkpoint 的键
backend = Agent 文件与命令工具实际使用的执行环境
```

```mermaid
flowchart LR
    P["Project<br/>canonical_path"] --> C1["Conversation A<br/>project_id"]
    P --> C2["Conversation B<br/>project_id"]
    C1 --> B1["RuntimeBinding<br/>thread_id A"]
    C2 --> B2["RuntimeBinding<br/>thread_id B"]
    P --> M["Project Memory<br/>planned shared knowledge"]
    B1 --> G["LangGraph checkpoint"]
    B2 --> G
```

`Project` 是工作上下文的所有者；`Conversation` 是用户看到的聊天单元；`thread_id` 只服务于单条会话的恢复。三者不能混为一谈。

## 2. Project 与 Conversation 如何关联？

### 当前实现

1. 用户选择目录时，Runtime 规范化为绝对路径，按 `canonical_path` 查找或创建 `Project`。
2. 新建聊天时，创建 `Conversation(project_id=...)`。
3. 同时为该 Conversation 创建一条 `RuntimeBinding`，其中保存唯一的 `thread_id`。
4. 该 Project 下的会话列表只查询相同的 `project_id`。

因此，一个目录可以有多个会话；同一个会话不能同时属于两个 Project。重新打开相同的规范化路径，会找回相同的 Project 与其会话列表。

相关实现：`backend/app/store.py` 中的 `open_project()`、`create_conversation()` 与 `conversations()`。

## 3. Agent 如何自动知道当前工程目录？

它不是让模型猜目录，也不是从 `thread_id` 推导目录。每次 Run 都由 HydroAgent 显式传入：

```text
conversation_id
  -> conversation.project_id
  -> Project.canonical_path
  -> RunRequest.project_path
  -> BaseChat StateBackend（当前不加载工作区工具）
```

伪代码如下：

```python
conversation = store.conversation_summary(run.conversation_id)
project = store.project(conversation.project_id)
binding = store.binding(conversation.id)

request = RunRequest(
    thread_id=binding["thread_id"],
    project_path=Path(project.canonical_path),
    prompt=content,
)
```

当前 BaseChat Runtime 再建立：

```python
backend = StateBackend()
agent = create_deep_agent(backend=backend, checkpointer=checkpointer, middleware=[no_tools_policy])
```

所以，同一 Project 下的新会话保留相同的项目绑定；不同 Project 的 Run 保留不同的项目路径。当前模型只知道这是 BaseChat，不能读取、执行或改动该目录；真正的目录工具上下文留待后续能力启用。

相关实现：`backend/app/service.py` 的 `_execute()` 与 `backend/app/runtime.py` 的 `DeepAgentsAdapter.start()`。

## 4. `thread_id` 是什么？它知道目录吗？

不知道。

`thread_id` 是 LangGraph checkpoint 的键，用于让同一 Conversation 在下一次 Run 恢复自己的 Agent 状态和历史。它不包含目录路径，也不能反查 Project；这种关联由 HydroAgent 的 SQLite 数据模型保存：

```text
Conversation.id -> Conversation.project_id -> Project.canonical_path
Conversation.id -> RuntimeBinding.thread_id
```

这也是为什么新会话必须创建新的 `thread_id`，而不是复用旧会话的状态。

## 5. `backend=` 参数是什么意思？

这里的 `backend` 不是 FastAPI 服务端，而是 Deep Agents 的“工具执行环境”对象。后续启用工具时，它会决定：

- 文件读写、目录列举和搜索面向哪个文件系统；
- Shell 命令以哪个目录作为工作目录；
- 路径如何映射，是否使用虚拟根；
- 未来是否改为 Docker、远程沙箱或内存文件系统。

Deep Agents 的 `create_deep_agent()` 原生接收 `backend=`；当前 BaseChat 使用 `StateBackend` 并在模型调用前移除工具 schema。`project_path` 已被保存到 RunRequest，供后续受控工作区能力使用，而不是当前 BaseChat 的工具根目录。

```python
backend = StateBackend()
agent = create_deep_agent(model=model, backend=backend, middleware=[no_tools_policy])
```

未来若引入 `LocalShellBackend(root_dir=project_path, virtual_mode=True)`，它也不等于操作系统级 Shell 沙箱；危险命令拦截、用户审批和容器隔离仍属于 HydroAgent 的责任。

## 6. Conversation、Run 与模型调用是一回事吗？

不是。

| 名称 | 含义 |
| --- | --- |
| Conversation | 用户可打开、命名、归档的一条聊天历史 |
| Run | 一条用户消息触发的一次 Agent 工作过程 |
| 模型调用 | Run 内部的一次或多次 LLM 请求 |
| `thread_id` | Conversation 的 checkpoint 恢复键 |

一次 Run 可能调用模型多次，也可能调用文件、Shell、Skill 或 MCP 工具；因此不能将 Run 等同于一次模型请求。

## 7. 新会话会自动继承旧会话的内容吗？

### 当前实现：不会自动继承聊天语义

同一 Project 的多个 Conversation 共享真实工程目录，因此都能看到同一份文件、Git 状态和后续 Artifact；但它们拥有不同的 `thread_id`，不会把旧会话完整聊天记录自动塞进新会话。

这是有意设计：避免一个旧任务的长上下文、错误假设或敏感内容污染新任务。

### 后续设计：Project 级记忆

跨会话共享应由独立的 `ProjectMemory` 层完成，而不是共享或合并 `thread_id`。建议它保存经过筛选的项目事实、决策、约定、已知风险和任务摘要，并保留来源：

```text
ProjectMemory
  project_id
  kind: fact | decision | convention | task_summary | risk
  content
  source_conversation_id / source_run_id / artifact_id
  status: candidate | approved | obsolete
  related_paths / revision
```

新会话发起 Run 时，由 SDK 按 Project、当前任务和相关文件检索少量记忆，生成一个简短的项目上下文包后再交给 Agent。不要将整个项目全部聊天记录注入模型。

## 8. 应把哪些东西当作“记忆”？

| 类型 | 所属范围 | 是否应跨会话共享 |
| --- | --- | --- |
| 聊天原文、Agent checkpoint | Conversation | 否，默认隔离 |
| 项目技术决策、编码约定、风险、待办摘要 | ProjectMemory | 是，按检索注入 |
| 文件内容、Git 状态、当前 Diff | 用户真实工程目录 | 是，但每次以实时读取为准 |
| API key、Token | 本地 Secret Store | 否，绝不作为模型记忆 |

项目记忆不能替代真实文件状态。例如“接口在 `src/api.ts`”这类记忆必须带路径与版本/时间信息；实际 Run 仍应读取当前文件再作判断。

## 9. Deep Agents、LangGraph 与 HydroAgent 分别负责什么？

| 层 | 责任 |
| --- | --- |
| Deep Agents | Agent harness、文件/命令工具接入、子 Agent、上下文压缩等原语 |
| LangGraph | 执行状态、stream、checkpoint、interrupt 恢复 |
| HydroAgent SDK/Runtime | Project、Conversation、Run、审批、Artifact、模型配置、持久化、工作目录与安全策略 |
| HydroAgent App | 文件树、会话列表、聊天界面、配置界面与用户审批体验 |

因此 Deep Agents 不是完整的 Codex 式产品 SDK；HydroAgent 的产品数据模型和工作区治理仍由我们定义。

## 10. 当前已实现与待建设项

| 能力 | 状态 |
| --- | --- |
| Project 路径持久化、Project 下创建会话 | 已实现 |
| Conversation 到独立 `thread_id` 的绑定 | 已实现 |
| 每次 Run 注入 `project_path` | 已实现（当前 BaseChat 模式不加载工具 backend） |
| 消息、Run、事件、审批、Artifact 的 SQLite 持久化 | 已实现 |
| 同一 Conversation 重启后用相同 `thread_id` 继续 | 已实现 |
| 多模型配置（OpenAI 兼容 API）含 transport_mode / request_protocol / 手动模型 ID 增删 | 已实现 |
| 会话归档 / 恢复 / 永久删除（含 LangGraph checkpoint 清理） | 已实现 |
| Run 取消（含取消过渡态） | 已实现 |
| 右侧预览区图片浏览（缩放/拖拽平移/fit 模式/缩放徽章固定可见区）| 已实现 |
| 前端组件拆分（Settings / ConversationRow / DeleteDialog / TreeNode / MessageView） | 已实现 |
| useReducer 集中状态管理 | 已实现 |
| 后端结构化日志（logging） | 已实现 |
| 后端测试覆盖（models / env_store / store / runtime / conversation / cancellation） | 已实现 |
| 前端测试框架（vitest + happy-dom + testing-library） | 已就位 |
| BaseChat 模式（无文件/shell/MCP/subagent 工具） | 已实现 |
| BaseChat 工具标记防护（tool-trained 模型误输出 `&lt;DSML&gt;` 等） | 已实现 |
| 离线 Demo 模式（无需 API key 即可演示生命周期） | 已实现 |
| 工具权限管理与原生工具挂载 | 已实现 |
| Approval 审批链路（原生 interrupt → ApprovalCard → resume） | 已实现 |
| Project 级共享语义记忆、自动提炼与检索注入 | 待建设 |
| Skill M2 目录发现、安装管理与按需加载 | 已实现 |
| 通用 Capability Registry / 版本化 Skill 懒装配 | 待建设 |
| MCP Server 管理与按需连接 | 已完成 M3 基础版；已完成真实 stdio 用户手测及 stdio / Streamable HTTP 自动化验证 |
| 统一 UI 与本地化 | 已完成（`1ba6c0db`）；字号、控件、圆角、开关、表单宽度和交互反馈已收敛到共享基线，工作区 Local 文案已 i18n 化 |
| OS 级命令沙箱 | 待建设 |
| 自动升级第一阶段 | 已完成：支持 Tauri updater 签名的 manifest、更新检查、后台下载、进度恢复、持久化待安装状态、版本匹配校验、重启安装和退出自动安装 |

## 11. 自动升级下载包与安装器命名是否必须一致？

不必须一致。下载页面中的 Windows `-setup.exe` 是面向用户的公开发行安装包；Tauri updater 下载后调用安装流程时，可能在本地生成或使用临时的 `-install` 可执行文件。两者属于不同路径，文件名不同不表示更新源或版本 manifest 错误。

## 12. 相关文档

- [最小核心模型与首个 App Demo 设计](HydroAgent-最小核心模型与首个App-Demo设计.md)
- [Deep Agents 技术与能力图](DeepAgents-技术与能力图.md)
- [HydroAgent Foundation 与 HyperDesktop 协同设计](HydroAgent-Foundation与HyperDesktop协同设计.md)

## 13. 维护约定

新的疑问优先以“问题 + 简短结论 + 当前实现/未来设计标识”的方式追加到本文；若结论改变，应更新本文并链接到对应设计稿、代码或测试，而不是保留相互矛盾的旧答案。
