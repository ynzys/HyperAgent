# Changelog

All notable changes to HydroAgent are tracked here.

This project follows the versioning policy in [docs/VERSIONING.md](docs/VERSIONING.md).

## [Unreleased]

- 新增定时任务：在设置 → 定时任务里创建「到点自动跑一轮对话」的任务，结果落在任务自己的聊天里。**不用写 cron**：选「多久跑一次」（每天 / 每周 / 每月 / 每小时 / 每隔几分钟）+ 挑时间，界面会把它复述成人话（「每天 09:00」「周一和周三 07:30」）并预览接下来三次运行，同时始终显示将要使用的表达式；有特殊需求再切「自定义」直接写（支持 `*/15`、`9-18`、`MON-FRI` 与逗号列表，拒绝秒级、`L`/`W`/`#`/`?` 与 `@daily`）。按任务保存的 IANA 时区求值、UTC 存储。应用没运行时不会执行，下次启动只补跑最近一次（24 小时内、可在任务上关掉）；上一轮还在跑时本次跳过并写明原因；连续 3 次启动失败自动停用。任务的权限完全跟随项目，不提供任务级放行。无人值守卡在审批或运行失败时，任务列表会直接标出"正在等你批准 / 上次运行失败"并可从列表打开对应聊天；卡片上的「运行记录」直接列出这个任务聊天里最近 10 次运行的时间、结果与失败原因（复用已有 Run 表，不新增逐次记录表）。编辑任务时显示它绑定的项目（只读）。每个项目最多 50 个任务（删除即释放名额）。时区求值依赖 IANA 数据库，因此 `tzdata` 进入后端依赖、并在 sidecar 打包时显式收集（Windows 无系统 tz 数据库，缺它会让所有任务因"Unknown time zone"停用）。
- 修复定时任务在"你已经停在那个聊天界面"时看不到新运行：任务由后端调度器发起，客户端没有对应的流可订阅。现在 Runtime 增加一条**全局推送流** `GET /events`，在 Run 启动与进入终态时推送 `{kind, conversation_id, run_id, status}`；前端只用一条连接（首个订阅者打开、最后一个关闭）就能让开着的聊天与定时任务列表立即刷新，并继续对活动 Run 订阅按 Run 的流以看到流式输出。**不采用轮询**：推送更及时也更省。队列满时丢弃该客户端的事件而不阻塞 Run，重连后重新拉取；15 秒 keep-alive 注释帧防止中间层断开。
- 修复模型完成时没有可见正文的轮次在聊天区留下「空行 + 机器人图标」：持久化的工具负载、只有推理块、以及没有 `output` 步骤的传输信封都不再整行渲染，只显示机器人图标名和时间戳的空轮次彻底消失；流式过程中的「思考中」提示与带附件的用户轮次不受影响。
- 侧栏会话行新增「定时任务」标记：由任务驱动的聊天在标题右侧常驻一个小**时钟**图标，**颜色就是开关**（开着=主题色、关着=灰、等你批准或上次失败=警告色；"正在跑"不单独换色，旁边的「运行中」文字已经说了），悬停提示写明是哪个任务、下次什么时候跑、此刻什么状态；**图标本身是开关**——点一下停用、再点一下启用（提示里写明点一下会发生什么），点击不会顺带打开那条聊天；聊天已归档时置灰并给出原因。定时任务相关处（设置导航、任务卡片、会话菜单）统一改用同一个 `clock` 图标，语义由旁边的文字承担。会话操作菜单的「查看定时任务」改为**在主界面弹窗**展示：上方是这条任务的状态（下次运行、上次结果、需要介入的提示）与开关和操作（立即运行 / 运行记录 / 打开任务聊天 / 删除），下方是同一个新建/编辑表单——不再跳到设置页并高亮（那条跳转与 `<li class="focused">` 已删除）。任务状态措辞、运行记录面板与时间格式化抽成共享模块（`schedule-labels.ts`、`ScheduleRunHistory.tsx`），列表与弹窗用同一份。任务清单由侧栏一次性拉取、按 `conversation_id` 关联，编辑任务或收到运行推送后自动刷新，不新增后端字段。
- 会话操作菜单不再折行：菜单宽度改由内容撑开，此前较长的菜单项会被 110px 最小宽度压成两行。
- 项目右侧「⋯」菜单新增「新建定时任务」：不跳设置页，直接在原地弹出**同一个表单**（项目已锁定并写明"任务固定在这个项目的这个聊天里"），创建后任务立刻出现在侧栏并带时钟标记，顶部提示写清任务名；设置页与弹窗共用同一个表单组件（新建/编辑一处改动两边生效）。表单本身也压紧了一轮：频率与它对应的那个字段并排一行，词语复述与 cron 表达式并排一行，运行预览改为单行——弹窗按内容撑开、不再出现右侧滚动条（默认每天约 620px，比之前矮约 150px）。
- 设置页的「新建任务 / 编辑」也改为同一个弹窗：任务多时不再需要在列表下方找表单（编辑一条要先滚过整个列表），列表位置也不再因打开表单而跳动；新建仍可选项目，编辑仍锁定并写明绑定项目。弹窗右上角新增关闭按钮并支持 Esc（删掉原来"卡片内展开/收起"的按钮与「收起」文案）。
- 定时任务的界面逻辑收敛成一份实现：`useScheduleTaskActions`（开关 / 立即运行 / 删除，含确认与"处理中"状态）现在是这三个动作的唯一调用点，设置页卡片、任务弹窗、侧栏标记共用；`ScheduleTaskState`（状态行 + 操作行 + 运行记录）被卡片与弹窗共用；`ScheduleEnabledSwitch` 同理。此前同样的 API 调用散落三处、状态与操作行渲染两处，改一处忘一处就会出现"卡片能删而弹窗不能"这类分叉。
- 修复定时任务三处审查发现：① 到达每项目 50 条上限时创建被拒**会留下一个空聊天**——容量检查现在放在建聊天之前（事务内的检查仍是权威），原来那条测试的注释声称在防这件事、实际只数了任务数，现在改为断言聊天列表不变；② 共享的动作 hook 只有一个"处理中"槽位，两个任务并发操作会互相清掉禁用态（可能重复发起），改为按任务 id 的集合，并加了"B 完成不影响 A"的回归测试；③ 已停用任务的「下次运行」会显示成一个过去时间，现在停用状态直接写"已停用，不会自动运行"。
- 任务名与聊天标题的关系**定稿为互相独立**：创建任务时聊天按任务名命名（一眼能认出），此后改任务名不改聊天标题、改聊天标题不改任务名。此前实现的"任务改名跟随聊天标题"已移除（含其判定逻辑），并补了一条断言四个方向的测试把结论钉住；设置页保存后仍会刷新侧栏正在显示的列表，这样在设置页新建的任务聊天立刻出现在侧栏。
- 定时任务可以挂到**已有聊天**上：会话菜单新增「添加定时任务」（该聊天还没有任务时显示；有任务则显示「查看定时任务」，互斥），弹窗里该聊天锁定并注明"任务就跑在这个聊天里"；项目菜单建任务时「在哪个聊天里跑」可选新建聊天（默认）或该项目里还没有任务的现有聊天。接口 `POST /schedules` 新增可选 `conversation_id`，并校验：聊天必须存在、属于该项目、处于活跃状态（归档/项目归档则 409）、且**还没有任务**。
- 限定**一个聊天最多一个定时任务**：理由是一个聊天只有一个"运行中/等待你介入"标记、一份运行记录、一条对话上下文，挂两个任务这三样都会含混；已有任务的聊天不出现在候选列表里，存储层与接口都会拒绝（存储层是权威，接口给 409 + 明确原因）。存量数据已核对：每条任务各占一个聊天，无需迁移。原来的"每项目最多 50 条"规则保留，测试也相应改为每条任务占一个聊天（更贴近实际）。
- 跑着的时候点「立即运行」不再悄悄排队：改成**明确拒绝**（接口 409 + 按钮置灰并说明"这个任务的聊天里还有一轮在跑，等它结束再点"）。理由是这个按钮叫"立即运行"，排队会让它名不副实、还会静默多花一次模型调用；想排队就去聊天里发消息（那条路径本来就是排队语义，而且队列可见）。打开着的任务弹窗会跟着 Run 事件刷新自己显示的那条任务，所以这一轮结束后按钮会自动恢复。
- 明确并写进设计说明：到点自动那一轮撞上还没跑完的上一轮时，任务**跳过**并记原因；手动「立即运行」在跑着时被拒绝（不是排队）。
- 补齐审查留下的三个低severity项：① 弹窗有了完整的键盘行为——打开时焦点落在弹窗本身（不是它第一个按钮，避免误按 Enter 把刚填的内容关掉），Tab 在弹窗内循环、Shift+Tab 从面板回绕到最后一个控件，Esc 关闭并把焦点还给打开它的控件；这套行为抽成 `ModalShell`/`useModalFocus`，**删除/归档确认等所有弹窗一起用上了**（此前它们也都没有）。② 任务所在聊天已归档时，「打开任务聊天」不再置灰——归档聊天仍可阅读，点击会打开它并把侧栏切到「已归档」列表，让那一行真的出现在眼前。③ 操作失败的原因（如"聊天已归档"）不再被后台刷新清掉：只在下一次操作开始时清除。
- 设计说明补一句：聊天归档后任务停用，但聊天本身仍可打开（侧栏会切到已归档列表）。
- **归档的聊天不再继续跑定时任务**：归档（或项目归档、项目移除）会把它名下的定时任务自动停用——归档的语义就是"这件事先放下"，任务不该再自己跑；任务列表照旧显示这条任务并写明"聊天已归档"，开关与「立即运行」置灰，接口层同样拒绝启用与手动运行（`PATCH /schedules/{id}`、`POST /schedules/{id}/run` 返回 409），调度器还兜底跳过"聊天不可用"的任务（覆盖规则生效前写入的旧数据）。恢复聊天不会自动重新启用：要你手动打开一次，此时按恢复的那一刻重新计算下次运行时间。此外，删除聊天或删除项目会连带删除其定时任务（此前会留下指向已不存在聊天的僵尸任务）。

