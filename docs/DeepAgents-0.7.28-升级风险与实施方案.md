# DeepAgents 0.7.28 升级风险与实施方案

> 状态：升级实施中；开发数据已备份，后端依赖与运行时适配已完成，验收仍在进行。  
> 评估基线：HydroAgent 当前声明并安装 `deepagents 0.6.12`；目标为 PyPI `deepagents 0.7.28`（截至 2026-10-20）。  
> 目的：在保留现有权限、审批、工具事件、Skills、摘要、会话恢复和发行行为的前提下，记录升级评估、实施与验收。

## 结论

升级在技术上可行，但属于 **DeepAgents + LangChain/LangGraph 运行时栈升级**，不能视作单包补丁。本次按用户决定在当前分支实施，开始前先备份开发数据；测试和恢复验证继续使用数据副本。当前综合风险为 **中高**；高风险主要来自 0.7.0 的默认行为变化、HydroAgent 对 DeepAgents 私有接口的 patch，以及 checkpoint 读写兼容性尚未验证。

升级的主要收益是文件工具和搜索能力改进、异步子 Agent 能力增强，以及符号链接权限检查修复。0.7.28 自身只包含 `ContextHubBackend.glob` 路径参数修复；多数行为变化来自 0.7.0 到 0.7.27 的累计内容。

**目标版本**：`deepagents==0.7.28`。当前依赖先精确固定该版本，避免未经验证的 0.7.x 版本漂移。发布构建仍应锁定或约束全部解析后的运行时依赖，避免同一 HydroAgent 版本在不同日期得到不同 LangChain/LangGraph 组合。

## 本次实施记录

- 开发数据副本位于 `%USERPROFILE%\.hydroagent-dev-backups\pre-deepagents-0.7.28-20261020-114857`；备份前开发服务未运行，复制前后均为 248 个文件、2,345,273,732 字节。
- `backend\.venv` 当前安装 `deepagents 0.7.28`、`langchain 1.4.6`、`langgraph 1.2.16`；`pip check` 通过。
- 已适配 Skills middleware、手动摘要 session id、原生递归 `delete`、todo middleware 和基础提示、`write_file` 原子防覆盖，并移除调用已删除 backend API 的旧转发。原生删除共享 filesystem write 权限和 interrupt；历史 Agent manifest 的 `delete_file` 会映射为 `delete`。
- 0.6.12 备份中的 LangGraph checkpoint 数据库复制到临时目录后，可由升级后的 saver 读取并加载 checkpoint；原备份未被打开写入。
- 后端 921 项测试、前端 475 项测试、前端 production build 与 `pip check` 均通过。临时副本上的 Runtime 启动后 `/health` 返回 200（schema 29）；首次探测使用自定义端口但未同步设置 Runtime 端口环境变量，按配置修正后通过。
- 备份中的 `foundation.sqlite3` 和 `runtime/langgraph.sqlite3` 已分别与源文件做 SHA-256 比对，哈希一致。Checkpoint 读取与服务启动均使用临时副本。
- GitNexus 全量变更检查报告 `critical`、43 个流程；具体受影响项集中在通用 `denied` 终点，路径限定上下文列出的直接调用者是本地 backend 方法。强制重建后索引仍报告落后 HEAD 2 个 commit，单符号 impact 为 `UNKNOWN`，因此静态风险等级未能确认；代码路径和权限测试已人工核对。
- 发行包构建和真实 provider API 调用仍待验收；因此本次完成的是开发版升级验证，不代表可直接发布。

## 当前集成面与基线

升级前的依赖声明位于 `backend/pyproject.toml` 的 `[deepagents]` extra：`deepagents>=0.6.12,<0.7`，安装环境实际为 0.6.12。`backend/tests/test_deepagents_contract.py` 曾硬编码相同范围，并检查私有模块、类方法和内部 reducer。

主要集成集中在 `backend/app/runtime.py`：

