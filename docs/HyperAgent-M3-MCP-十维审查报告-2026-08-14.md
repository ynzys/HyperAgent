# HyperAgent M3 MCP 十维审查报告

> 日期：2026-08-14
> 审查基线：`bdcaa68 feat: add editable MCP JSON import`
> 范围：MCP 配置、导入、全局/项目作用域、信任、Composer 选择、Run 装配、工具调用、关闭、事件与 Settings。
> 方法：按 `HyperAgent-代码审查维度计划.md` 的十个维度定向检查；不对不在 M3 范围内的 Web Research、OAuth、MCP 市场或 Conversation 级热运行时作审查结论。
> 更新：2026-08-14 已修复 MCP-P1-01；受控或 Project full Run 中的 MCP Tool 现在会进入既有 Approval/resume 链路，Full access 保持直接调用。
> 更新：2026-08-15 已修复 MCP-P1-03；取消 Run 会关闭已登记的 MCP session，取消挂起的 MCP 调用，并释放其 stdio/远程 transport。
> 更新：2026-08-15 已完成 MCP-P2-01；沿用现有 `tool.*` 事件合同补充 MCP 来源标识，并通过 `mcp_loaded` 事件记录实际 Server、工具数量、工具名和 transport。
> 更新：2026-08-15 已完成 MCP-P2-02；发现目录按全局/项目作用域保存到 MCP 同级 `discovery.json`，Refresh 会更新，删除或配置变更会清理旧目录，Settings 可查看 Tools、Prompts、Resources。
> 更新：2026-08-15 已完成 MCP-P2-03；新增真实 stdio 与 Streamable HTTP loopback、阻塞调用取消/子进程退出，以及 MCP Tool 批准/拒绝恢复测试。
> 更新：2026-08-15 已完成 MCP-P2-05；M3 设计和研发指南已按当前动态引用、文件目录、事件合同、真实验证和后续边界对齐。

## 结论

M3 的“配置管理和按需装配”基础已经可用：可管理全局/项目 Server、识别 `stdio`/`sse`/`streamable_http`、导入标准 JSON、区分同名作用域、只在用户本次选择时连接，并在一个正常完成的 Run 中复用同一 MCP session。

MCP-P1-01 与 MCP-P1-03 已闭环，可以作为受权限控制、可取消的通用能力基础。MCP Server 是动态能力引用：排队 Run 在启动时解析最新的受信任配置，现有 `mcp_loaded` Run 事件会保留实际加载的工具名和数量；不承诺旧配置或旧 Server 版本的可重放执行。

M3 基础版的功能、测试和文档已闭环；深度解析审计作为 MCP-P1-02 后续项，不改变当前动态能力引用语义。

## 问题汇总