## [0.2.44] - 2026-09-21

- macOS 发行物完成 Apple Developer ID 签名与 notarization：`release.yml` 的 macOS 任务从受保护的 secrets 读取 Developer ID Application 证书和 App Store Connect API Key，构建时签名、公证并装订 `.app`，随后单独公证和装订磁盘映像（Tauri 对 DMG 只签名、不公证），最后校验 `.app` 与 updater 归档内的 `.app` 都带 Developer ID 签名、已装订票据并通过 Gatekeeper 评估。缺任一签名凭据时任务直接失败，不再产出未签名的 macOS 发行物。
- 新增 `frontend/src-tauri/entitlements.plist`：Runtime sidecar 由 PyInstaller `--onefile` 打包，启动时把 Python 运行时与扩展模块解压到临时目录再加载，这些解压产物不带代码签名，因此在 hardened runtime 下必须放宽 library validation，否则 sidecar 无法启动。该文件只声明这一项例外，后续只在签名构建确实失败时才增加。
- 新增 `validate` 手动发布模式：只构建、上传 artifact 并跑完全部签名与校验，不触发任何发布动作，用于在打 tag 之前验证构建链路。
- macOS 构建后新增签名 sidecar 的启动冒烟测试：hardened runtime 标志固化在代码签名中，因此在 CI 上直接拉起已签名的 sidecar 并等待 `/health`，与用户 Mac 上受到的 library validation 约束一致，避免出现「发版成功但用户后端起不来」。
- 下载页把安装帮助入口从页脚移到发行卡片上方：被 Gatekeeper 或 SmartScreen 拦截的用户不必先滚过全部版本历史才能找到放行步骤。
- macOS 安装帮助页更新为「当前发行包已完成签名与 notarization，正常安装后可直接打开」，并说明已签名并公证的包不应再出现「已损坏，无法打开」。
- 文档对齐：`docs/HydroAgent-跨平台内测发布计划.md` 标注其「macOS 暂不做 Developer ID 签名和 notarization」的描述已失效，仅保留为当时的历史决策记录。
- 版本号升级到 `0.2.44`。

