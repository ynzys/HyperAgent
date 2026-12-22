# 定时任务：调研证据与逐条依据

> 这是 [定时任务设计说明](HyperAgent-定时任务设计说明.md) 的**证据附件**，写给实现者和评审：每条结论对应哪个平台、哪份官方文档。
> 只想了解方案本身，请读设计说明；需要查证"为什么这么定"，再读本文。
>
> 状态：2026-12-22，**已实现**（`backend/app/schedules.py`、`schedules` 表、桌面/Web `/schedules*` 路由、移动 App 会话同步、设置页「定时任务」分区）。
>
> 事实优先级：当前代码 > 本文。本文的"业界参考"一节引用第三方产品官方文档（URL 见 §11），标 **[推断]** 的段落是我的判断而非厂商声明。

## 1. 目标与边界

**目标**：让本机 Agent 在指定时间无人值守地跑一轮**普通会话**——复用现有的 Run、队列、审批、SSE、持久化与时间线，不新建执行引擎。每个任务绑定一个自己的会话，结果就落在那里；任务可以停用、立即运行、回看历史。

**第一阶段不做**：跨设备/云端执行、任务依赖编排（DAG）、定时以外的事件触发（webhook/IM 触发）、把结果主动推到 IM（只预留出口抽象，见 §7）、任务级权限覆盖、秒级调度。任务级能力选择已经落地，保存的是自动运行时的能力集合。Web 多用户的项目所有权、账户授权和 MCP 项目状态校验属于当前实现的一部分。

## 2. 现有系统的既成事实与约束

这些是代码事实，不是设计选择；它们决定了本设计没有太多自由度。

| 事实 | 位置 | 对设计的影响 |
| --- | --- | --- |
| Run 在后端独立执行，前端只是订 SSE | `service.py` `_execute` 由 `asyncio.create_task` 调度 | 定时触发只需一个入口，不需要新执行路径 |
| 入口只有一个：`service.start(conversation_id, content, ...)` | `main.py` `/conversations/{id}/messages` | 调度器直接调用它，绕过 HTTP 但共用生命周期锁与队列 |
| 无人值守会被审批卡住 | `PermissionPolicy` 两档预设；`runtime._native_interrupts` | 必须显式定义"任务用什么策略跑"，否则 Controlled 项目下任务永远停在 `waiting_approval` |
| 应用不运行就不触发 | 调度器是后端进程内组件 | 必须公开"漏跑"语义（§4） |
| 运行中退出会留痕 | `store.interrupt_incomplete_runs()`（启动时） | 中断轮的助手消息会写"本地运行时重启"说明，任务侧不需要重复解释 |
| 桌面实例按应用标识互斥 | `src-tauri/src/lib.rs`（Tauri single-instance 插件）；开发版 `com.hyperagent.desktop.dev`、安装版 `com.hyperagent.desktop` | 同一通道第二次启动会唤回已有主窗口；开发版和安装版可并行，并使用不同数据根与 Runtime 端口。若其他启动方式将多个 Runtime 指向同一数据库，调度仍必须用条件更新抢占（§4.5） |
| 没有系统通知能力 | `src-tauri/Cargo.toml` 仅 dialog/log/process/shell/updater | "结果出口"必须显式设计（§7）；OS 通知要新增 `tauri-plugin-notification` |
| 设置页分区固定 | `Settings.tsx`（models/context/web/environment/permissions/skills/agents/mcp/appearance/updates） | 任务管理放这里，不新造顶级导航 |

### 2.1 桌面、Web 多用户和移动 App 的能力边界

| 平台 | 自动运行能力 | 人工消息能力 | 运行时边界 |
| --- | --- | --- | --- |
| 桌面版 | `builtin:web-access`、`builtin:web-research`、Agent、Skill、MCP、本地工具 | 可临时覆盖任务集合 | 使用本机 Runtime 和项目权限 |
| Web 多用户版 | `builtin:web-access`、`builtin:web-research`、Agent、Skill、MCP | 可临时覆盖任务集合 | 项目所有权、账户授权、服务授权、模型授权和 MCP 启用/信任状态都要校验；拒绝本地 `tool:` 能力 |
| 移动 App | `builtin:web-access`、`builtin:web-research`、Agent、Skill、MCP | 可临时覆盖任务集合 | 不提供本地工具；进入任务会话时同步任务保存的能力 |

三种平台都把任务保存能力用于自动 Run。人工修改只附着于当前人工消息，不回写 `schedules` 表，也不改变下一次自动触发的能力集合。

## 3. 业界参考（证据优先）

### 3.1 先抄"诚实的调度分层"
Claude Code 同时提供三种调度面，并且**在文档里明说各自什么时候会失效**：

- **会话级**（`/loop`、`CronCreate`）：只在 Claude Code 运行且空闲时触发，关掉就没了，**没有补跑**。
- **机器本地**（Desktop 定时任务）：需要应用开着、机器醒着；有补跑。
- **云端**（Routines）：不依赖本机，但有每日运行上限与订阅要求。