| ID | 级别 | 结论 | 主要证据 | 建议处理 |
| --- | --- | --- | --- | --- |
| MCP-P1-01 | 已修复 | MCP Tool 已复用既有 Approval/resume；`Controlled` 与 `Project full` 需批准，`Full access` 直接调用 | `backend/app/runtime.py:_mcp_tool_interrupts()`；`backend/tests/test_runtime.py:test_mcp_tools_require_approval_unless_the_run_has_full_access` | 315 项后端测试通过；后续再引入 MCP 操作分类时，可在此安全基准上细化只读自动放行策略。 |
| MCP-P1-02 | P2（延期） | 深度解析事实未持久化；不再作为运行时快照缺陷 | 创建时仅存 refs；运行时 `mcp_loaded` 事件持久化实际加载的 Server、工具名和数量 | 当前动态引用语义下足以运行与定位。未来如需合规级历史审计，再记录脱敏 config fingerprint、transport、Tool/schema hash 和 resolver version；不据此拒绝配置已更新的排队 Run。 |
| MCP-P1-03 | 已修复 | 取消会关闭活跃 MCP session 并取消挂起调用，不再等待 `_submit()` 的 300 秒超时 | `backend/app/runtime.py:cancel_run()` 关闭按 Run 登记的 `McpRunToolSet`；`backend/app/mcp_adapter.py:close()` 取消 pending futures；自然结束路径释放登记 | P2-03 已补真实阻塞 stdio 调用取消、session 关闭和子进程退出测试；完整后端 315 项通过。 |
| MCP-P2-01 | 已修复 | 运行时间线无法识别 MCP Tool 来源，且加载事实缺少 transport | `backend/app/run_event_payloads.py:78` 将限定命名空间识别为 `source=mcp`；`backend/app/runtime.py:_mcp_loaded_runtime_payload()` 记录 Server、工具名/数量和 transport；`frontend/src/RunTimeline.tsx` 展示来源与 transport | 不新增重复的 `mcp.*` 事件；继续沿用现有 `tool.*`、`runtime` 和终态事件合同。若未来需要合规级连接审计，再单独增加连接耗时、配置指纹和 schema hash。 |
| MCP-P2-02 | 已修复 | 刷新/测试发现结果不持久化，Settings 无 Tools/Prompts/Resources 目录视图 | `backend/app/mcp.py:McpManager.discovery/save_discovery/delete_discovery()`；`backend/app/main.py:/mcp/servers/{scope}/{server_id}/discovery` 与 `/refresh`；`frontend/src/McpSettings.tsx` 能读取并展示三类目录 | `discovery.json` 与作用域 MCP 配置同级；Refresh 持久化成功结果，配置变更或删除清理旧记录；Test connection 仍保持临时诊断语义。 |
| MCP-P2-03 | 已修复 | 真实传输、阻塞取消和 MCP Tool Approval 已有回归覆盖 | `backend/tests/test_mcp_integration.py` 启动临时 FastMCP Server，覆盖 stdio、Streamable HTTP、Tool 调用、阻塞取消、stdio 子进程退出，以及批准/拒绝恢复 | 定向 MCP/Runtime 相关测试 106 项、完整后端 315 项通过；测试不依赖外网或用户已安装的 MCP。 |
| MCP-P2-04 | 已修复 | 前端 API 合同测试未同步 | 普通聊天固定发送 `capability_refs: []`；显式选择 MCP 时原样发送 refs；`frontend/src/__tests__/api.test.ts` 覆盖两种请求形状 | 前端全量 `146 passed`、生产构建通过；空数组是稳定的“未选择 MCP”合同，后端据此保持普通聊天路径。 |
| MCP-P2-05 | 已修复 | M3 设计文档与当前实现/验证状态有漂移 | 设计和研发指南已写明文件化 `discovery.json`、动态 refs、`mcp_loaded`/`tool.*` 兼容事件、真实传输自动化和用户手测 | 完整可回放审计快照、Prompt/Resource 执行桥与 MCP 市场/OAuth 等后续项已明确排出 M3 基础版。 |

## 第 1 轮：核心正确性与生命周期

**检查范围**：配置选择到 Run 装配、正常完成关闭、失败路径和普通聊天隔离。

**确认正常项**

- `mcp:global:<id>` 和 `mcp:project:<id>` 保留作用域，工具名也使用 `mcp__<scope>__<server>__<tool>`，同名 Server 不会静默覆盖。
- 没有 `capability_refs` 的普通聊天不会创建 `McpRunToolSet`。
- 一个 Run 内只在 `start()` 时建立 session；后续 Tool 调用复用该 session；自然完成通过 `mcp_run_tools.close()` 关闭。
- `enabled` 或 `trusted` 为 false 时，连接阶段会失败而不是静默扩大工具集合。

**结论**

- MCP-P1-02：Run 入队时只记录 refs，真正的配置读取、信任检查、allow/deny 筛选和 tools/list 都发生在 Run 开始时。这是当前动态能力引用的既定语义；运行时已记录实际加载的工具名和数量。深度审计信息延期到 P2。
- MCP-P1-03：已修复。正常完成和取消现在都会关闭 session；取消还会主动取消正在等待的 MCP future。

## 第 2 轮：安全、权限与信任边界

**检查范围**：配置校验、密钥处理、Server 信任、Tool 权限和审批。

**确认正常项**

- Server 启动/连接需同时满足 `enabled` 和 `trusted`。
- 受管配置写入使用临时文件和 `os.replace`；导入文档先整体校验，避免部分写入。
- env/header 默认遮罩，只有显式 reveal 才返回明文；普通 catalog、Run snapshot 和事件不应携带明文 header。
- stdio 子进程继承宿主环境，并可把记录的 npm global bin 前置到 `PATH`。

**已闭环问题**

- MCP-P1-01：MCP schema 不能可靠声明只读或外部副作用，因此不再靠名称猜测风险。当前已显式装配的 MCP Tool 在 `Controlled` 和 `Project full` 下统一进入既有 `interrupt_on` / Approval / resume 链路；只有完整的 `Full access` 权限快照可直接调用。回归测试验证批准前不执行、批准后才执行。

**已接受取舍，非本轮回归**