## [0.2.43] - 2026-09-20

- 模型能力可以自动探测并恢复：端点公布模态列表时读取 `architecture.input_modalities`（OpenRouter）或 `input_modalities`（sensenova），未公布时回退到 provider 包的内置 profile 表；两个来源都不知道的模型保持 `未知`，不会被写成「不支持」。能力编辑器的 `Auto` 动作（`POST /model-profiles/{id}/model-capabilities/auto`）可把单个模型交回探测，并在探测知道时恢复其视觉支持；手动设定的值不会被刷新覆盖，每行标注来源（自动探测 / 手动 / 未知）。
- 视觉输入按三态声明：`支持` / `不支持` / `未知`，设置页与输入框都可修改。只有 `支持` 会把图片内联发给模型；`不支持` 与 `未知` 只发文字说明并把本轮引用交给已加载的 MCP 工具，由工具执行时读取原图。端点在同一次模型调用内把问题明确指为图片时，`支持` 会降级重试一次并记录降级原因。
- 新增请求协议探测 `POST /model-profiles/models/detect-protocol`：以空 JSON body 探测端点提供 `chat/completions` 还是 `responses`，不发起模型请求、不消耗 token；无法安全判定时报告 `undetermined` 而不是猜测。
- 新增持久化的 `run.status` 事件：服务层在写入 `running` 之后、调用 Adapter 之前记录，审批恢复时再记一次。前端据此把 `queued` / `resolving` / `resuming` 推进为 `running`，不再等首个 token；不覆盖待审批、终态或其他活动 Run，缺少该事件的服务由非空助手增量兜底推进。该事件走标准 SSE sequence，支持断线回放与 event-log 查询，不进入正文、不算工具副作用。
- 修复挂载目录（`/skills/`、`/conversation_history/`）的 `grep` / `agrep` 在输出解析或解码异常时伪装成「无匹配」或直接中止 Run：现在返回明确的搜索失败结果并记录异常堆栈，审批中断与取消等控制流异常仍原样传播。
- 修复新会话输入第一个字后网页能力被自动关闭：会话读路径回落到配置的默认值，写路径却从空状态播种，于是首次输入就丢掉了 `webCapabilityDefaults`，Web 搜索对每个新会话都被静默关掉。
- 修复 MCP 服务器在配置未改动时丢失已发现的工具目录：表单、JSON 编辑器和文档导入三条保存路径无条件删除 discovery 记录，导致打开服务器点保存后目录消失、必须手动刷新。现在四条保存路径统一按配置指纹判断，只有配置真的变化才作废；改动配置仍会作废，删除服务器仍会清除记录。
- 修复上游 provider 包尚未收录的模型名（例如中转端点上的 `gpt-5.6-*`）在内置 profile 表查询中返回 `None` 时，视觉能力停留在 `未知`：这是预期行为（两个来源都不知道即未知），相关测试改为断言表内长期存在的模型名，不再测试已安装依赖的内容。
- 文档对齐：修正设计说明中「预览区识图门控依赖 MCP 目录」的过时描述（现在只读模型的视觉状态）；在实现与持久化边界中记录图片附件/视觉输入链路与 `run.status`；API 清单补上 `detect-protocol` 路由、补全 SSE kind 列表并更新复核日期。
- 版本号升级到 `0.2.43`。