对本地优先的产品，这是最重要的一条：**不要假装一个计划任务能在应用关闭时执行**。HyperAgent 第一阶段只有"机器本地"这一层，因此必须在 UI 与文档里直接写明"应用未运行时不会触发，会在下次启动时补跑一次（§4.4）"。

### 3.2 计划怎么定义

- **5 段 cron 是共识**：Claude Code 的会话级与桌面级都用 5 段 cron（本地时区，`0`/`7` 都是星期日，DOM+DOW 采用 Vixie 的"OR"语义），并**明确拒绝** `L`、`W`、`?`、`MON`/`JAN` 别名与秒级。
- **不能精确表达时要回报**：Claude Code 把 `7m`、`90m` 这类不能干净映射到 cron 的间隔四舍五入，并把结果告诉用户。
- **存储与显示分离**：Devin 的 Automations 底层用 iCalendar RRULE（`FREQ=WEEKLY;BYDAY=MO;BYHOUR=9`），**本地时间显示、UTC 存储**；OpenHands 未指定时区时默认 UTC（对个人本机产品这是坏默认）。
- **产品化程度不同**：GitHub Copilot 的 Automations 只给 `每小时 / 每天 / 每周` 预设，不暴露 cron；HyperAgent 的目标用户能读 cron，因此采用"预设 + 自定义表达式"两者都给。

### 3.3 无人值守的权限：四条可抄的规则 + 一个反面教材

**反面教材**：Claude 的云端 Routines **默认带上用户的全部 connector，写操作在运行中不再询问**，且没有权限模式选择器。对个人本机 Agent 必须反过来：**自动任务默认不加载可选能力，要用什么就显式点名**。人工聊天仍然可以临时调整当前消息的能力，临时调整不回写任务配置。

可抄的四条：

1. **任务级权限记录，可复核、可撤销**：Claude 桌面定时任务给每个任务独立的权限模式与"总是允许"记录，能在任务详情里查看和撤销；标记 `requiresUserInteraction` 的 MCP 工具**永不**获得"总是允许"。
2. **公开一份"任何模式都自动批准不了"的清单**：即使 `bypassPermissions`，显式 ask 规则、`AskUserQuestion`、需要用户交互的 MCP 工具、关键路径的 `rm` 也都不放行。本机 Agent 应有同样一份"不可溶解集"。
3. **靠结构限制爆炸半径，而不是靠提示词**：GitHub Copilot 云 Agent 只能推单个分支、不能直接执行 `git push`、PR 必须人工合并；Agentic Workflows 默认只读、写只能通过声明的 `safe-outputs`。
4. **归属即约束**：GitHub 把自动化产出的 PR 归属到"自动化创建者"，于是该账号**不能审批自己的 PR**。本机 Agent 若要替用户开 PR，可以直接照搬这条。

### 3.4 结果出口：业界统一是"类型化事件 + 可插拔投递"

三个可抄的实现，成本都很低：

| 产品 | 形态 | 载荷 |
| --- | --- | --- |
| Codex | `config.toml` 的 `notify = ["notify-send", ...]`：每轮结束 **spawn 一个程序**，JSON 作为参数 | `{type:"agent-turn-complete", thread-id, turn-id, cwd, input-messages, last-assistant-message}` |
| Claude Code | Notification hook 的 matcher | `agent_needs_input`、`agent_completed`、`auth_success` 等 |
| GitHub Copilot | hooks | `sessionEnd`、`agentStop`、`errorOccurred`（同步阻塞，建议 <5s） |

共同点：**出口是"事件 + 投递"，不是"写日志"**。这正好是 IM 后来的接入点——IM 只是若干投递实现之一，调度器本身不需要知道 IM 存在。

### 3.5 漏跑与并发的业界差异（含明确的文档缺口）

- **Claude 桌面**：启动/唤醒时检查最近 **7 天**，**只补跑最近一次漏掉的，更早的直接丢弃**；跳过原因可见（电脑睡眠 / 上一次还在跑 / 其他任务在跑）。因为任务可能在深夜才跑，官方建议在提示词里加时间护栏。
- **Claude 会话级**：不补跑；忙时**等空闲再触发**，不会中断进行中的回合。
- **ChatGPT Tasks**：有活动任务数上限；删除会话或不活跃会让任务自动暂停，并有专门文档解释"为什么暂停"。
- **Codex automations / GitHub Copilot automations / OpenHands automations**：**没有公开的漏跑或重叠策略**——这是文档缺口，不是可以照抄的答案 **[判断]**。对个人 Agent 来说这恰恰是最容易出事故的地方（同一个工作区被两个夜间任务同时改），所以我们要自己定义并公开（§4.4、§4.6）。

### 3.6 上限是一等公民