- 用户已明确要求：标准 JSON 导入或手工粘贴缺失 `enabled`/`trusted` 时自动补为 `true`。当前相同默认也应用于 `imports/` 中外部复制的文件。该行为使“外部复制即被识别”同时成为“外部复制即可信”的便利性边界，应在后续安全升级时重新确认是否要把外部来源默认改为 disabled/untrusted；本轮不擅自改变该产品约定。
- 远程 Header 的明文落盘已记录在 `docs/HyperAgent-MCP安全升级待办.md`，当前是兼容常见 MCP JSON 的明确取舍，不重复列为缺陷。

**建议**：外部 imports 的默认信任策略列入安全升级评审。以后如需按 MCP 操作类别放行只读 Tool，必须以可审计的显式元数据为前提。

## 第 3 轮：架构边界与代码物理质量

**检查范围**：SDK 复用、模块职责、配置/运行时职责分离和重复实现。

**确认正常项**

- `McpManager` 负责文件配置与作用域，`McpConnectionAdapter` 负责连接/枚举，`McpRunToolSet` 只承担 Deep Agents 同步 Agent loop 与异步 MCP SDK 的桥接，边界总体清楚。
- 使用官方 `mcp` SDK 和 `langchain-mcp-adapters`，没有重写 MCP 协议或 JSON-RPC。
- 以 Run 为 session 生命周期是当前已文档化的设计，不将未来 Conversation 热 session R1 误判为本轮缺陷。

**已完成项**

- MCP-P2-02：发现目录已由 `McpManager` 持久化到作用域 MCP 目录下的 `discovery.json`，与标准 `servers.json` 分离；Settings 读取并展示 Tools、Prompts、Resources。

**建议**：继续保持发现元数据与标准配置分离，不把原始密钥或 Prompt 正文写入目录缓存。

## 第 4 轮：API、领域模型与数据契约

**检查范围**：前后端 DTO、保存格式、作用域引用、Run capability snapshot 和错误语义。

**确认正常项**

- 配置接受标准 `mcpServers` wrapper，也兼容直接 Server 映射；transport alias 会规范化。
- 公共 descriptor 仅提供 env/header key 和掩码状态，不直接暴露值。
- Composer 只列出 ready、enabled、trusted 的 Server，并在引用中带 scope。

**确认问题**

- MCP-P1-02：snapshot 缺少设计要求的 transport、config fingerprint、实际 tool/schema hash、resolver version 和权限摘要。当前不承诺可回放旧配置，因此该深度审计需求延期到 P2。
- MCP-P2-04：已修复。普通聊天固定传 `capability_refs: []`，显式 MCP 选择传入的 refs 原样发送；前端 API 测试覆盖两种形状。

**结论**：空 refs 已确立为稳定外部合同；snapshot 深度审计仍与 P1-02 一起延期。

## 第 5 轮：并发、可靠性与资源生命周期

**检查范围**：Run 取消、线程/事件循环、stdio 生命周期、失败关闭和队列边界。

**确认正常项**

- `McpRunToolSet` 在专用事件循环线程中维护 session，避免在 Deep Agents 的同步流中为每次 Tool 调用重建 transport。
- 启动失败会进入 `AsyncExitStack` 的关闭路径；正常 Run 的 finally 会关闭 session。
- 同一 Conversation 的 Run 队列已有生命周期锁，MCP 选择不会创造第二套并发 Run 模型。

**已闭环问题**

- MCP-P1-03：取消控制面现在同时登记模型 HTTP client 和 `McpRunToolSet`。取消时会先终止 MCP future 并关闭 session，再等待 Run 进入取消终态；正常结束也会释放登记，避免将 toolset 留在 Adapter 中。

## 第 6 轮：性能与容量

**检查范围**：连接频率、进程创建、I/O、超时与长会话成本。

**确认正常项**

- settings catalog 扫描只解析 JSON，不启动 stdio 进程或建立远程连接。
- Run 内一次连接、多次复用，避免每次 Tool 调用拉起 npx/stdio。
- stdio 的宿主 `PATH` 集成避免因环境隔离导致重复安装或命令不可见。

**风险与取舍**

- 当前“每个 Run 重新创建 Agent 和所选 MCP session”是有意的隔离边界，代价是连续多轮使用同一 Server 时会重复连接。它属于研发指南的 R1 条件性演进，需有真实启动等待/有状态 Server 证据后再改造。
- MCP-P1-03 的 300 秒阻塞等待已由取消路径的 future cancellation 覆盖；P2-03 的真实 stdio 阻塞测试确认调用线程、session 与子进程均可退出。

**建议**：先修可取消关闭并记录连接/枚举/工具耗时；R1 暂不提前实现。

## 第 7 轮：测试、可观测性与质量门禁

**检查范围**：单测、真实 transport smoke、取消/审批覆盖、事件可诊断性和前端门禁。

**现有覆盖**