| 集成面 | 当前做法 | 升级含义 |
|---|---|---|
| Agent 创建 | 动态导入 `create_deep_agent`、三种 Backend、摘要中间件、通用子 Agent 与 SQLite checkpoint saver | 公开入口仍是主路径，但默认 middleware/tool 组合发生变化，需验证主 Agent、子 Agent、直接 Agent 和手动压缩四种创建场景 |
| 文件权限与审批 | HydroAgent 中间件检查工具请求并将 interrupt/approval 映射为产品事件；文件路径还会经过项目策略和自定义 backend | 新增或默认启用的原生工具不能绕过同一权限、审批、事件与恢复路径 |
| 删除 | 0.6.x 由 HydroAgent 注入受策略保护的单文件 `delete_file` | 0.7.28 原生 `delete` 支持递归；已切换并沿用 filesystem write 权限、LocalShell interrupt 和 project-rooted backend，能力范围扩大 |
| 写入 | DeepAgents 原生 `write_file` 与 `edit_file` 配合 HydroAgent 权限策略 | 0.7 的 `write_file` 可新建也可覆盖已存在文件；需决定如何维持现有用户预期与审批语义 |
| Backend / Skills | 使用 `StateBackend`、`LocalShellBackend`、`FilesystemBackend`、`CompositeBackend` 和 `SkillsMiddleware`；Skill 路由对只读目录显式设为虚拟路径 | 主体 API 看起来可继续使用；权限、路径、路由及 Skill 刷新行为需对真实包版本验证 |
| 摘要与历史 | monkeypatch `compute_summarization_defaults` 和 `_build_new_messages_with_path`，按 Run 设置阈值并隐藏 archive 路径；还调用 `SummarizationMiddleware` 私有方法执行手动压缩 | 私有实现改动是高风险点；要优先寻找公开配置/扩展点，只有确认不可替代后才保留窄范围兼容适配 |
| 状态和模型 profile | 使用 `_messages_delta_reducer`、`deepagents.graph._harness_profile_for_model` 和 harness profile 内部类型/合并函数 | 私有符号和 reducer 细节不能假定跨 0.7 稳定；需建立兼容探测和 reducer 行为测试 |
| MCP 与工具事件 | 同步执行 Agent stream；工具事件、工具来源、审批和 Run 生命周期由 HydroAgent 包装 | 依赖栈更新可能改变回调/事件消息对象或工具调用顺序，应进行真实集成验证 |

发行安装不是单一路径：GitHub release workflow、Web/Linux package workflows 和 Linux 安装脚本都基于 `backend[deepagents]` 安装依赖。因此仅本地升级成功不代表所有发行包可安装。

## 0.7 系列变化及对 HydroAgent 的风险