Devin（ACU 预算 + 默认 50 次/小时限流 + 网络策略白名单）、GitHub Agentic Workflows（`max-ai-credits` 默认 1000/次）、OpenHands（单次默认 10 分钟超时）、Copilot 云 Agent（59 分钟硬上限）、ChatGPT（任务数上限）——同一件事：**无人值守的工作必须有可配置的花费/频率/时长上限**。HyperAgent 第一阶段的最小对应物：任务级"单次运行预算"沿用现有 web 工具次数上限 + 面板上可见的"上次运行状态"，不引入新计费维度。

### 3.7 三件不照抄的事

1. **不把触发文本当可信指令**：Claude 把 API/webhook 触发的 `text` 包成 `<routine-fire-payload>` 不可信数据，并要求保存的提示词显式选择加入。我们第一阶段没有外部触发，但一旦接入 IM，这条立即适用。
2. **密钥不进调度配置**：GitHub 明确警告不要把密钥写进 automation 的 prompt（automation 不随仓库走、但对有仓库权限的人可见）。
3. **不要把"开始了/退出了"当成"成功了"**：Claude 明确写了运行列表里的绿灯只代表"会话启动且没有基础设施错误"，**不代表提示词里的目标达成**。出口事件必须能表达"结果 / 需要人介入"，而不只是进程退出。

### 3.8 关于 "hermas"

本次调研没能定位到一个叫 Hermes（hermas）的 agent 框架并核实其调度实现；同名最接近的是 Nous Research 的 Hermes **模型**（不是框架，无调度面）。这一项按**未核实**处理，不写入决策依据。如果指的是某个具体仓库，给我名字我再补一轮。

## 4. 调度语义（定稿）

依据见 §11；本节每条规则都对应一个可引用的平台先例，**没有先例的地方明确写成我们的判断**。

### 4.1 表达式方言

5 段 `分 时 日 月 周`。支持：`*`、`N`、`a-b`、`*/n`、`a-b/n`、`N/n`、逗号列表，以及 3 字母月份/星期名（`JAN`、`MON`，大小写不敏感）；星期日写 `0` 或 `7` 都可以。

日/周同时受限时按 POSIX/Vixie 的 **OR** 语义，并且**不实现** Vixie 那个"`*` 起始的日字段与周字段做 AND"的历史 bug（croniter 把它做成 `implement_cron_bug=True` 的可选开关，说明业界不认为它是标准）。

**明确拒绝并在错误里指出方言**（而不是猜）：6/7 段（Quartz 的秒与年）、`L`/`W`/`#`/`?`（Quartz、Cloudflare）、`@daily` 一类宏（cronie/K8s/Airflow）、`TZ=`/`CRON_TZ=` 前缀（被 K8s 直接拒绝）。理由与 Claude Code 一致：宁可拒绝，也不要静默理解成别的东西。

### 4.2 时区与 DST

- **任务保存自己的 IANA 时区**（创建时默认取本机时区），**瞬时一律 UTC 存储**（`next_run_at`/`last_run_at`），每次 tick 在保存的时区里求值。这是所有严肃平台的共同做法（Cloudflare"按 UTC 执行"、Cloud Scheduler 的 `time_zone` 默认 UTC、GitHub Actions 默认 UTC 但支持 IANA 字段、K8s `.spec.timeZone`），也避免 systemd 警告过的"按本地时间存储"陷阱。
- **DST 策略采用"顺延 + 不重复"**：(1) 春季跳变导致本地时间不存在时，**顺延到下一个存在的时刻**——按 GitHub Actions 的政策（2:30 的调度推进到 3:00），我们的实现落在 gap 推移后的 `03:30`（`zoneinfo` 的自然映射），两者都避免"静默不跑"，差别只在半小时；(2) 秋季回拨导致同一本地时间出现两次时，**只跑一次**（Debian cron 的"注意避免重复运行"）。
- 明确**不采用** Vixie/cronie 的"不存在的本地时间永不匹配"（crontab(5)）：对用户可见的任务，静默不运行是最难被发现的失败模式。
- 两种情形都要有测试，使用固定的 tz 数据库快照 + 注入时钟。

### 4.3 到点判定与立即运行

- tick 间隔 30 秒；"到点"= 最近一次匹配时刻 ≤ now。
- **立即运行**是显式的额外触发，不改变 `next_run_at`；停用状态下也允许（它就是手动测试入口）。

### 4.4 漏跑：最多补最近一次

- **补跑窗口 24 小时**：启动/唤醒时若错过的时刻落在窗口内，**只补最近一次**；窗口外的直接丢弃并标记 `missed`。
- 窗口内但迟到超过 5 分钟容差 → 状态 `missed`，UI 写明"应用未运行时错过，本次为补跑"；准时 → `started`。
- 设置页提供**全局开关**"应用未运行时补跑"（默认开）。
- **我们与 systemd `Persistent=`（默认 false）和 Windows `StartWhenAvailable`（默认 false）的默认相反**：它们的默认是不补跑。选择的依据是同类产品与同场景：Claude 桌面端默认"只补最近一次"、launchd 与 anacron 总是补跑一次，而个人 Agent 最常见的场景恰恰是笔记本合盖。
- **不做** Airflow `catchup=True` 式的顺序补齐：夜间任务在白天连环补跑是用户最不希望的失败模式；K8s 的做法更保守（错过超过 100 次直接报 `too many missed start times`），我们用 24 小时窗口达到同样效果。

