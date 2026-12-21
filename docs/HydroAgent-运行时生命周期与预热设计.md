# HydroAgent 运行时生命周期、预热与复用设计

> 状态：2026-12-06 已完成 Windows 桌面首个模型请求的本地启动优化，见第 2.1 节。Runtime Registry、Agent 池化和异步模型执行保持提案状态。原设计基线为 `a1d8f7829746b5c98979d1e8d2c067d17f385acb`。
> 范围：DeepAgents/LangGraph 运行时的冷启动、资源复用、取消、并发隔离与观测。
> 非范围：不改变 Project / Conversation / Message / Run 的持久化模型；不迁移 `canonical_path`；不新增 Foundation 数据表；不自动发起模型请求进行预热。

## 1. 结论

应该先完成运行时生命周期治理和测量，再决定是否启用 Agent/Lane 复用；无论是否启用，均不应该做“一个全局 Agent 对象供所有会话并发使用”的简单池化。

若 R0 的计时结果确认 graph 建立或本地建连仍是主要耗时，建议引入一个**进程内、非持久化的 Runtime Registry**。它按不可变运行配置缓存数量受限的 **Runtime Lane**：每条 Lane 独占一个已编译的 Agent 图、模型实例、HTTP 连接池和 checkpoint saver；每个 Run 只租用一条 Lane，结束后归还。取消会污染并淘汰当前 Lane，而不会关闭其他 Run 的连接。

这解决了两类不同的问题：

1. 首次运行的 Python 依赖加载、Agent 图装配、SQLite saver 初始化和 TCP/TLS 建连可以预热或复用。
2. 运行期取消、同一会话串行、不同会话并发和资源释放有明确所有权，不再依赖“关闭一个共享 client”这种会误伤并发请求的方式。

它和持久化**有关联但不耦合**：Conversation 到 LangGraph `thread_id` 的绑定、Foundation SQLite 的 Message/Run/Event、以及 checkpoint SQLite 继续维持现有职责；Registry 只活在后端进程内，重启后丢失缓存但不会丢失会话或 checkpoint。

## 2. 现状与问题定位

当前 `DeepAgentsAdapter.start()` 对每个 Run 都执行以下工作：

```text
Run
  -> worker thread
  -> optional dependency import
  -> StateBackend()
  -> httpx.Client()
  -> ChatOpenAI(...)
  -> SqliteSaver.from_conn_string(...)
  -> create_deep_agent(...)
  -> agent.stream(thread_id=...)
```

已提交的基线将首次依赖导入移入 worker，并在其之前发出 `runtime/building` 事件。因此 UI 不必等待 import 才能显示 Run 正在启动，但模型首个 token 的实际耗时仍可能包含后续所有初始化步骤。

第二轮通常更快，Python 模块和证书上下文已经驻留在进程中。进一步复用需要考虑三个边界。

1. 每轮关闭 `httpx.Client`。直连和显式代理共享预加载的 CA 证书上下文，HTTP keep-alive 和连接池仍由每个客户端独立持有。
2. 每轮新建 `SqliteSaver`，会重复打开 SQLite 连接与 saver setup。
3. `asyncio.Task.cancel()` 不能强杀 `asyncio.to_thread()` 内的同步 `agent.stream()`。当前只能额外关闭该 Run 的 HTTP client 以尽力中断；旧 worker 在实际退出前仍可能持有同一 `thread_id` 的锁。

第三点比性能更重要。任何资源池都不能在外层 asyncio task 被取消时立刻把它持有的 Agent/HTTP/checkpointer 放回空闲池。

### 2.1 Windows 桌面首个模型请求优化记录（2026-12-06）

优化目标是缩短本地从接受消息到发出首个模型请求的时间。日志用同一个 `run_id` 关联请求准备、模型传输、模型与 Agent 构造以及首个请求。`model_http_request_started` 在 HTTPX 请求钩子处记录，后续网络等待和模型服务时间另行计算。

