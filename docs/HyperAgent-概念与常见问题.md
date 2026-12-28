# HyperAgent 概念与常见问题

> 状态：持续维护的知识文档。
> 用途：记录设计与实现过程中的常见疑问；本文优先解释边界和机制，不替代代码、测试或正式设计稿。
> 当前系统的存储、合同与交付状态以 [当前实现与持久化边界](HydroAgent-当前实现与持久化边界.md) 为准。
> 下文说明当前仓库中的功能，平台发布情况见[版本规则与发布记录](VERSIONING.md)。

## 1. 先建立一个正确的心智模型

```text
Project = 一个已显式打开的本地工作目录，以及它在 HyperAgent 中的稳定身份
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
    P --> M["Root AGENTS.md<br/>auto-loaded project context"]
    B1 --> G["LangGraph checkpoint"]
    B2 --> G
    C1 -. "explicit history read" .-> H["list_conversations / read_conversation"]
    H --> D["Foundation message store"]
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

## 3. Run 如何获得项目上下文与文件能力？

它不是让模型猜目录，也不是从 `thread_id` 推导目录。每次 Run 都由 HyperAgent 从 Conversation 关联的 Project 解析项目路径，并将项目根目录的 `AGENTS.md` 作为项目上下文读取：

```text
conversation_id
  -> conversation.project_id
  -> Project.canonical_path
  -> RunRequest.project_path
  -> 根目录 AGENTS.md（存在且读取策略未禁止时加载）
  -> 按当前 Run 的权限和能力配置装配工具
```

伪代码如下：

```python
conversation = store.conversation_summary(run.conversation_id)
project = store.project(conversation.project_id)
binding = store.binding(conversation.id)

request = RunRequest(
    thread_id=binding["thread_id"],
    project_path=Path(project.canonical_path),
    project_instructions=project_memory_instructions(...),
    prompt=content,
)
```

因此，同一 Project 下的新会话自动获得同一份项目规则和记忆上下文。`AGENTS.md` 不存在时不会自动创建。读取项目文件的工具仍按当前 Run 的权限独立控制，`AGENTS.md` 的自动加载不提供通用文件读写能力。

相关实现：`backend/app/project_memory.py`、`backend/app/service.py` 的 `_execute_inner()` 与 `backend/app/runtime.py` 的 `DeepAgentsAdapter.start()`。

## 4. `thread_id` 是什么？它知道目录吗？

不知道。

`thread_id` 是 LangGraph checkpoint 的键，用于让同一 Conversation 在下一次 Run 恢复自己的 Agent 状态和历史。它不包含目录路径，也不能反查 Project；这种关联由 HyperAgent 的 SQLite 数据模型保存：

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

Deep Agents 的 `create_deep_agent()` 原生接收 `backend=`。BaseChat 使用 `StateBackend`，项目工作区 Run 根据权限选择对应的文件或 Shell backend。原生工具、内置工具、MCP 工具和子 Agent 工具按本次 Run 的有效配置装配。

```python
backend = StateBackend()
agent = create_deep_agent(model=model, backend=backend, middleware=[no_tools_policy])
```

桌面项目使用的 `LocalShellBackend` 以项目目录为文件工具的虚拟根。Shell 命令以当前系统账号运行，可能访问项目目录外的资源。Web 项目禁用原生 `execute`。

### 能否直接覆盖已有文件？

可以。在开放写入工具的项目中，`write_file` 创建文件或用传入的完整内容替换原文件。要保留其余内容、只改一段文字，请使用 `edit_file`。受控访问会在写入前请求批准，完全访问下已获授权的写入直接执行。直接运行和委派都受项目策略及 Agent 的工具声明约束。

上传文件、粘贴文件和将附件保存到工作区遇到重名时会保留原文件。可以先改名或选择其他目录。

## 6. Conversation、Run 与模型调用是一回事吗？

不是。

| 名称 | 含义 |
| --- | --- |
| Conversation | 用户可打开、命名、归档的一条聊天历史 |
| Run | 一条用户消息触发的一次 Agent 工作过程 |
| 模型调用 | Run 内部的一次或多次 LLM 请求 |
| `thread_id` | Conversation 的 checkpoint 恢复键 |

一次 Run 可能调用模型多次，也可能调用文件、Shell、Skill 或 MCP 工具；因此不能将 Run 等同于一次模型请求。

### 如何设置模型输出量？

桌面用户和 Web 管理员打开 **编辑连接 → 模型能力**，选中模型后点击 **自动获取模型能力**。

| 设置 | 填写方法 |
| --- | --- |
| 模型输出上限（token） | 端点公布的上限只读。未公布时可按模型说明手填，未知就留空，不能填 `0`。 |
| 单次最大输出（token） | 可选 `4096`、`8192`、`16384`、`32768`、`65536`、`131072`，也可手填正整数。留空使用默认值。 |

例如，模型上限为 `65536`，单次设为 `32768`，普通聊天每次最多请求 `32768` 个输出 token。已知上限时无法保存超限值。上限未知时，端点仍可能拒绝过大的请求。设置更大的输出值不会增加 Agent 轮次上限，也不保证一次完成任务。

## 7. 新会话能否按需读取其他会话？

Conversation 仍使用各自独立的 `thread_id` 和 checkpoint，不会自动合并或继承其他会话的完整聊天上下文。需要复用过去的讨论时，Run 可使用只读工具显式查询：

- `list_conversations` 按项目列出会话 ID 和标题，不返回消息内容，支持游标分页并包含归档会话。
- `read_conversation` 必须同时提供来源项目和会话 ID。`overview` 读取概览，`recent` 按指定消息数读取近期内容，`search` 按关键词或时间范围查询，`full_summary` 对来源会话原始消息分批总结并返回覆盖范围。
- 全量总结受每轮批次数、字符数和共享 Run 输出预算限制。中断或预算不足时可用 `resume_summary` 继续，必须依据 `coverage.complete` 判断是否已覆盖全部消息。
- 普通读取使用游标和片段偏移处理分页及超长消息。工具不会把完整历史自动注入当前上下文，也不会直接读取其他 checkpoint。

桌面人工会话可以访问本机项目中的会话。Web 会话按当前账号拥有的项目和服务访问 Key 的项目范围授权，并在读取时再次校验。IM、定时任务和嵌入式 Agent 会话不自动获得跨会话读取工具。

## 8. 应把哪些东西当作“记忆”？

| 类型 | 所属范围 | 是否应跨会话共享 |
| --- | --- | --- |
| 聊天原文、Agent checkpoint | Conversation | 默认隔离，需要时通过只读历史工具按需读取 |
| 项目规则与用户明确记录的项目记忆 | Project 根目录 `AGENTS.md` | 每次 Run 自动加载；`## 项目记忆` 内容作为参考背景 |
| 文件内容、Git 状态、当前 Diff | 用户真实工程目录 | 是，但每次以实时读取为准 |
| API key、Token | 本地 Secret Store | 否，绝不作为模型记忆 |