### 4.5 抢占与"至多一次"

- 桌面单实例限制只覆盖相同应用标识的桌面进程，不提供数据库级互斥（§2）。因此若多个 Runtime 通过自定义启动方式指向同一数据库，调度触发仍必须使用**条件更新**：以读到的 `next_run_at` 作为期望值做比较交换，抢占成功才发起 Run，抢占失败直接跳过。
- 端到端 exactly-once 没有任何平台承诺（K8s：CronJob "approximately once"，并明确要求 Job 幂等；SQS 标准队列："at-least-once"）。我们的承诺是 **at-least-once + 抢占**，且任务体天然可重复（每次只是一条会话消息）。
- **不引入"每次触发一行 occurrence 表"**（Airflow/anacron/systemd 状态文件的写法）**[判断]**。理由：任务默认单飞（§4.6 的 Skip），而每轮运行的完整历史已经落在任务会话里，任务行上的 `last_*` 足以回答"上次发生了什么"。代价明确：看不到"过去 N 次触发的清单"；如果将来需要，加一张 occurrence 表即可，不改变现有语义。
- 崩溃恢复：抢占后、发起 Run 之前进程退出，会在任务上留下 `starting`；启动时由恢复逻辑改写为 `interrupted`（对齐现有 `interrupt_incomplete_runs` 的做法），而不是永远停在"正在启动"。

### 4.6 重叠：默认 Skip

- 该任务的会话里**仍有活动 Run** 时，本次触发**跳过**，并在任务上记录 `skipped` + 原因（对齐 Windows `IgnoreNew` 默认值、APScheduler"默认同一 job 只允许一个实例"、systemd"已在运行则不重启"、Cloud Scheduler"不会同时存在两个未完成的执行"）。
- **不提供 Replace**：K8s 的 `Replace` 语义是"取消当前运行的 Job"，对 Agent 的破坏性太大（可能在写文件的中途被打断）。`Queue-one` / `Parallel` 作为以后的高级选项，不在第一阶段。
- 跨任务不设并发限制：每个任务有独立会话，工具副作用仍由各自的权限策略约束。

### 4.7 上限、horizon 与失败

- 任务数上限 50（**每个项目**；对齐 Claude 会话级 50 个的上限数量级）；最小间隔 1 分钟（Claude 同为 1 分钟，GitHub Actions 为 5 分钟）。删除任务会释放名额。
- **下次匹配的搜索 horizon = 50 年**（对齐 croniter 的 `max_years_between_matches` 默认 50 年），保存时用 strict 语义校验：`0 0 31 2 *` 这类跨字段不可能的表达式直接拒绝，错误信息指明字段（"bad minute" 式）。
- **连续 3 次启动失败自动停用**并在列表标注（对齐 Devin 的 Error 状态与失败即暂停的直觉）；手动重新启用即重置计数。
- 不引入"7 天自动过期"：那是会话级临时循环的产物，不适合个人长期任务。

### 4.8 测试策略

- **注入时钟与时区**（.NET `TimeProvider`/`FakeTimeProvider` 的模式）：调度器把 `clock` 与 `zone` 当构造依赖，生产用系统时钟，测试用固定时钟。
- **golden 表**：用 croniter 离线生成一批期望序列（覆盖 DST 跳变日、闰日、月末、跨年、`*/n`、列表与区间），把结果作为字面期望写进测试，**运行时与 CI 都不新增依赖**（sidecar 打包与离线环境都不受影响）。
- **性质测试**：`next(next(t)) > next(t)`；`matches(next(t))` 为真；不可满足的表达式必须在 horizon 内终止而不是空转；并发抢占只有一个赢家。
- 不需要新增测试框架：现有 pytest 足够；不引入 Hypothesis（收益不足以承担新依赖）。

## 5. 数据模型

`schedules` 表（schema v16）：