## [0.2.42] - 2026-09-19

- 新增 macOS 和 Windows 安装帮助页，并从下载页提供入口。
- 补充 macOS 首次启动拦截、未签名内测包处理，以及 Windows 浏览器“保留/删除”和 SmartScreen 处理说明。
- 修复 Anthropic 标准流混入 `context_management` 字典时的兼容问题，避免 Claude 中转端点因 `model_dump()` 类型不匹配运行失败。
- 版本号升级到 `0.2.42`。

## [0.2.41] - 2026-09-18

- 修复会话内消息越多、每次更新越慢的问题：`ChatMarkdown`、`MessageView`、`RunTimeline` 加 `memo`，并让传入的回调保持稳定身份（App 的引用/图片回调、工作台按消息 id 缓存的编辑回调、`RunTimeline` 的 `onOpenPath`），父级每次渲染不再重新解析全部 markdown。真机同口径实测：10/50/150 条助手消息时最坏长任务由 163/494/923ms 降到 0/117/162ms；切主题的全应用重绘由 286/728/1439/3135ms 降到 96/226/420/633ms。
- 安装包与卸载程序改用应用图标：为 NSIS 配置 `installerIcon` / `uninstallerIcon`。此前未配置时回退到 NSIS 默认图标，setup.exe、安装向导与卸载程序的图标与应用图标（青绿渐变圆角 H 标记）不一致。
- 版本号升级到 `0.2.41`。

## [0.2.40] - 2026-09-18

- 助手正文按 GFM 渲染：标题、列表、表格和围栏代码块（带语言标签与复制），用户消息保持纯文本气泡。
- 一轮成为 `用户 → 推理行 → 工具行* → 正文` 的时间线，取代原先的独立事件日志视图：工具行显示状态、耗时、路径与错误，行本身可收展，文件类工具带有界结果卡片（4000 字符 / 40 行 / 读取预览 12 行，超出标注 `truncated`）。
- 推理以可折叠的「已思考」行披露，并与助手正文彻底分流：openai 兼容端点由 SSE 旁路恢复被客户端丢弃的字段，anthropic 与 gemini 走内容块兜底；推理不进入助手正文。
- 长回复流式渲染只重解析不稳定的尾部（冻结已完成的块），避免每次增量都重绘整篇。
- 滚动保持阅读位置：视口上方内容长高不再把阅读位置往下拖，底部悬浮按钮可一键回到最新并恢复跟随，点开某行时该行停在指针下。
- 新增「对话显示」偏好（设置 → 外观）：标准模式跟随运行中的任务自动展开过程，紧凑模式保持收起。
- 工具改过文件后，预览区自行重读文件树与已打开的文件标签，不覆盖未保存的编辑，也不折叠已展开的目录。
- 新会话默认启用网页搜索，可在设置 → 网页访问 →「新会话默认」按能力开关。
- 去掉侧栏品牌行多余的「本地」标记。
- 五轮审查的修正：列表与缩进围栏的流式渲染与定稿一致、推理先于其后的正文发布、工具卡片内容按参数摘要同等规则脱敏、过程行与行折叠头统一字号。
- 不再把普通的斜杠分隔文本当作文件或目录链接：只有 URL、显式 markdown/代码引用、已知后缀、以斜杠结尾的目录和锚定的文件系统路径保持可点击。
- 更换默认应用/快捷方式图标为青绿渐变圆角 H 标记，并从侧栏标题去掉 H，使该行只保留文字。
- 版本号升级到 `0.2.40`。