项目记忆不能替代真实文件状态。例如“接口在 `src/api.ts`”这类记忆仍需由 Run 检查当前文件再作判断。`AGENTS.md` 由用户明确指示模型写入或使用通用文件工具修改，不存在单独的项目记忆写入工具。

## 9. Deep Agents、LangGraph 与 HyperAgent 分别负责什么？

| 层 | 责任 |
| --- | --- |
| Deep Agents | Agent harness、文件/命令工具接入、子 Agent、上下文压缩等原语 |
| LangGraph | 执行状态、stream、checkpoint、interrupt 恢复 |
| HyperAgent SDK/Runtime | Project、Conversation、Run、审批、Artifact、模型配置、持久化、工作目录与安全策略 |
| HyperAgent App | 文件树、会话列表、聊天界面、配置界面与用户审批体验 |

因此 Deep Agents 不是完整的 Codex 式产品 SDK；HyperAgent 的产品数据模型和工作区治理仍由我们定义。

## 10. 当前已实现与待建设项

| 能力 | 状态 |
| --- | --- |
| Project 路径持久化、Project 下创建会话 | 已实现 |
| Conversation 到独立 `thread_id` 的绑定 | 已实现 |
| 项目工作目录 | 从会话关联的项目解析。BaseChat 使用 `StateBackend`，不自动挂载项目原生文件工具。 |
| 消息、Run、事件、审批、Artifact 的 SQLite 持久化 | 已实现 |
| 同一 Conversation 重启后用相同 `thread_id` 继续 | 已实现 |
| 多模型配置 | 已支持 OpenAI 兼容协议、Anthropic 和 Gemini。每个连接下的模型可单独设置上下文窗口、视觉能力和单次最大输出。 |
| 会话归档 / 恢复 / 永久删除（含 LangGraph checkpoint 清理） | 已实现 |
| Run 取消（含取消过渡态） | 已实现 |
| 右侧预览区图片浏览（缩放/拖拽平移/fit 模式/缩放徽章固定可见区）| 已实现 |
| 前端组件拆分（Settings / ConversationRow / DeleteDialog / TreeNode / MessageView） | 已实现 |
| useReducer 集中状态管理 | 已实现 |
| 后端结构化日志（logging） | 已实现 |
| 后端测试覆盖（models / env_store / store / runtime / conversation / cancellation） | 已实现 |
| 前端测试框架（vitest + happy-dom + testing-library） | 已就位 |
| BaseChat 模式 | 只装配当前运行允许的基础工具，不自动开放项目文件和宿主 Shell 工具。 |
| BaseChat 工具标记防护（tool-trained 模型误输出 `&lt;DSML&gt;` 等） | 已实现 |
| 离线 Demo 模式（无需 API key 即可演示生命周期） | 已实现 |
| 工具权限管理与原生工具挂载 | 已实现 |
| Approval 审批链路（原生 interrupt → ApprovalCard → resume） | 已实现 |
| 根目录 `AGENTS.md` 自动加载，区分项目规则与 `## 项目记忆` | 已实现 |
| 基于用户指令写入项目记忆 | 已实现，可通过通用文件工具编辑 `AGENTS.md` |
| 同一项目及授权项目间按需列出/读取会话 | 已实现，只读工具和有界分批总结 |
| 自动从对话提炼记忆、向量检索与用户级长期记忆 | 待建设 |
| `list_available_tools` 当前 Run 工具清单 | 已实现，返回当前实际装配工具及有效审批状态 |
| Skill M2 目录发现、安装管理与按需加载 | 已实现 |
| 通用 Capability Registry / 版本化 Skill 懒装配 | 待建设 |
| MCP Server 管理与按需连接 | 已完成 M3 基础版；已完成真实 stdio 用户手测及 stdio / Streamable HTTP 自动化验证 |
| 统一 UI 与本地化 | 已完成（`1ba6c0db`）；字号、控件、圆角、开关、表单宽度和交互反馈已收敛到共享基线，工作区 Local 文案已 i18n 化 |
| OS 级命令沙箱 | 待建设 |
| 自动升级第一阶段 | 已完成：支持 Tauri updater 签名的 manifest、更新检查、后台下载、进度恢复、持久化待安装状态、版本匹配校验、重启安装和退出自动安装 |
| 桌面系统托盘与关闭行为 | 已实现：可询问、最小化到托盘或退出；可从设置或托盘菜单调整 |
| 桌面单实例 | 已实现：每个桌面发布通道单实例运行，重复启动聚焦已有窗口；开发和安装通道相互隔离 |
| Run 完成语音提醒 | 已实现：桌面后台任务完成时可播报结果，可在设置中关闭并编辑中英文提醒文本 |
| 图片预览方式 | 已实现：可在弹窗和右侧预览栏之间选择，复用图片缩放与拖拽查看能力 |
| 结构化本地 Tool 包与 CLI 注册 | 已实现于桌面 Runtime：支持全局和项目作用域、目录/ZIP/Git 工具包安装及普通 CLI 注册；Web Runtime 不执行本机 CLI |
| Agent 自带 Tool 与任务清单 | 已实现：Agent 可随包携带 Tool，并可使用 `write_todos` 维护当前 Run 的任务清单 |
| 桌面预览终端 | 已实现：桌面 PTY 支持交互操作，Agent 可管理终端并执行命令；完成后回传捕获输出及退出码。详见[终端设计与使用](HyperAgent-桌面预览终端设计与使用.md) |