| 列 | 语义 |
| --- | --- |
| `id` | 任务 id |
| `project_id` / `conversation_id` | 所属项目与**任务专有会话**（1:1）。任务删除不会删除会话与历史 |
| `name` / `prompt` | 任务名（会话标题）与每轮发送的提示词 |
| `cron` | 5 段表达式，写入时按 §4.1 校验 |
| `timezone` | IANA 时区名（创建时默认取本机时区，可改）。求值在这个时区里做，见 §4.2 |
| `enabled` | 停用后不再触发；`next_run_at` 保留，重新启用时重算 |
| `capability_refs_json` | 自动运行时要加载的能力引用。内置能力支持 `builtin:web-access`、`builtin:web-research`，同时支持 `agent:<name>`、`mcp:<scope>:<server>` 和桌面本地工具 `tool:<scope>/<package>`；默认空 |
| `next_run_at` / `last_run_at` | UTC ISO |
| `last_run_id` / `last_status` / `last_error` | 最近一次：Run id；`starting`/`started`/`missed`/`skipped`/`error`/`interrupted`；原因（含跳过原因） |
| `consecutive_failures` | 连续启动失败计数，达到 3 自动停用（§4.7） |

**为什么 1:1 会话**：重复运行的输出需要稳定的落点与上下文（OpenHands 也是"每次运行创建一个会话"）；把多轮结果混进用户的日常会话会污染上下文与压缩逻辑。

## 6. 运行合同与无人值守权限

触发时调用 `service.start(conversation_id, prompt, capability_refs)`——**不传权限覆盖**：

- **任务沿用项目权限，v1 不做任务级权限覆盖**：项目是 Full access 时任务可无人值守跑完；项目是 Controlled access 时工具调用会走正常的 Approval 中断，无人值守下会**停住**。我们不静默放大权限，而是把"等待审批"显示在任务上，并在出口事件里报"需要人介入"。
- **为什么不做任务级覆盖（已查证代码）**：`runtime._native_interrupts` 的拦截粒度是"每个工具"（`ls`/`read_file`/`write_file`/`delete`/`execute`…），`execute` 一开就是整条命令行（分不出 `git push`、`rm` 与别的命令）；`models.normalize_permission_policy` 又会把手写的自定义策略收敛回两档，所以"文件放行 + 命令行仍拦"的中间态在存储层表达不了，属于权限模型改造。文件工具的删除有独立开关 `delete`，shell 内的删除没有。
- **能力默认关闭**：`capability_refs` 默认为空；开启网页能力、Agent、MCP 或桌面本地工具都必须在任务配置中显式选择。Skill 通过独立的 `skill_ref` 保存。人工消息可以临时使用另一组能力，但这组能力只随人工 Run 发送，不写回任务。
- **Web 多用户授权**：任务写入前检查当前账户是否拥有项目。Agent 引用按账户授权范围校验，MCP 引用必须是当前项目中已启用且已信任的 Server，`tool:` 引用直接拒绝。Skill 引用允许在目录变化后保留，编辑器显示不可用状态，执行时重新解析。
- **Web 自动运行身份**：调度器根据任务项目的当前所有者加载账户，重新检查账户、项目、服务授权、模型授权和能力范围后才启动 Run。所有权变化会影响后续自动运行，不沿用创建任务时的旧账户。
- **触发前置检查**：该任务的会话里仍有活动 Run 时直接跳过（§4.6），不会把新消息塞进队列与上一轮抢上下文。
- **"不可溶解集"降级为后续项**：三条底线（删除类命令、工作区之外的写入、`git push`）只有在将来真的引入任务级全放行时才必须一并实现；以当前粒度，shell 内的删除与 push 无法单独拦截——这条写进那项工作的前置条件。

## 7. 结果出口（IM 的接入点）

第一阶段实现一个内部投递抽象（名称暂定 `ScheduleNotifier`），出口事件形态对齐 §3.4：

```
schedule.run.started   {schedule_id, run_id, conversation_id, late: bool}
schedule.run.finished  {schedule_id, run_id, outcome: "ok"|"needs_input"|"failed", summary}
```

投递实现（按落地顺序）：

1. **应用内**：侧栏/任务列表上的状态点 + 会话未读标记（现有 `notice` 机制只适合瞬时提示，不够）。
2. **系统通知**：需要新增 `tauri-plugin-notification`（§2），在应用未聚焦时投递；这是"应用开着但你没看"的场景。
3. **IM**：作为同一个出口的下游实现（§11 的 IM 调研结论：飞书/Slack/Discord/Telegram/钉钉/企业微信都支持**出站长连接**，桌面端无需公网 endpoint；Teams 例外）。IM 连接器是独立的一大块工作，本设计只为它留出口。

**注意**：出口事件报的是**结果**而不是"进程退出"（§3.7），并且不含提示词全文、文件内容或任何凭据（§3.7 第 2 条）。结果由 Run 自身的终态判定，复用现有 Run 事件流（同一套 SSE / 事件表），不新造执行观察机制：`WAITING_APPROVAL` → `needs_input`；`SUCCEEDED` → `ok`；`FAILED` / `INTERRUPTED` / 被取消 → `failed`。

**实现状态（2026-12-22）**：上述判定已经落地为任务列表上的可见状态——`GET /schedules` 的每一项带 `outcome`（`ok` / `needs_approval` / `failed` / `running`），列表会为后三者显示可见提示并能一键打开该任务的聊天。Web 多用户路由还执行项目所有权和能力授权校验，移动 App 会把任务能力同步到绑定会话的输入区。`schedule.run.started` / `schedule.run.finished` 两个投递事件**尚未实现**：形态已定，等系统通知或 IM 作为第一个真实消费者接入时再落地，避免先建一个没有消费者的投递抽象（§3.4 的"出口"设计不变）。