- 后端已有 transport alias、配置导入/原子写入、掩码/显隐、npm global PATH、MCP Tool 装配与正常关闭的单元测试。
- 已执行后端全量测试：`315 passed`。
- 已执行前端生产构建：通过。
- MCP-P2-02：已补充持久化发现目录、GET/Refresh 接口、删除清理和 Settings 三类能力视图；后端回归覆盖 Refresh 写入、读取和删除清理。
- MCP-P2-03：已补真实 stdio 和 Streamable HTTP loopback；实际握手、枚举与 Tool 调用成功。阻塞 stdio Tool 取消后，调用线程、session、MCP worker 和子进程均退出；MCP Tool Approval 覆盖批准恢复与拒绝终止。

**确认问题**

- MCP-P2-01：已修复。`tool.started/completed/failed` 和审批工具摘要会标记 `source=mcp`；Run 开始时的 `mcp_loaded` 事件会列出实际 Server、工具名/数量及 transport，Timeline 可直接显示这些信息。
- MCP-P2-04：已修复。前端全量测试为 `146 passed`，生产构建通过。

**建议**：P1 修复继续配对应真实/半真实集成测试；前端合同门禁已恢复全绿。

## 第 8 轮：文档与实现对齐

**检查范围**：研发指南、M3 设计、当前代码与验证证据。

**确认正常项**

- 文档正确说明了 MCP 的职责边界、按需加载、三种传输、Run 级 session 和 R1 的后置条件。
- 明文 Header 的短期策略及后续 `secretRef` 升级已单独记录。

**确认问题**

- MCP-P2-05：已修复。M3 设计和研发指南已区分基础版已完成项与后续项：使用动态 refs、`discovery.json`、`mcp_loaded` 和 `source=mcp` 的通用 Tool 事件；完整审计快照、Prompt/Resource 执行桥和 Open config directory 不再伪装为当前实现。设计顶部也已更新用户手测与自动化验证事实。

**结论**：文档已按“已完成、后续审计增强、明确非目标”对齐，不将目标能力描述成已实现。

## 第 9 轮：前端与桌面体验

**检查范围**：Settings 管理、作用域切换、导入编辑、敏感值、Composer 选择和 RunTimeline。

**确认正常项**

- Settings 具备全局/项目 tabs、左侧列表和固定的 `+` 入口；无选中项时显示新增界面。
- 支持手工配置、粘贴 JSON、选择本地 JSON 文件、显示已安装 JSON、掩码/显隐敏感值与直接编辑保存。
- Composer 显示带 scope 的 Server，已选择的 MCP 会在同一 Conversation 内保持，直到用户主动取消或切换会话；这与 MCP 的“Run 可选能力”语义一致。

**确认问题**

- MCP-P2-02：已修复。Settings 提供 Test connection 与 Refresh capability catalog 两个明确动作；持久化目录显示 Tools、Prompts、Resources，并在配置变更/删除时清理。
- MCP-P2-01：已修复。Timeline 保留通用事件类型以兼容既有前端，同时显示 MCP 来源；加载事件显示 Server 的工具数和 transport。连接关闭继续由 Run 的完成/失败/取消终态和 P1-03 的清理路径审计。

**建议**：后续 UI 扩展继续读取持久化发现目录和现有 Run 事件中的 MCP 来源事实，不在前端另建非权威缓存。

## 第 10 轮：新基准、兼容策略与收尾

**检查范围**：未发布阶段的基准选择、兼容、临时产物和下一阶段准入。

**确认正常项**

- 当前尚未对外发布，可直接把完整 `mcp` snapshot/event 合同确立为新基准，而不必先背负迁移兼容层。
- 外部配置、同名 scope、npm global 和 JSON 导入均有明确产品边界；不把 MCP 市场、OAuth 或 Web Research 混入 M3 收口。

**收尾事项**

- MCP-P1-01、MCP-P1-03 与 MCP-P2-01 至 MCP-P2-05 已闭环；MCP-P1-02 保留为后续审计增强。
- `frontend/output/` 是审查开始前已存在的未跟踪生成物，不属于本报告或 MCP 收口改动。
- 已通过临时真实 stdio Server 与 Streamable HTTP Server 验证枚举、调用、权限拒绝、取消和 session/子进程清理；Refresh 恢复由 P2-02 的 API/持久化回归覆盖。

## 后续准入

M3 基础版已完成。进入 M4 Web Research 前，继续沿用现有的 Server 信任、按需选择、Approval、取消清理和事件合同；MCP-P1-02 仅在确有合规级历史审计需求时单独启动，不应阻塞第一个 MCP 消费场景。