## [0.2.39] - 2026-09-16

- 修复 Windows 升级时偶发安装器提示 app.exe 尚未退出的问题：启动安装器前先停止 Runtime sidecar，并短暂等待继承的进程句柄释放。
- 退出前等待仅应用于 Windows；macOS 直接替换应用包，不引入额外延迟。
- 版本号升级到 `0.2.39`。

## [0.2.38] - 2026-09-16

- Recover Stop and the event log when a Run cancellation hangs: cancellation is recorded before joining the worker, adapter close times out, the frontend clears a stuck stopping state, ends a stalled SSE stream, and settles the thinking placeholder when approval is required.
- Preview and save GBK/GB18030/UTF-16 text files in their original encoding instead of failing on the previous UTF-8-only resource APIs.
- Keep download-page platform badges from overflowing long labels such as UPDATER.
- Fill the updater manifest `notes` from the CHANGELOG section of the released version.
- Bump release version to `0.2.38`.

## [0.2.37] - 2026-09-16

- Publish the first signed update on the HydroAgent updater channel so 0.2.36 installations can upgrade in-app.
- Bump release version to `0.2.37`.

## [0.2.36] - 2026-09-16

- Rename the shipped product identity from HyperAgent to HydroAgent. The app identifier, data directory, environment variables, request-token header, sidecar, updater URL, and OSS prefix are now defined in product.config.json. Existing local .hyperagent profiles are adopted into .hydroagent on first launch. GitHub updater variables now point at the hydroagent OSS prefix. The GitHub repository is now ynzys/HydroAgent; the old HyperAgent URL redirects.
- Show Hydro Desktop only in the sidebar brand; the window title, installer, download artifacts, and updater stay HydroAgent.
- Clear stale Tauri debug caches after a checkout folder rename so local start/stop scripts stay on this repo.
- Bump release version to `0.2.36`.

## [0.2.35] - 2026-09-14

- Add explicit `@agent` delegation: in delegate mode the composer completes `@` mentions from the selected Agents, and the mentioned specialist is frozen on the Run so the coordinator must hand the request to it.
- Reject an explicit Agent outside delegate mode, when it is not selected for the Run, or when it changes after a Run is already queued.
- Fix a data-loss bug where terminal Runs compacted after the retention window had their assistant text deleted instead of merged, so reopening an old conversation showed only the tool log; adjacent assistant deltas now merge into one `assistant.segment` event that keeps its original position among the tool events.
- Publish `RESOLVING` for a queued Run before its worker is scheduled, so an enqueue response no longer reports an already-launched Run as queued.
- Prewarm the runtime dependency stack during backend startup instead of on the first Run.
- Accept and label `assistant.segment` frames in the Run timeline so compacted Runs stop rendering as an unknown event.
- Fix a stale `api.test.ts` assertion that expected the error code where the API surfaces the detail text.
- Bump release version to `0.2.35`.

## [0.2.34] - 2026-09-11

- Add an Agents setting for Deep Agents' default `general-purpose` worker, off by default, so ordinary chats work themselves and delegate mode only calls checked specialists.
- Persist that setting in Foundation schema 13 so installed runtimes can open databases already migrated by development builds.
- Unify the 28x16 toggle geometry so thumbs stay inside the track, and place the Agents refresh icon like Skills.
- Fix the AgentSettings catalog fixture so release typecheck includes `catalog_hash`.
- Bump release version to `0.2.34`.

## [0.2.33] - 2026-09-11