## 8. API 与 UI

### 8.1 路由（写方法都走现有写令牌）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/schedules` | 全部任务（含 `project_id`/`conversation_id`，供跳转会话） |
| POST | `/schedules` | 新建：`project_id`、`name`、`cron`、`timezone`、`prompt`、`catch_up`、`capability_refs`、`agent_mode`、`skill_ref`；后端自动创建同名会话 |
| PATCH | `/schedules/{id}` | 改名字/表达式/时区/提示词/启停/能力、Agent 模式和 Skill；改表达式、时区或重新启用时重算 `next_run_at` |
| DELETE | `/schedules/{id}` | 删除任务（保留会话） |
| POST | `/schedules/{id}/run` | 立即运行（不动 `next_run_at`） |
| GET | `/schedules/{id}/runs` | 读取该任务最近的运行记录 |

响应体含 `next_run_at`、`last_*`、`outcome`、`chat_active` 和 `next_runs`（接下来 3 次运行时间）。Web 写接口还执行 CSRF 和项目所有权校验。前端使用频率预设和本地化文案展示人类可读的描述，后端负责 cron 校验与运行时间计算。

### 8.2 UI（设置 → 定时任务）

- 列表：任务名、表达式 + 人类可读描述、下次运行（按任务时区）、最近一次状态（`missed`/`skipped`/`error`/等待审批各有专门文案与原因）、启停开关、立即运行、删除、**打开该任务的会话**。
- 新建/编辑：名称、**频率预设 + 时间选择（不要求写 cron）**、**用一句话把选择复述出来**（"每天 09:00" / "周一和周三 07:30"）、保存前预览接下来 3 次运行时间、始终显示将要使用的表达式、时区（默认本机，可改）、提示词，以及自动运行能力。能力区包含联网搜索、深度研究、Agent、Skill、MCP Server 和桌面本地工具包。权限不单独设置：页面直接显示"这个项目下任务会自己跑完 / 会停下来等你批准"（§6）。
- 任务绑定的聊天输入区复用普通聊天的能力选择器。它初始展示任务保存的自动运行能力，人工修改只影响本次消息，不更新任务；任务编辑页保存后，聊天区会以新的任务能力作为默认值。
- 桌面、Web 和移动 App 都遵循该输入区规则。删除任务后，移动 App 恢复普通会话默认能力。Web 端能力选择仍受当前账户和项目可用目录限制。
- 校验反馈**指明字段**（"分钟：无法解析"、"这个表达式在 50 年内没有匹配时刻"），而不是抛一个笼统错误。
- 文案硬要求：明确写出"应用未运行时任务不会执行；启动后最多补跑最近一次（24 小时内的）"。
- 全部复用现有 token 与控件规范（见 `AGENTS.md` 的 UI 原则），不新增字号/圆角/颜色。

## 9. 安全边界

- 任务定义里**不存密钥**，需要密钥的场景走已有的环境变量/模型配置。
- `capability_refs` 白名单校验在写入层与接口层各做一次。
- 任务不引入任何权限变化（§6）；任务列表必须如实显示"该项目是 Controlled access，任务遇到工具会等你批准"。删除任务不删除会话，因此审计轨迹（用户消息、Run、事件、审批）默认保留。
- `last_error` 与出口事件都不包含提示词全文与文件内容；错误信息沿用现有脱敏约定。
- 删除任务不删除会话，因此审计轨迹（用户消息、Run、事件、审批）默认保留。

## 10. 待拍板的决策点

| # | 决策 | 我的建议 | 依据 |
| --- | --- | --- | --- |
| 1 | 漏跑策略 | 只补最近一次；窗口 24 小时；设置页全局开关（默认开） | §4.4：systemd/Windows 默认**不**补跑，Claude 桌面/launchd/anacron 补一次；我们选后者，因为笔记本合盖是主场景 |
| 2 | DST 策略 | 顺延到下一个有效时刻 + 重复时刻只跑一次 | §4.2：GitHub Actions + Debian cron；Vixie 的静默跳过不可接受 |
| 3 | 重叠策略 | 默认 Skip（上一轮还在跑就跳过并记录原因），**不做 Replace** | §4.6：Windows `IgnoreNew`、APScheduler、systemd、Cloud Scheduler 的默认；K8s `Replace` 会取消在跑的任务 |
| 4 | 无人值守权限粒度 | **v1 不给任务单独开权限**：任务完全沿用项目权限，UI 明确告知后果 | §6；已查证拦截粒度到整条命令行，"文件放行 + 命令行仍拦"的中间态在存储层表达不了 |
| 5 | cron 依赖 | 自实现最小解析器；golden 期望值用 croniter **离线**生成后写进测试 | §4.8；运行时不引入新依赖，sidecar 打包不受影响 |
| 6 | 触发记录 | 不引入 occurrence 表，只用任务行 + 会话历史 | §4.5 **[判断]**；需要逐次清单时再加表，语义不变 |
| 7 | 结果出口 | 先做内部事件 + 应用内状态；系统通知与 IM 后续接入 | §3.4、§7 |
| 8 | 任务与会话 | 1 个任务 = 1 个专有会话（1:1），可跳转 | §5；对齐 OpenHands"每次运行一个会话" |
| 9 | 连续失败处理 | 连续 3 次启动失败自动停用并标注 | §3.5 缺口 + §3.6 |
| 10 | 是否现在就做 IM | 不。定时任务先行；IM 复用同一出口 | §11 |
| 11 | `full_access` 下是否保留审批中断 | 降级为后续项：只有将来引入任务级全放行时才必须实现三条底线 | §6；当前粒度无法区分 `git push` 与其它 shell 命令 |