| 已落实 | 实现与边界 |
| --- | --- |
| Web Access 按需创建客户端 | Composer 的联网选择和工具注入按原配置执行。工具包只构造工具定义，首次执行需要 HTTP 的 `web_search` 或 `web_open` 时才创建客户端。同一工具包复用该客户端，并发首次调用由锁协调。关闭未使用的工具包时只标记关闭，迟到的调用无法再建客户端。 |
| 模型传输复用证书上下文 | 直连和显式代理使用进程内共享的 HTTPX 默认证书上下文，由启动任务提前加载。每次操作独立创建和关闭 HTTP 客户端，保留模型代理、证书及主机名校验和 Run 的取消隔离。系统代理模式继续由 HTTPX 读取代理与证书环境配置。 |
| 后端启动时预加载 SDK 模块 | 后台任务预加载 `httpcore`。默认模型为 OpenAI 兼容时，加载 LangChain OpenAI 适配器和 OpenAI Chat 模块。默认配置使用 Responses 时一并加载 Responses 模块。该预热只执行本地导入，模型对象和 Agent 图仍在 Run 内各自创建。 |

相关实现见 [Web Access 工具](../backend/app/web_access.py)、[模型 HTTP 工厂](../backend/app/model_catalog.py)、[启动预热](../backend/app/main.py) 和 [Runtime](../backend/app/runtime.py)。

**桌面实测。** 开发环境使用 DeepSeek Flash、直连、Responses。对照提示词为「请只回复『收到』，不要调用任何工具。」热重载完成后，在同一会话发两次，等首条结束后再发第二条。基线和优化后的采样来自不同进程，部分样本来自不同会话，数值代表实测样本。

| 观测点 | 改动前样本 | 改动后冷态 / 同进程热态 |
| --- | ---: | ---: |
| 已启用联网且未调用工具时，内置工具包构造 | 1,773.8 ms（`fdda0b83`） | 0.2 ms（`cdaa5b82`，仅应用 Web 客户端延迟初始化后） |
| 工具后端就绪到模型 HTTP 传输就绪 | 588.2 ms（`1a00bbc4`） | 0.6 / 0.4 ms（`93dd8fc1` / `f3354498`） |
| 后端开始执行到首个模型请求发出 | 约 2.97 s（`fdda0b83`） | 约 415 / 150 ms（`93dd8fc1` / `f3354498`） |
| Runtime 开始到首个模型请求发出 | 1,167.1 ms（`fdda0b83`） | 394.0 / 126.7 ms（`93dd8fc1` / `f3354498`） |
| 模型对象构造 | 先前接近 298 ms 的桌面样本（`5e97c80f`）只有总耗时 | 95.8 / 1.6 ms（`93dd8fc1` / `f3354498`） |
| SDK 内部异步客户端初始化 | 旧样本无分项 | 91.2 / 0.1 ms，首次 90.9 ms 为 SDK 加载 TLS 证书，第二次命中缓存 |

**技术决策。** LangChain 的 `ChatOpenAI` 在构造时同时支持同步和异步调用。HyperAgent 的模型请求使用同步 `agent.stream()`，由 worker 运行，FastAPI 继续异步处理接口和 SSE。保留 SDK 默认构造以兼容不同模型与协议，Agent 和 HTTP 客户端继续按 Run 管理。首次 SDK 加载证书仍是可测的冷态成本。真实桌面旧样本的 298 ms 没有分项，无法回填异步客户端的占比。现阶段先结束本地首请求优化，模型对象缓存、私有 SDK 接口预热和异步执行迁移留待后续的并发或延迟数据支持。

**观测口径。** 用 `HYPERAGENT_TIMING_LOGS=1` 在进程启动时启用诊断。`model_transport_ready - tool_backend_ready` 是传输准备区间，`chat_model_build_ready - chat_model_build_start` 是模型对象构造时长。桌面 OpenAI 兼容模型的 `model_build_profile` 记录 SDK 构造、异步客户端和 TLS 加载。三项是嵌套调用耗时，不能相加。采样只在诊断模式启用，日志不记录凭证与对话内容。模型响应、Web 工具执行和 SSE 事件传递各有独立的计时边界。

### 2.2 Run 生命周期全链路审查与拓扑梳理（待启动）

先记录此项工作，待明确启动后开展。审查以届时的 HyperAgent 源码、测试和运行日志为依据，先还原实际运行拓扑，再评估行为是否正确、衔接是否一致、性能是否满足使用场景。异步执行、Agent 复用等方案在证据齐备后评估。