- Require Agent manifest v2 and freeze multiple delegated Agent Profiles in one Run.
- Compact the Composer Agent picker to name plus a direct-run radio and multi-select delegate checkboxes.
- Add the `hydroagent-agent-authoring` Skill for writing, installing, and selecting Agents.
- Fix Agent install errors, frontmatter diagnostics, resource labels, replacement confirmation, and delegated context/tool isolation.
- Align Agent resource-model and M5 documentation with the current direct/delegate contract.
- Bump release version to `0.2.33`.

## [0.2.32] - 2026-09-05

- Replace the redundant built-in `research-analyst` Agent with the richer `industry-intelligence` profile and merge the shared evidence-handling guidance.
- Align Agent runtime permissions, tool labels, tests, and M5 documentation.
- Bump release version to `0.2.32`.

## [0.2.31] - 2026-09-03

- Speed up normal desktop development startup by skipping the existing Runtime Sidecar build; allow an explicit `-RebuildSidecar` build when packaging needs to be refreshed.
- Make local macOS releases generate and validate both the DMG installer and the signed updater archive.
- Omit a macOS DMG card when a retained release has no version-matching installer, instead of linking its updater release to a newer DMG.
- Mark mutable updater and download-page objects as `no-cache` in the OSS resynchronization workflow.
- Bump release version to `0.2.31`.

## [0.2.30] - 2026-09-02

- Fix the macOS preview webview offset below the title bar.
- Align the documentation and progress notes to v0.2.29.
- Bump release version to `0.2.30`.

## [0.2.29] - 2026-09-02

- Bundle the built-in `research-analyst` Agent into the runtime sidecar (`--add-data` in `build-sidecar.py`); the packaged app previously reported zero built-in Agents.
- Upload `latest.json` and `download.html` with `Cache-Control: no-cache` so the CDN serves a fresh updater manifest, avoiding a stale manifest that hides the latest release.
- Bump release version to `0.2.29`.

## [0.2.28] - 2026-09-02

- Add the Agent Profile (M5) feature: a built-in `research-analyst` Agent (`AGENT.md`-defined, declares `builtin:web-access`), an `AgentManager` catalog with distribution/global/project scopes, an AgentSettings UI, and a Composer agent selector + mode, wired to `deepagents`.
- Add the macOS dmg release flow: bundle a `.dmg` manual installer alongside the updater `.app.tar.gz`, publish both on the retained download page, and require both in release verification.
- Auto-build the Runtime sidecar binary in `start-all.ps1` when it is missing or newer than the backend sources, using the project `backend\.venv`; this fixes `tauri dev` failing on a missing `externalBin` sidecar after the binaries were untracked.
- Fix macOS `tauri://localhost` CORS origin, webview link navigation, and loopback MCP proxy bypass.
- Bump release version to `0.2.28`.

## [0.2.27] - 2026-09-01

- Close the first automatic-upgrade phase with signed updater manifests, retained-release download pages, background download and recovery, persistent version-bound installation, Runtime shutdown before Windows installation, and automatic installation on application close.
- Document that public Windows `-setup.exe` downloads and updater-launched temporary `-install` executables belong to separate paths and may use different filenames.

## [0.2.26] - 2026-09-01

- Stop the Runtime sidecar in Tauri updater's Windows pre-exit hook before launching the temporary installer.

## [0.2.25] - 2026-09-01

- Label each Windows download as MSI or NSIS EXE, including retained releases that use a different installer format.

## [0.2.24] - 2026-09-01

- Build and publish only the signed Windows NSIS installer, and preserve it as the updater artifact when MSI output is also available.

## [0.2.23] - 2026-09-01

- Pass each retained updater manifest with its own command-line flag when generating the three-version download page.

## [0.2.22] - 2026-09-01

- Defer automatic update checks until the desktop UI is idle, so startup rendering and workspace loading always take priority.
- List installers for the three retained OSS releases on the download page instead of only the current release.

## [0.2.21] - 2026-09-01

- Keep the downloaded-update prompt inside Settings → Updates, with an explicit restart action and an automatic installation attempt when the application closes.

## [0.2.20] - 2026-08-31

- Persist downloaded updates with validated metadata so completed downloads survive app and page restarts, and only install when the staged version still matches the update source.
- Persist active download progress from the application root so leaving Updates does not discard the latest progress.
- Cache Cargo and pip dependencies in the release matrix, remove the redundant Rust pre-check, and validate the Tauri JSON configuration before release configuration injection.

## [0.2.19] - 2026-08-31

- Correct the release configuration JSON so all platform builds can prepare the updater configuration.

## [0.2.18] - 2026-08-31