## 11. IM 连接（本次调研结论，供排序用）

**结论：飞书/Lark、Slack、Discord、Telegram、钉钉、企业微信都支持出站长连接，桌面端零公网基础设施可实现；Teams 是唯一例外（必须公网 messaging endpoint 或隧道）。**

关键约束（都有官方文档依据）：

- 飞书长连接**仅企业自建应用**、集群模式下"随机一个客户端收到事件"、最多 50 连接；消息事件去重要用 `message_id`（官方文档明确说不要依赖 `event_id`），且卡片流式更新期间用户交互会导致更新延迟。
- Slack Socket Mode 不能上架市场；最多 10 个连接、**事件被负载均衡且无顺序保证**；3 秒未 ack 会重试（`x-slack-retry-num`），成功率低于 5%/小时有被自动停用风险。
- 企业微信长连接**每个机器人只允许一个连接**，新连接会踢掉旧的；媒体 URL 约 5 分钟过期且需要 `aeskey` 解密。
- 只有 Telegram 的 `getUpdates` 在服务端**排队**，是唯一"笔记本睡眠后仍能确定性补上"的通道；其余 socket 类通道**离线期间的事件不可恢复**。
- 三项必须先设计好的东西：**每平台幂等表**、**会话绑定键**（`平台 + 租户 + chat_id + thread_key`）、**审批卡片回传**（飞书交互卡片 / Slack Block Kit / Telegram inline keyboard / Discord components）。
- 业界做法一致：**IM 只做发起、上下文与通知，重产物（PR/diff/日志）留在本产品界面**（Copilot、Claude、Cursor 都如此）。

因此 IM 的工作量不是"收发消息"，而是幂等 + 授权 + 会话映射 + 卡片审批 + 出站投递，量级明显大于定时任务；先做定时任务，同时把 §7 的出口抽象定下来，IM 接入时不需要改调度器。

## 12. 验收标准

- 到期触发一次 Run；同一时刻不会被发起两次（并发抢占只有一个赢家，有测试覆盖）。
- 应用关闭期间错过的计划：24 小时窗口内最多补跑最近一次并标记 `missed`；窗口外不补跑。
- 上一轮仍在运行时，本次触发被跳过并在任务上留下原因；不会出现同一任务两轮并发。
- 停用的任务不触发；重新启用后 `next_run_at` 按任务时区正确重算。
- 表达式非法时创建被拒绝并**指明字段**；50 年内无匹配的表达式同样被拒绝；无法求值的存量表达式会停用任务并留下原因，而不是每次 tick 重试。
- DST：春季跳变日的任务在顺延时刻触发且只触发一次；秋季回拨日同一本地时间不会触发两次（固定 tz 快照 + 注入时钟的测试）。
- 时区：任务按保存的 IANA 时区求值，`next_run_at`/`last_run_at` 以 UTC 存储；跨时区修改本机时区不改变已有任务的语义。
- 无人值守下的审批行为可见：任务列表显示"正在等你批准"（并可直接打开该任务的聊天处理审批）；"需要人介入"的投递出口随第一个真实消费者（系统通知 / IM）一并落地。
- 运行记录可见：任务卡片上的「运行记录」列出该任务聊天里最近 10 次运行的**时间 + 结果 + 失败原因**，不需要去侧栏翻历史；记录来自已有的 Run 表（按任务会话查询），**不新增逐次触发的表**。
- 编辑任务时显示它绑定的项目（只读），并说明换工作区要新建任务。
- 每个项目最多 50 个任务，删除即释放名额；超限的新建被拒绝且不会残留空聊天。
- 任务的权限完全跟随项目：新建任务不产生任何权限差异；项目是 Controlled access 时任务停在审批中断，并在任务列表可见。
- 前端：任务列表/新建/编辑/立即运行/打开会话可用，保存前能预览接下来 3 次运行时间，中英文案齐全，通过 `frontend` 测试与构建。
- 后端全量 pytest、前端 vitest/构建、`git diff --check` 全绿。