| 审查范围 | 需要核对的拓扑和行为 |
| --- | --- |
| 消息入口与调度 | 从发送、接收、排队、Run 创建到执行和终态，标明各层责任、同会话执行顺序以及跨会话并发边界。 |
| 上下文注入与 checkpoint | 追踪用户输入、历史、项目指令、附件和 Skills 的来源、注入时机与顺序，核对排队、压缩、恢复前后模型实际收到的上下文。 |
| Agent、工具与权限 | 追踪主 Agent、子 Agent、内置工具及 MCP 的装配和调用，核对上下文与权限的继承、快照、运行时校验，以及审批前后的权限与状态。 |
| 模型流、事件与持久化 | 对齐模型请求、推理与正文增量、checkpoint、工具事件和最终消息的顺序，核对恢复、重连和界面呈现是否一致。 |
| 失败、取消与清理 | 追踪模型客户端、工具、worker 和 checkpoint 的所有权，核对取消何时生效、何时释放资源，以及何时允许下一条 Run 执行。 |
| 性能 | 用同一 Run 的计时拆分排队、本地准备、模型、工具和事件传递，覆盖冷态、热态、审批恢复、取消及多会话并发。 |

审查交付实际调用与数据流拓扑图、Run 状态和资源所有权对照、带源码或测试依据的问题清单，以及可复测的性能基线。用正常完成、失败、取消、审批恢复和并发等路径交叉验证，再给出保留现状或分阶段改造的判断。

#### 审查问题优先级与推进顺序

按用户可见正确性、资源安全和持续运行成本排序。每项先补足可复现证据和回归测试，再做最小改动；不得改变既有功能语义。若检查发现比下列事项更高影响的问题，先记录证据并调整顺序。

| 顺序 | 优先级 | 问题与当前状态 | 处理与验收 |
| --- | --- | --- | --- |
| 1 | P1 产品能力与运行时正确性 | 桌面、Web 与移动端的直接发送会尝试进入当前 Run 的 inbox。模型步骤之间及工具审批等待期间，服务端接收窗口保持开放，消息在审批恢复后的原 Run 模型边界领取；其他窗口关闭、目标 Run 结束或 Web 账号与 Run 计费归属不一致时，沿用普通新 Run 调度和相应配额流程。桌面与 Web 提供按会话持久化的暂存草稿，可逐条编辑、删除或显式发布，队列模式按 Web 账号隔离；移动端不展示暂存管理，发送即尝试插话。 | 回归覆盖直接投递、审批等待期间投递与恢复、附件、账号与计费归属、接收窗口关闭、Run 失败和 Runtime 重启；确认 Web 用户隔离与原配额流程。实现见 `backend/app/service.py`、`backend/app/web_auth.py`、`backend/app/runtime.py` 和 `backend/app/store.py`。 |
| 2 | P1 生命周期前置条件 | 插话复用现有同步 `agent.stream()` worker，不取消当前模型或工具动作。Runtime 在模型边界注入消息，并在 Run 退出时结算未消费项；用户主动取消时清理未领取的直接插话和后续排队消息，运行时重启或异常失败时保留并恢复这些消息；同一 Conversation 的 Run 仍串行执行。 | 保持取消、超时、关闭、审批恢复和同会话后继 Run 的生命周期回归。继续验证 worker、Conversation 锁、`thread_id`、模型传输和 checkpoint 的所有权，避免资源提前释放或并行访问同一 checkpoint。重点检查 `backend/app/service.py`、`backend/app/runtime.py` 和 `backend/app/main.py`。 |
| 3 | P2 正确性边界 | 新队列按独立 Run 的 `sequence` 排序。旧版多消息 Run 仍按 `created_at, id` 读取；历史分页也用该二元组作为稳定游标，因此同一时间戳时由 ID 决定先后。 | 测试按实际稳定排序校验分页连续性，并保留旧版多消息 Run 的兼容覆盖。源码见 `backend/app/store.py` 和 `backend/app/conversation_history.py`。 |
| 4 | P2 持续运行性能 | 每轮可能复制完整 checkpoint 与 writes；当前缺少长会话、多轮和大状态下的恢复耗时、内存与数据库增长基线。 | 先按状态大小和会话轮数测量复制、恢复、持久化成本；验证裁剪或增量方案不丢失恢复语义、工具结果和审批状态，再按证据实施。重点检查 `backend/app/runtime.py`。 |
| 5 | P2 容量与稳定性 | 历史图片可能在后续模型调用中重复读取并 Base64 展开，且缺少 Run 级图片总量/总字节预算证据。长历史下可能放大内存和请求体。 | 覆盖多图、重复引用、超限和图片读取失败；以模型实际可用上下文为准设定聚合预算，保留现有附件权限与错误反馈。重点检查 `backend/app/runtime.py` 和 `backend/app/attachments/vision.py`。 |
| 6 | P2 热路径性能 | Web 账户用量预检可能遍历项目、Run 和完整事件日志。大账户下请求延迟可能随历史增长。 | 用规模化数据测量查询次数、扫描行数和响应延迟；在并发创建 Run、删除/归档及计费边界下验证优化结果与现有额度判断一致。重点检查 `backend/app/web_auth.py`。 |