## 11. 自动升级下载包与安装器命名是否必须一致？

不必须一致。下载页面中的 Windows `-setup.exe` 是面向用户的公开发行安装包；Tauri updater 下载后调用安装流程时，可能在本地生成或使用临时的 `-install` 可执行文件。两者属于不同路径，文件名不同不表示更新源或版本 manifest 错误。

## 12. 相关文档

- [桌面增强功能设计与使用](HyperAgent-桌面端增强功能设计与使用.md)
- [本地工具包使用指南](HyperAgent-本地工具包使用指南.md)
- [CLI Tool 包设计](HydroAgent-结构化本地工具设计.md)
- [桌面预览终端设计与使用](HyperAgent-桌面预览终端设计与使用.md)
- [最小核心模型与首个 App Demo 设计](HydroAgent-最小核心模型与首个App-Demo设计.md)
- [Deep Agents 技术与能力图](DeepAgents-技术与能力图.md)
- [HyperAgent Foundation 与 HyperDesktop 协同设计](HydroAgent-Foundation与HyperDesktop协同设计.md)

## 13. 维护约定

新的疑问优先以“问题 + 简短结论 + 当前实现/未来设计标识”的方式追加到本文；若结论改变，应更新本文并链接到对应设计稿、代码或测试，而不是保留相互矛盾的旧答案。