- Persist the downloaded-update-ready state so reaching 100% reliably transitions to installation and survives leaving and returning to Updates.

## [0.2.17] - 2026-08-31

- Add consistent spacing between the update actions while reusing the shared primary button styles.

## [0.2.16] - 2026-08-31

- Install optional npm dependencies directly from the lockfile during release builds without re-resolving the Tauri plugin dependency tree.

## [0.2.15] - 2026-08-31

- Use per-machine NSIS installation to keep Windows upgrade shortcuts on the same desktop scope as the MSI installer.

## [0.2.14] - 2026-08-31

- Restore the Intel macOS Tauri CLI native binding during release builds when npm omits the optional dependency.

## [0.2.13] - 2026-08-31

- Persist download progress so returning to the Updates page restores the last known progress instead of resetting the display.
- Clear stale installing state when the application is already up to date, keeping update controls usable.
- Surface errors when installing a downloaded update from the global restart prompt.
- Use themed Updates controls and publish a branded installer download page.

## [0.2.12] - 2026-08-31

- Split the update flow into a background download (with a live progress bar and a completion event) and a separate install step, so a download keeps running after leaving the Updates page and finishes installation even from elsewhere.
- Show a global "restart to finish" prompt when an update has finished downloading, and relaunch on confirm.
- Persist the installing state across leaving the page and surface download progress; an interrupted install can be retried.
- Validate the update source URL format when saving.
- Check Rust compiles for each release platform before the long Tauri build, so platform-specific compilation errors fail fast.

## [0.2.11] - 2026-08-31

- Open the installer download page via the external URL handler and style it as a theme link, instead of a Tauri-blocked `<a target="_blank">`.
- Persist the installing state so leaving and returning to the Updates settings page shows the in-progress install instead of resetting to a fresh check while the background download continues.

## [0.2.10] - 2026-08-31

- Default the update source URL to the Aliyun OSS mirror so new installs check for updates out of the box; the Updates settings page shows the default URL and still allows changing it.
- Terminate the full Runtime sidecar process tree when the desktop app exits, fixing an orphaned `hydroagent-runtime.exe` left behind by the PyInstaller onefile bootloader after quitting.

## [0.2.9] - 2026-08-30

- Upgrade GitHub Actions to their Node 24 based major versions to clear the Node.js 20 runtime deprecation warning.
- Provide a checked-in updater plugin configuration so local `tauri dev` launches succeed without a release-injected config.
- Fix the publish job so GitHub Releases publish automatically: restrict uploaded assets to uniquely named installers, signatures and manifests, and force a non-draft release (previously multi-platform duplicate files made the upload fail and left releases in Draft).

## [0.2.8] - 2026-08-30

- Make the update source URL configurable at runtime in the Updates settings page instead of embedding it at build time, so the update host or domain can change without a new release.
- Generate an installer download index page (`download.html`) on every release, publish it alongside the updater manifest, and link it from the Updates settings page for manual downloads.
- Show the current application version in the Updates settings page.
- Publish release artifacts (updater manifest, installers, download page) to the Aliyun OSS update source under the `hydroagent/` prefix.

## [0.2.7] - 2026-08-30

- Check for signed updates automatically at desktop startup and when the Updates settings page opens, and show a settings navigation indicator when an update is available.
- Release 0.2.7 as the end-to-end verification patch for the signed auto-update pipeline from 0.2.6.
- Keep the release workflow and version metadata aligned for the 0.2.7 patch release.

## [0.2.6] - 2026-08-30

- Check out the repository in the publish job so updater-manifest generation can load its source script.
- Keep the release workflow and version metadata aligned for the 0.2.6 patch release.

## [0.2.5] - 2026-08-30

- Replace the retired GitHub Actions `macos-13` Intel runner with the supported `macos-15-intel` label.
- Keep the cross-platform release matrix and version metadata aligned for the 0.2.5 patch release.

## [0.2.4] - 2026-08-29

- Generate the Tauri updater manifest during the publish job instead of expecting it from platform builds.
- Normalize the macOS updater artifact name to avoid collisions and keep the release upload stable.
- Keep the release workflow and version metadata aligned for the 0.2.4 patch release.

## [0.2.3] - 2026-08-29

- Fix GitHub Actions updater-manifest discovery so macOS release jobs do not fail on the verification step.
- Keep the release workflow and version metadata aligned for the 0.2.3 patch release.

## [0.2.2] - 2026-08-29

- Add a cross-platform local release entrypoint for Tauri bundling and keep the Windows wrapper as a thin launcher.
- Sync release metadata and documentation with the 0.2.2 patch release.
- Keep signing and automatic updates deferred.