以上顺序持续用于后续 Run 生命周期审查。安全插话和独立消息队列的实现已完成，核心后端与前端回归通过；生命周期压力场景和后续性能项仍需继续测量与验证。

**事件展示与工具详情。** 单次 Run 中每次模型调用的正文和思考事件以 `model_call_id` 分段，并按事件序列与工具调用、用户插话自然穿插。Run 收起后，已应用插话及其前后正文片段仍按原顺序显示；展开过程时由完整时间线显示这些片段，避免再显示重复的最终助手正文。原始助手 Message 仍保留为历史记录。队列草稿独立持久化，显式发送后从草稿队列移除；发送、编辑或删除请求失败时，客户端重新读取服务端队列状态，以处理服务端已完成操作但响应未到达的情况。用户主动取消 Run 时，未领取的直接插话和后续排队消息会被撤销，暂存草稿保留；运行时重启或异常失败则恢复未消费消息。Shell、搜索和通用工具结果只持久化安全输入摘要、输出行数及可识别的退出码，不保存原始输出预览；文件写入/编辑详情仍展示经脱敏和长度限制的模型输入内容。

**参考实现记录。** DeepSeek Harness 的 AgentLoop 将 `steer` 输入提交到当前会话的 next-step inbox 并唤醒 driver，`followup` 则进入下一轮输入队列，`inject` 只增加上下文而不唤醒运行。它们都遵循当前步骤完成后再在模型步骤边界消费输入的执行方式，不会取消正在运行的模型调用或工具。HyperAgent 借鉴其“当前 Run inbox 与后续 Run 队列分开”的核心边界，以 LangGraph `before_model`、checkpoint 和同步 worker 保持现有执行所有权与竞态保证；外围队列编辑和管理继续使用 HyperAgent 自身机制。

## 3. 正确的状态边界

```mermaid
flowchart TB
    F["Foundation 持久态\nProject / Conversation / Message / Run / Event"]
    C["LangGraph checkpoint SQLite\nthread_id 对应的 graph state"]
    S["RuntimeService\n队列、Run 状态、Conversation 串行"]
    R["Runtime Registry\n进程内 LRU / TTL / 单飞创建"]
    L["Runtime Lane\n已编译 graph + model + HTTP clients + saver"]
    X["Run Lease\nrun_id / cancel token / telemetry / worker completion"]
    P["模型服务"]

    S --> F
    S --> R
    R --> L
    S --> X
    X --> L
    L --> C
    L --> P
```

| 层 | 生命周期 | 负责什么 | 不负责什么 |
| --- | --- | --- | --- |
| Foundation 数据 | 跨进程持久 | 会话、消息、Run、事件、内部 runtime binding | 内存 Agent、连接池、线程 |
| checkpoint 数据 | 跨进程持久 | 同一 `thread_id` 的图状态、interrupt/resume | UI 聊天记录的规范来源 |
| Runtime Registry | 后端进程 | 复用、容量、TTL、淘汰、预热、关闭 | 业务状态与历史 |
| Runtime Lane | 缓存期间 | 一个可独占执行的 runtime 资源束 | 用户可见会话归属 |
| Run Lease | 单次 Run | 取消、事件、观测、worker 真正退出 | 下次会话的长期状态 |

`thread_id` 是调用 graph 时传入的私有配置，不得成为 Agent 缓存键，也不得由 UI 消费。一个 Conversation 的下一轮可以拿到不同的空闲 Lane；只要携带相同 `thread_id`，checkpoint 仍会恢复同一图状态。

## 4. Runtime Key 与缓存边界

只有运行语义完全相同的 Lane 才可复用。建议使用不可变的 `RuntimeKey`：

```text
adapter_kind + adapter_version
runtime_mode
capability / policy fingerprint
provider + base_url + model + request_protocol + temperature
transport_mode + proxy configuration
credential_fingerprint (进程内 HMAC，不保存、不记录、不返回)
```

规则如下：