## 13. 参考

**Claude Code**：<https://code.claude.com/docs/en/scheduled-tasks>、<https://code.claude.com/docs/en/desktop-scheduled-tasks>、<https://code.claude.com/docs/en/routines>、<https://code.claude.com/docs/en/headless>、<https://code.claude.com/docs/en/permission-modes>、<https://code.claude.com/docs/en/hooks>、<https://code.claude.com/docs/en/channels>、<https://code.claude.com/docs/en/github-actions>

**Codex**：<https://help.openai.com/en/articles/10291617>、`openai/codex` 源码（`codex-rs/config/src/config_toml.rs`、`codex-rs/exec/src/cli.rs`、`codex-rs/utils/cli/src/shared_options.rs`）

**GitHub**：<https://docs.github.com/en/copilot/concepts/agents/cloud-agent/about-automations>、<https://docs.github.com/en/copilot/how-tos/use-copilot-agents/cloud-agent/create-automations>、<https://docs.github.com/en/copilot/concepts/agents/cloud-agent/risks-and-mitigations>、<https://docs.github.com/en/copilot/concepts/agents/about-github-agentic-workflows>、<https://docs.github.com/en/copilot/concepts/agents/hooks>、<https://docs.github.com/en/copilot/concepts/agents/copilot-cli/about-copilot-cli>

**其它产品**：<https://docs.devin.ai/product-guides/automations>、<https://docs.devin.ai/product-guides/scheduled-sessions>、<https://cursor.com/docs/cloud-agent>、<https://docs.openhands.dev/openhands/usage/automations/overview.md>、<https://aider.chat/docs/scripting.html>

**IM 出站长连接**：飞书 <https://open.feishu.cn/document/server-docs/event-subscription-guide/event-subscription-configure-/request-url-configuration-case>、Slack <https://docs.slack.dev/apis/events-api/using-socket-mode>、Discord `discord/discord-api-docs:developers/events/gateway.mdx`、Telegram <https://core.telegram.org/bots/api#getupdates>、企业微信 <https://developer.work.weixin.qq.com/document/path/101463>、钉钉 `open-dingtalk/dingtalk-stream-sdk-python`、Teams <https://learn.microsoft.com/azure/bot-service/bot-builder-basics>

**调度器语义**：crontab(5) 与 POSIX crontab 规范 <https://man7.org/linux/man-pages/man5/crontab.5.html>、<https://pubs.opengroup.org/onlinepubs/9699919799/utilities/crontab.html>；DST 与补跑 <https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax#onschedule>、<https://github.com/cuu508/cronsim>；systemd <https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html>、<https://www.freedesktop.org/software/systemd/man/latest/systemd.time.html>；Windows Task Scheduler <https://learn.microsoft.com/en-us/windows/win32/taskschd/taskschedulerschema-startwhenavailable-settingstype-element>、<https://learn.microsoft.com/en-us/windows/win32/taskschd/taskschedulerschema-multipleinstancespolicy-settingstype-element>；launchd <https://www.manpagez.com/man/5/launchd.plist/>；anacron <https://man7.org/linux/man-pages/man8/anacron.8.html>；APScheduler <https://apscheduler.readthedocs.io/en/3.x/userguide.html>；Airflow <https://airflow.apache.org/docs/apache-airflow/stable/core-concepts/dag-run.html>、<https://airflow.apache.org/docs/apache-airflow/stable/administration-and-deployment/scheduler.html>；Kubernetes CronJob <https://kubernetes.io/docs/concepts/workloads/controllers/cron-jobs/>；Cloud Scheduler `job.proto`（`googleapis/googleapis`）；Quartz <https://www.quartz-scheduler.org/documentation/quartz-2.3.0/tutorials/tutorial-lesson-06.html>；croniter <https://pypi.org/project/croniter/>；SQLite 冲突处理与事务 <https://sqlite.org/lang_conflict.html>、<https://sqlite.org/lang_transaction.html>；.NET `TimeProvider` <https://learn.microsoft.com/en-us/dotnet/api/system.timeprovider>

## 14. 附注：仓库现状

本文写作前已有一版后端草稿落在工作区（`backend/app/schedules.py` 新增 + `models.py`/`store.py`/`service.py` 改动），**未提交、未测试、未接 API/UI**，按"先设计"的要求已搁置。

草稿与定稿设计的差异（实现时已按 §4/§5/§10 的结论落地）：草稿缺 `timezone` 列、cron 不支持月份/星期名、horizon 是 4 年且没有保存时的 strict 校验、补跑无 24 小时窗口、**重叠没有 Skip 判断**、没有 `consecutive_failures`；`service.start(permission_preset=...)` 覆盖按 §6 的结论已移除，`store` 的 CAS 抢占保留。