| 变化 | 影响判断 | 风险 | 兼容处理原则 |
|---|---|---:|---|
| `TodoListMiddleware` 由默认启用改为默认关闭 | 依赖 `write_todos`、`todos` state 或默认规划 prompt 的 Agent 会失去这些能力。HydroAgent 需要核实 parent、delegate、direct-agent 的 prompt 和工具实际依赖 | 高 | 如当前行为或内置 Agent 指令依赖 todo，显式装配 middleware 并覆盖各类 Agent；若产品不依赖，则通过行为测试确认不回归，不要为了照搬旧默认而无差别启用 |
| 默认系统 prompt 变精简，旧 prompt 常量 deprecated | Agent 的工具选择/规划行为可能变化；HydroAgent 部分 Agent 传入自有 prompt，子 Agent 可能使用默认 prompt | 中高 | 将 HydroAgent 需要的行为指令写入产品自有、版本化的 prompt；明确何处使用 DeepAgents 默认 prompt，避免依赖 deprecated prompt 常量 |
| `FilesystemBackend`/`LocalShellBackend` 默认采用 `virtual_mode=True`，并拒绝越出 root 的路径 | 默认路径语义更安全，但绝对路径、`..`、旧路径映射和 shell 工具可能表现不同 | 中 | 检查所有 backend 构造是否显式设置 mode；验证 Windows 路径、盘符、UNC、junction/symlink、项目根目录和 Skill 路由。保留虚拟根限制，不以关闭限制换兼容 |
| 文件 middleware 可以暴露递归 `delete`；权限将其视为写操作 | 删除目录可能递归移除子项；递归失败时可能已有部分内容被删除。当前 Run 的 filesystem write 策略也决定删除权限 | **高（数据影响）** | 已启用原生工具，复用 `FilesystemPermission` 的 write 规则和 LocalShell `interrupt_on`；0.7.28 middleware 对递归目标按子项保守检查。接受 `delete_file` 单文件契约到递归删除的行为扩展，并保留项目根路径约束 |
| `write_file` 在目标已存在时改为覆盖 | 0.6.x 的“文件已存在”保护不再成立；Full access 和受控访问模式下都必须确认用户看到的语义与审批是否符合预期 | **高（数据完整性）** | 做明确的行为选择。若要求零行为变化，应在工具适配层保留“已存在时拒绝/要求 edit_file”的规则，并确保检查路径与实际写路径一致；若接受微调，则只允许在同一条产品审批策略通过后覆盖，并在提示与工具说明中明确覆盖语义 |
| 移除 deprecated backend compatibility shims 和旧协议方法 | 自定义 backend 若实现旧方法、使用 backend factory、`files_update` 或旧 Result 字段将失效 | 中高 | 用 0.7 的公开 `BackendProtocol` 和 Result 类型核对每个包装类；不要迁移到已移除的兼容别名 |
| `read_file` 行号 gutter、空 `ls`/`glob` 输出变化 | 任何解析模型可见文本的逻辑或测试可能失效；业务代码应消费结构化结果 | 中 | 搜索字符串解析依赖，统一使用结果对象；对 HydroAgent 的事件展示和模型消息分别做回归 |
| `grep`/`glob` 截断、上限、超时、include glob 语义逐步改进 | 通常是正向变化，但“部分结果”和失败语义可能影响模型后续行动 | 中 | 确认截断标记对模型可见，失败不被误报成空结果；检查 HydroAgent 包装是否保留 `truncated` 和异常信息 |
| 0.7.25 修复 symlink-resolved 路径的 permission/interrupt 检查 | 安全收益；现有规则对符号链接目标可能比过去更严格地触发拒绝或审批 | 低（功能）/正向（安全） | 建立链接目标在允许、拒绝、需审批三种策略下的验收案例；接受安全收紧，不应回退到只检查词法路径 |
| 异步子 Agent 状态通知、human-wait、fork mode 等 | 可增强长任务可见性，但新增事件或并发分支可能与当前同步 Agent stream、Run 生命周期和 parent interrupt 语义不匹配 | 中 | 首次升级不启用新异步/fork 工作流；先证明既有同步委派兼容，再单独评估是否开放新能力 |
| `langchain`、`langchain-core`、provider integrations 和 `langgraph` 最低版本提高 | 是依赖栈联动更新；会影响 Anthropic/Google/OpenAI 模型适配、checkpoint、MCP、流式事件 | **高** | 对目标依赖做全量解析、导出可复现约束并执行所有 provider smoke tests；不能只验证 `pip install deepagents` |

0.7.28 的 PyPI metadata 声明至少需要 `langchain>=1.4.6`、`langchain-core>=1.6.11`、`langchain-anthropic>=1.7.6`、`langchain-google-genai>=4.4.2`、`langsmith>=0.14.11`，并要求 `langgraph>=1.2.12,<1.3.0`。当前工程虚拟环境的主要版本低于这些下限。对现有环境执行的 `pip install --dry-run --upgrade deepagents==0.7.28` 可以解析成功，但它确实会升级上述包以及 checkpoint、SDK 依赖；这只证明解析可行，不代表运行时兼容。

## 推荐的目标架构