- 不包含 Conversation、`thread_id`、Message、Run ID 或 UI 状态。
- 当前 BaseChat 不包含 Project 路径。未来带工作区、文件权限或 MCP 的能力，必须将其**实际影响 graph 行为的能力/权限/工作区策略**纳入 key；不能把不安全的 Agent 跨项目复用。
- API key 绝不能出现在 key、日志、事件或 SQLite 中。用进程启动时生成的随机密钥对当前 key 做 HMAC，只用于区分内存对象；进程重启后自然失效。
- Profile 保存、删除、模型切换或凭证变更会让新 Run 得到新 key。旧 Lane 只允许已租用的 Run 完成，空闲后立即退役。
- 所有 cache 以 LRU + 空闲 TTL 限制。例如初始值为全局最多 4 条 Lane、单个 key 最多 2 条、空闲 10 分钟过期；这些是可配置默认值，不是持久化配置承诺。

这不是“按会话常驻 Agent”。会话数增长不应线性增加内存和 TCP 连接；缓存规模只随当前活跃的运行配置有限增长。

## 5. Runtime Lane 的所有权

每一条 Lane 必须独占下列资源：

```text
RuntimeLane
  - compiled Agent graph
  - StateBackend / middleware instances
  - SqliteSaver + its SQLite connection
  - ChatOpenAI + OpenAI sync/async root clients
  - sync httpx.Client and async httpx.AsyncClient
  - lane-local request telemetry hook
  - state: creating | idle | leased | poisoned | retiring | closed
```

选择“每 Lane 一个 saver”而不是所有 Lane 共享一个全局 `SqliteSaver`：上游同步 SQLite saver 明确定位为轻量同步使用，虽然内部有锁和 `check_same_thread=False`，但不适合作为无边界的多线程共享热点。Lane 独占连接可以复用 setup 成本，也把并发边界保持在小而可测的容量内。不同 Lane 访问同一 checkpoint SQLite 时仍受 WAL、现有 Conversation 锁和 SQLite 写入协调保护。

`ChatOpenAI` 构造时会建立同步与异步 OpenAI client；即使当前使用同步 `agent.stream()`，Lane 也必须显式拥有并在关闭时释放两类 client/transport，不能只保存一个同步 `httpx.Client` 而让隐式异步 client 无人管理。

## 6. 租用、执行与取消协议

```mermaid
sequenceDiagram
    participant RS as RuntimeService
    participant RR as RuntimeRegistry
    participant RL as RuntimeLane
    participant W as Worker thread
    participant M as Model API

    RS->>RR: acquire(RuntimeKey, run_id)
    RR->>RL: 独占 lease，或单飞创建
    RS->>W: 以 lease 执行 graph.stream(thread_id)
    W->>M: streaming request
    M-->>W: chunks
    W-->>RS: normalized events
    RS->>RR: release(lease) after worker completion

    Note over RS,RL: Cancel: mark Run cancelled -> signal cancel -> poison current lane
    RS->>RL: close only this lane's transport
    W-->>RS: worker-exited acknowledgement
    RS->>RR: retire poisoned lane; never return it to idle
```

关键不变量：

1. 每个 Lane 同时至多服务一个 Run。不是为了把所有会话串行化，而是为了让 graph、client、saver 和取消的所有权可证明。
2. `RunLease` 直到**同步 worker 的 finally 已执行**才释放。外层 asyncio task 的取消不是 worker 退出信号。
3. 取消时立即持久化用户可见的取消状态和事件；但被取消的 Lane 进入 `poisoned`，关闭其 transport，绝不复用。
4. 同一 Conversation 的下一 Run 必须等待旧 worker 真正释放该 `thread_id` 的执行锁。RuntimeService 不能只看外层 task 是否完成。
5. 不同 Conversation 可租用不同 Lane 并行运行。达到容量上限时，新的 Run 显示明确的 `waiting_for_runtime` 阶段，而不是伪装为已在模型侧运行。
6. 后端关闭时先停止接收新 Run，再等待/取消活跃 lease，最后关闭 idle/retiring Lane。关闭顺序可避免 SQLite 或 HTTP client 在 worker 仍使用时被抢先关闭。

这套协议也意味着 `cancel_run(run_id)` 需要从“找到一个 client 并关闭”演进为“找到 RunLease，发出取消并隔离该 Lane”。这是运行时实现细节，不是 Foundation 持久化合同变化。

## 7. 预热策略

预热的目标是准备本机资源，不是模拟用户请求。