## [0.2.1] - 2026-08-20

- Unify UI typography, control heights, corner-radius levels, switch states, field widths, and interaction feedback across chat, sidebar, Settings, Skills, MCP, and preview surfaces.
- Localize the workspace `Local` mode label and keep the Web Access provider configuration aligned with the current DuckDuckGo/Tavily implementation.
- Align the current implementation snapshot, capability roadmap, product design notes, README, and version metadata with the shipped M2/M3/M4 capabilities and UI baseline.
- Normalize built-in Web tool names for strict OpenAI-compatible endpoints and preserve the original names in runtime events and approvals.
- Run stdio MCP servers with the selected project as their native working directory.
- Add the cross-platform beta release foundation: packaged Runtime sidecar entrypoint, Tauri bundle/updater integration, migration backups, and release CI contracts.
- UI implementation reference: `1ba6c0db`.

## [0.2.0] - 2026-08-18

- Replace the retired chat-only and project-only permission presets with Controlled access and Full access. Controlled access keeps every native tool action, command, task, and MCP call behind approval; Full access permits them directly.
- Run project agents through the local shell backend so approved commands and subagent tasks work consistently, while retaining durable approval records and project-scoped filesystem behavior.
- Make persisted Run permission summaries match the normalized runtime policy, redact common Header credentials in approval command details, and keep internal conversation-history archives out of normal workspace discovery.
- Improve approval and navigation ergonomics: scroll new approval cards into view, position sidebar menus within the viewport, and retain the current project-root guidance for native tools.

## [0.1.7] - 2026-08-15

- Complete the M3 MCP integration foundation: scoped server management, standard JSON import, stdio/SSE/Streamable HTTP transports, trusted Run-time loading, approval, cancellation cleanup, and Timeline provenance.
- Add first-class image attachments and declared model vision input, including paste/upload, right-rail preview and recognition, safe model-format fallback, and bounded local attachment storage.
- Revalidate attachment images before display and clearly surface unavailable local attachment data instead of showing stale cached thumbnails.

## [0.1.6] - 2026-08-13

- Complete the M2 Skill extension mechanism: discover, install, edit, refresh, delete, and run standard directory-based Skills.
- Add Global/Project Skill scope management in Settings and explicit scoped Skill selection in the composer.
- Load Skills from live installation directories, record `skill_sources.v1` audits and `skill.loaded` events, and remove per-Run Skill snapshot I/O.
- Harden Skill installation and discovery against Git credentials, `.git` metadata, Windows junctions, stale project responses, and concurrent replacement.
- Record the ten-dimension M2 review and align the roadmap to M3 web research.

## [0.1.5] - 2026-08-11

- Align the current side-effect Run event taxonomy between backend persistence and frontend display rules.
- Clarify that public Run permission summaries come from the dedicated per-Run permission policy snapshot.
- Add API contract coverage for reserved capability snapshot events and divergent internal capability metadata.

## [0.1.4] - 2026-08-11

- Stabilize Run/Event/Approval public contracts ahead of the foundation review.
- Add side-effect event counting so ordinary chats stay lightweight while tool and approval runs keep durable event logs.
- Preserve a lightweight Run-active indicator for ordinary chat without showing a full event timeline.

## [0.1.3] - 2026-08-10

- Complete the second-priority hardening pass for the desktop runtime foundation.
- Stabilize Windows desktop startup/shutdown scripts, runtime health diagnostics, log/data-root reporting, and Tauri smoke coverage.
- Keep this release scoped to foundation hardening without changing user-facing business flows.

## [0.1.2] - 2026-08-09

- Add provider-native model discovery refresh for OpenAI-compatible, Anthropic, and Gemini profiles.
- Keep Anthropic model discovery protocol-clean: use `{base_url}/v1/models` and prompt manual entry when compatible gateways do not expose a model list.
- Preserve the existing Settings model-list behavior for provider-native profiles, including manual add/remove and cached discovered models.

## [0.1.1] - 2026-08-08

- Add native Anthropic and Gemini provider endpoint support, including custom base URLs and runtime-controlled routing.
- Unify model construction through LangChain `init_chat_model` while preserving OpenAI-compatible chat-completions and Responses modes.
- Align saved provider-native model configuration and migrations with the existing model catalog behavior.

## [0.1.0] - 2026-08-08

- Establish the first stable HydroAgent baseline as `0.1.0`.
- Align release tagging around the annotated Git tag `v0.1.0`.
- Treat this release as the starting point for future patch and minor version increments.