1. **HydroAgent 保留产品级契约。** 权限判断、审批、事件名称和 payload、项目根约束、工具来源、Run 结束/恢复逻辑仍由 HydroAgent 管理。DeepAgents 负责 Agent harness、middleware 执行与 backend 操作，不把产品策略隐式交给 SDK 默认值。
2. **显式配置行为敏感的默认件。** 对 todo、prompt、文件工具 allowlist、虚拟路径和摘要策略使用 HydroAgent 显式配置。避免行为取决于“DeepAgents 某版本默认启用了什么”。
3. **隔离 DeepAgents 私有 API。** 建立一个小型 runtime compatibility adapter，把私有 reducer、summary helper、profile helper 等访问集中在单一模块，并在启动时检查版本/符号/签名。适配器不可用时应清晰报 `deepagents_unavailable`，不可静默退化成绕过权限或丢失历史。
4. **先关新能力，再独立启用。** 0.7 新增的原生 delete、async subagents、fork 等能力不应因为升级依赖就自动进入产品面。每项能力另行通过安全和 UX 评审。
5. **checkpoint 数据独立保护。** 升级前在复制的 HydroAgent profile 上运行旧线程恢复与继续对话测试；发行前备份 checkpoint 数据。若不能证实新旧 checkpoint 双向兼容，升级失败时用备份数据库恢复，而不是只降级 Python 包后继续读写升级后的 checkpoint。

## 分阶段实施计划

### 阶段 0：建立可回退基准

- 初始建议是在独立分支和全新虚拟环境实施；本次经用户确认，改为在当前分支和工程 `backend/.venv` 实施，并在依赖变更前备份开发数据。
- 记录当前 Python、deepagents、LangChain、LangGraph、provider integrations、SQLite saver 版本与发行安装命令。
- 使用备份数据副本验证旧 checkpoint 读取；后续完整恢复演练仍使用可丢弃的临时副本，不在唯一数据上做迁移试验。
- 对当前 0.6.12 跑完后文的基线测试并保存结果，作为行为对照。

### 阶段 1：依赖与打包可解算性

- 将可选依赖范围调整为经过验证的 0.7 目标；验证 `backend[deepagents,dev]`、release extra 及各个平台 package install 均可从干净环境解算。
- 生成发行专用的依赖约束/锁定输入，至少固定 DeepAgents 和 LangChain/LangGraph 主栈版本。将 wheel 元信息与运行时实际装入包版本对照，避免 egg-info、sidecar 和打包 venv 不一致。
- 验证 Windows、macOS、Linux 支持的 Python 版本和 wheel 可用性；检查 PyInstaller 收集动态导入的包、profiles、middleware 和 provider 模块。
- 保留解析报告作为构建产物或 CI 日志。Resolver 成功只是本阶段门槛，不作为兼容结论。

### 阶段 2：兼容契约与私有 API 收敛

- 更新 `test_deepagents_contract.py`：从旧的 `<0.7` 断言迁移为“目标版本允许范围 + 必要公开接口存在 + 适配器所需私有接口显式检查”。只有经过确认的内部依赖进入 adapter 合同。
- 对 `_messages_delta_reducer`、`SummarizationMiddleware` 的私有方法、`_harness_profile_for_model` 和 profile 合并内部函数逐一检查 0.7.28 源码；按公开 API 优先原则替换。必须保留的 patch 写清输入/输出语义和失败行为，并有定向契约测试。
- 将摘要阈值、保留比例和 archive-path 控制改成稳定的产品配置/扩展点；如 0.7 没有足够公开 API，先将 monkeypatch 限制在 adapter 内，并检测目标方法签名及返回结构，禁止在整个业务模块散布私有调用。
- 检查自定义 backend 包装器及 `WriteResult`、`EditResult`、`GlobResult`、`GrepResult`、`LsResult` 对象字段和构造方式，不再依赖旧 shim 或已移除字段。

### 阶段 3：恢复原有 Agent 行为