### 后续 Lane 方案的预热候选

1. `RuntimeDependencies`：DeepAgents、LangChain、LangGraph、provider adapter 的一次性 import，采用 worker 内单飞加载。
2. 当前默认或刚保存的可用 Model Profile：创建一条 BaseChat Lane，完成 graph 编译、saver setup 和 HTTP client 构造。

### 不应自动预热

- 不发送“hello”或其他隐藏模型请求。它会产生费用、污染供应商会话/审计，并且不能可靠代表用户实际模型冷启动。
- 不连接未激活的 MCP，不读取完整 Skill，不创建工作区/shell backend。
- 不因打开历史 Conversation 就为每个 `thread_id` 建立一个 Agent。

如果用户需要验证 API URL/密钥，继续使用显式的模型预览或连接测试动作；它和运行时预热是两个不同的产品操作。

## 8. 观测与判定

当前阶段日志由 `HYPERAGENT_TIMING_LOGS=1` 启用，实测口径见第 2.1 节。若继续实现 Lane，计划为观测补充以下阶段信号。

```text
run_accepted
runtime_status_emitted
dependency_ready
lane_acquire_started / lane_cache_hit / lane_created
checkpointer_ready
agent_ready
model_http_request_started
model_http_response_headers
model_first_stream_chunk
worker_exited
lane_released / lane_retired
```

每条记录仅包含 `run_id`、阶段、耗时、cache hit/miss、runtime mode 和非秘密的配置摘要。不得记录 API key、Authorization header、完整 URL query、prompt 或模型输出。

在实现缓存前后，至少比较以下四组数据：

| 场景 | 用来回答的问题 |
| --- | --- |
| 后端重启后的首轮 | Python import / graph 建立 / provider 首次连接占多少 |
| 同 profile 的第二轮 | 本地运行时 warm 后还剩多少 provider 等待 |
| 切换 profile 或模型后的首轮 | RuntimeKey 的隔离是否正确 |
| 取消一个 Run 与另一 Conversation 同时运行 | 取消是否隔离、Lane 是否被错误复用 |

如果 `model_http_request_started -> response_headers` 或 `response_headers -> first_stream_chunk` 仍占主要时间，瓶颈在服务端队列、模型 prefill 或网络，不应把它误归因于 HydroAgent 运行时。反之，如果 `dependency_ready -> agent_ready` 仍高，Lane 复用有明确收益。

## 9. 分阶段实施

### R0：测量与当前基线

- 保留已提交的“先发 runtime 状态、worker 内导入、阶段日志”改动。
- 用真实 Profile 分别测量冷启动和热启动，不先猜测模型服务慢。
- 验收：用户发送后立即看到 Run 状态；日志可区分本地准备、请求发出、收到响应头和首个 chunk。

### R1：依赖宿主与 worker 退出语义

- 引入 `RuntimeDependencies` 单飞加载与显式 prewarm，不发送模型请求。
- 抽出 `RunWorkerHandle`，让同步 worker 的实际退出成为可 await 的生命周期事件。
- 修正取消后同 Conversation 的调度条件：只有 worker 已退出才允许后继 Run 获得执行权。
- 验收：取消后不出现旧 worker 与新 Run 交叉占用同一 `thread_id`；依赖加载不会阻塞 FastAPI 事件循环。

### R2：受测量门控的 BaseChat Runtime Registry

- 只有 R0 证明 `dependency_ready -> agent_ready`、本地建连或 saver setup 在热态仍明显占比，且 R1 的取消/退出测试通过后，才为当前无工具的 BaseChat 建立 Lane cache；暂不让带工作区、MCP、审批的复杂 capability 进入复用范围。
- Lane 一次性构造 graph、model、sync/async transport 和 saver；以 lease 管理独占使用、TTL/LRU 与关闭。
- 取消、异常、client 已关闭、worker 超时都让 Lane 退役而非归还。
- 验收：同配置第二次 Run 命中 Lane；模型/凭证变更不会复用旧 Lane；取消一条 Run 不影响另一条。

### R3：能力化扩展与容量策略

- 只有在并发、取消、工具隔离测试通过后，才为稳定的 `ResolvedCapabilitySet` 定义可复用 RuntimeKey。
- 工作区、权限、Skill/MCP 装配需进 key 或明确按 Run 新建，不允许为了命中 cache 而越过隔离边界。
- 按真实桌面使用量调整全局容量、每 key 容量和 TTL；不做无上限“Agent 池”。

## 10. 不做的方案

| 方案 | 为什么不采用 |
| --- | --- |
| 每个 Conversation 永久常驻一个 Agent | 内存、连接和凭证驻留会随历史会话无界增长；会话状态本应在 checkpoint 中恢复。 |
| 一个全局共享 `httpx.Client` | 当前取消靠关闭 client；共享后会误伤其他并发 Run。 |
| 一个全局共享 Agent，不做独占租用 | 无法证明 middleware、model client、checkpointer 与取消在并发下无共享可变状态。 |
| 将 Agent/Lane 写入 Foundation SQLite | 进程对象不可迁移，且把运行期优化错误地变成产品数据模型。 |
| 自动发模型请求以“热模型” | 有费用和副作用，且不能区分服务端冷启动与本机冷启动。 |
| 现在就把所有 S5 capability 放进缓存 | 工具、workspace、MCP、审批的隔离合同尚未验证，过早复用风险大于收益。 |

## 11. 与 BaseChat 图结构的关系

本设计不强迫立即替换 DeepAgents。当前 BaseChat 继续使用现有 adapter，先解决资源所有权、取消和复用边界。

不过 `create_deep_agent()` 会装配文件系统、子 Agent、摘要等完整 middleware 栈；当前 BaseChat 通过 middleware 在模型调用前清空工具 schema，功能上阻止工具暴露，但图装配仍有成本。是否为 BaseChat 使用一个更轻量的图 factory，是一个**独立的后续决策**：必须先用“无工具 schema、无本机文件/命令能力、checkpoint 可恢复”的回归测试证明等价，不能把它作为掩盖池化/取消问题的捷径。

## 12. 实施前的验收清单

1. 没有新增或修改 Foundation 业务表、公开 API 字段、Conversation/Run 持久化语义。
2. 同一 Conversation 始终至多一个真实同步 worker 占用其 `thread_id`。
3. 一个 Run 的取消只关闭其 Lane，不影响其他 Lane。
4. API key 不会出现在日志、RuntimeKey、事件、错误对象或持久化数据中。
5. Lane 命中前后可从观测数据量化本地收益；不能把 provider 首 token 慢误判为本地问题。
6. 后端重启后缓存可以丢失，但历史会话、Run、Message 与 checkpoint 能正常恢复。
7. 每个 Lane 在淘汰、异常、取消和应用退出时都能关闭 sync/async client 与 SQLite 连接。

## 13. 推荐决策

现在应先实施 R1，并用 R0 数据决定是否进入只覆盖 BaseChat 的 R2。R2 有明确的本机复用价值，但不是在证据不足时必须上的“Agent 池”；它不应提前把工作区、MCP、审批或 `canonical_path` 迁移带入问题域。

## 14. 已落地的 stdio MCP 生命周期修补

本节记录当前实现，优先级高于本文前面的通用提案。stdio MCP 已采用独立于 Agent/Lane 的 session 复用边界：session 持有本地 stdio 子进程和 MCP 工具目录，Run 只持有短期 lease。

| 场景 | 当前行为 |
| --- | --- |
| 同作用域、同 refs、配置未变化 | 多个 Run 复用同一 stdio session |
| 并发调用 | 默认单并发；配置 `maxConcurrency` 后按值限制，多个 server 取最小值 |
| Run 完成或取消 | 取消该 Run 的 pending 调用并释放 lease，不关闭共享 session |
| 配置或 refs 变化 | 旧 session 进入 draining，等待活跃 Run 完成后关闭，下一次 Run 使用新 session |
| session 异常 | 下一次 Run 检测到不健康并重建 |
| 空闲 session | 超过 30 分钟且没有活跃 Run/调用时回收 |
| 应用退出 | 统一关闭缓存的 stdio session |
| HTTP/SSE/Streamable HTTP | 保持每个 Run 新建并释放连接 |

配置更新通常不需要重启软件，直接发起下一次 Run 即可。删除后以不同配置重新添加也会触发替换；删除后用完全相同配置重新添加时，配置指纹无法识别删除动作，需通过 MCP 连接清理或重启应用来强制拉起新进程。

因此答案是：**池化在测量证明本地初始化为主要瓶颈时有意义；正确对象是可回收的 Runtime Lane，而不是会话级 Agent。无论是否启用缓存，R1 的进程内运行时生命周期治理都与持久化模型无关。**