- 构造一份显式 middleware 组合，分别用于普通聊天、可委派 Agent、直接 Agent 和手动压缩，不依赖 0.7 隐式默认件。
- 对照当前 0.6.12 观察到的有效工具集和 system prompt：确认 todo 是否实际出现及被 prompt 使用；如使用，则明确加回主 Agent 和对应子 Agent；如果产品已不用 todo，则记录为允许的微调并验证不会影响内置 Agent 指令。
- 文件工具制定清单：保留 `read_file`、`edit_file`、`write_file`、`ls`、`glob`、`grep`、`execute` 的现有可见性策略；启用原生 `delete` 并由相同 filesystem write policy/interrupt 控制。历史 Agent manifest 中的 `delete_file` allow/deny 名称规范化为 `delete`。
- 对 `write_file` 明确覆盖策略。为严格兼容，存在文件时继续拒绝原生覆盖并引导使用 `edit_file`，或者把覆盖操作改成显式审批动作。两种行为不可含糊地依赖 Full access/Controlled access 的偶然差异。
- 明确产品 prompt 中需要保留的工具选择、审批说明、Skills 使用、子 Agent 委派和文件操作行为；用 HydroAgent 自有文案承载，不依赖已 deprecated 的 SDK prompt 常量。
- 验证所有 `FilesystemBackend`、`LocalShellBackend`、`CompositeBackend` 实例的根目录和虚拟路径配置。对 symlink/junction 的拒绝与审批采用 0.7.25 更严格的真实解析路径规则。

### 阶段 4：运行时、状态与历史兼容

- 验证 delta reducer 在普通增量消息、工具调用/结果、provider multimodal blocks、resume checkpoint 和重放流程中的状态等价性。
- 用升级前保存的 checkpoint 副本恢复旧线程，检查可读消息、工具调用链、summary event、归档文件路径和继续运行；再用新版本创建线程并验证后续 reload。
- 覆盖自动摘要阈值、保留消息比例、摘要后 archive 读取、手动 compact、长消息压缩、工具参数截断和并发 Run 使用不同摘要阈值。
- 验证 interrupt/resume：文件工具等待审批后，重启进程并恢复 Run；拒绝/批准后只能执行一次，工具事件和 approval action 保持关联。
- 首次上线不迁移或重写业务数据库结构。若 checkpoint 格式不兼容，设计分版本 checkpoint 命名空间或受控备份/恢复机制，再单独评估数据迁移。

### 阶段 5：回归、灰度和发行

- 先在开发环境和内部 canary 中使用新虚拟环境与数据副本运行；记录 Agent 构建失败、middleware import 错误、工具失败、审批挂起、恢复失败和 provider API 错误。
- 依序构建 Windows 安装包、macOS 包、Linux/Web release 包，并在干净用户目录安装；检查启动时懒导入、首次模型调用、升级安装和卸载/重装。
- canary 验收通过后再切换正式依赖约束。保留上一发行包、上一组依赖锁和 checkpoint 备份。回滚时将程序依赖与 checkpoint 数据作为一个恢复单元处理。

## 验收矩阵

| 场景 | 必须证明的结果 |
|---|---|
| 普通聊天 | 既有模型 profile 可构建 Agent、流式返回、保存消息并在 UI 中完成 Run；提示词和工具清单符合产品配置 |
| 文件读取/搜索 | 项目根内读写正常；`glob`/`grep` 空结果、部分结果、超时、匹配上限都可区分；大文件分页和行号展示不丢内容 |
| 写入保护 | 新文件创建符合现有权限；已有文件按选定的兼容策略拒绝、编辑或审批覆盖；路径逃逸与 symlink 目标受策略控制 |
| 删除与权限 | 原生 `delete` 仅在 filesystem write 允许时暴露；Controlled access 在 LocalShell 下挂起审批，拒绝不执行；Full access 仍受 project-rooted backend 的虚拟根约束；验证文件和目录删除、路径逃逸与符号链接 |
| Skills | 全局/项目 Skill 可发现、刷新和读取；只读路径不能写；Skill 安装目录链接逃逸仍拒绝；`allowed-tools` 与当前 UI/权限语义一致 |
| 子 Agent | 同步委派和直接 Agent 的模型、工具、权限、interrupt、事件来源与 parent Run 一致；主 Agent 可观察子 Agent 失败；首轮不启用未验证的 async/fork |
| 摘要与恢复 | 自动/手动摘要维持配置阈值；archive 路径不泄露给模型；旧线程 checkpoint 可恢复并继续；恢复不会重复执行已完成工具 |
| provider | 当前支持的 Anthropic、Google、OpenAI/兼容模型至少各有一次真实 API smoke test，覆盖工具调用、文本流和 multimodal 能力过滤（若 profile 支持） |
| 发布包 | 所有 release workflow 从干净环境解析同一目标版本；应用能启动、惰性加载 DeepAgents、首次运行模型并完成升级/回滚演练 |

后端自动化验证使用仓库指定的虚拟环境：`backend\.venv\Scripts\python.exe -m pytest backend\tests ...`。实际升级验证要在隔离的新环境中等价执行同一测试集；此外必须通过 release build、`git diff --check`，并检查测试是否真实导入 0.7.28，而不是被 monkeypatch/fake 依赖绕过。当前测试大量覆盖 runtime 逻辑，也有 `test_deepagents_contract.py`、Skills、delegate permissions、MCP 和 tool-run lifecycle 专项；这些仍需要端到端 smoke test 补足。

## 回滚策略与停发条件

- 回滚目标包括上一版本安装包、依赖约束和升级前 checkpoint 数据副本。仅降级 `deepagents` 但继续使用新版本写过的 checkpoint，不视作安全回滚。
- 若旧 checkpoint 在 0.7.28 下不能恢复，或新 checkpoint 无法用旧版读取，则暂停发布，先实现 checkpoint 分版本存储/导出迁移方案。
- 若新增原生工具可以绕过 HydroAgent permission、approval 或 tool event callback，立即停发；不能以更新系统提示词代替权限控制。
- 若无法防止未审批覆盖、删除或路径逃逸，升级不进入 canary。
- 若 provider 集成导致模型工具调用或 stream 结构变更，先定位依赖版本或 adapter 兼容问题；不通过放宽权限或吞掉错误来修复。

## 资料来源

- [DeepAgents 0.7.0 release notes](https://github.com/langchain-ai/deepagents/releases/tag/deepagents%3D%3D0.7.0)：重大变更、filesystem 默认行为、todo、prompt、write/delete 与 backend API 变更。
- [DeepAgents 0.7.25 release notes](https://github.com/langchain-ai/deepagents/releases/tag/deepagents%3D%3D0.7.25)：symlink 权限检查、沙箱 glob/grep 修复及搜索性能变化。
- [DeepAgents 0.7.26 release notes](https://github.com/langchain-ai/deepagents/releases/tag/deepagents%3D%3D0.7.26)：异步子 Agent 状态和 summarizer 暴露。
- [DeepAgents 0.7.27 release notes](https://github.com/langchain-ai/deepagents/releases/tag/deepagents%3D%3D0.7.27)：异步子 Agent 状态更新与名称传播。
- [DeepAgents 0.7.28 release notes](https://github.com/langchain-ai/deepagents/releases/tag/deepagents%3D%3D0.7.28)：`ContextHubBackend.glob` 路径参数修复。
- [PyPI deepagents 0.7.28 metadata](https://pypi.org/project/deepagents/0.7.28/)：Python wheel、版本和运行时依赖约束。

本方案基于仓库当前源码与上述发布材料形成；实施阶段仍需对目标 wheel 的源码/API、实际依赖解析结果和各平台发行产物重新验证。文档中的“风险”是兼容性判断，不是对 0.7.28 中所有新能力的启用建议。
