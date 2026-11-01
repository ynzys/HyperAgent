# 多用户 Web 版内存与退出生命周期检查

检查日期：2026-11-01（Asia/Shanghai）。基准提交：`09af0157f0e67ee1aa071410ce3c758083ef14b2`，检查对象包含工作区已有的未提交修改。

## 结论

修复状态：9 项均已实施代码修复并完成本机可执行的复验；Linux systemd 需在目标 Linux 环境验证。详细修复方案、测试结果和边界见文末。

发现 9 项需要处理的资源生命周期或内存容量问题。其中退出后仍有 Run/IM 转发任务、附件锁表持续增长、上下文缓存无上限、前端关闭预览标签后保留内容、卸载后迟到响应重新打开 SSE，已通过隔离探针复现。正常 SSE 断开路径在本次检查中能释放请求任务。

需要区分三个层面：

- 进程确实终止后，操作系统会回收该进程的地址空间；Python/JS 对象未逐个执行析构不代表退出后仍占用这些内存。
- 仍运行的子进程、未停止的线程、阻碍停机的长连接，以及常驻进程中的无上限引用，才是此次重点。
- 停止 Vite 不等于关闭浏览器。已加载页面仍可持有 JS 堆、预览 iframe 和 DOM；关闭标签或卸载组件才会释放对应页面资源。发布器独立常驻是明确设计，不能直接算作泄漏。

最初检查阶段未修改生产代码。随后按用户授权完成以下 9 项修复，详见文末“修复与复验”。用户原有服务未停止或重启；验证使用隔离数据与独立进程。

## 发现与优先级

### F1 · P1 · 退出没有统一停止 Run，数据库关闭后仍被后台任务重新打开【已复现】

位置：`backend/app/main.py:691`、`backend/app/service.py:984`、`backend/app/service.py:1105`、`backend/app/im/gateway.py:360`、`backend/app/im/gateway.py:371`。

`lifespan` 的 finally 关闭 MCP、IM 收发 worker 和 scheduler，但没有停止 `RuntimeService._tasks`，没有设置所有 `_cancel_events`，也没有调用适配器的 `cancel_run`；IM 的 `stop_delivery_worker` 只停止 delivery worker，不停止 `_relay_tasks`。

隔离真实 Web lifespan，启动一个阻塞 Run 并挂接 IM relay 后退出，得到：

| 检查项 | 退出后的实测值 |
|---|---:|
| 未结束的 Run task | 1 |
| 未结束的 IM relay task | 1 |
| Run cancel signal | false |
| adapter.cancel_run 调用次数 | 0 |
| 刚退出时 Foundation 连接数 | 0 |
| 再等待 0.6 秒后的连接数 | 1 |

`Store.conn` 允许关闭后重建连接，因此未结束的 relay 再次查询运行状态会重新建立 SQLite 连接。真实 Uvicorn 的 serve 返回后也仍观测到一个 Run task；Python 事件循环最终清场不等同于应用主动、有序地完成了取消。

此外，`main.py:694` 先释放 Web 单进程锁，`:696` 先关闭 identity 库，之后才停止调度器和账户清理任务，存在关闭期间旧 worker 使用已关闭数据库、另一实例过早进入同一数据目录的窗口。

适配器运行模型采用 `asyncio.to_thread`（`runtime.py:5161`）；取消 asyncio 包装 task 无法终止已执行的同步线程。`runtime.py:5256` 目前只标记 consumer detached、取消 worker 包装 task。正常取消请求另有 transport interrupt，但退出路径未调用它，长时间网络调用或工具操作可能继续保留请求、模型、消息和工具对象。

建议：增加服务 draining 状态阻止新任务及 done callback 启动排队 Run；先停止 scheduler/账户清理/IM ingress，再设置取消信号、中断所有 transport、有界等待 Run 和 relay；最后关闭 MCP、数据库并释放进程锁。每个清理阶段应独立容错，避免一个 stop 异常跳过后续阶段。

### F2 · P1 · Linux 只杀主进程，异常停止可能遗留 MCP/工具子进程【代码确认，未做 Linux 实机复现】

位置：`deploy/linux/systemd/hydroagent-web.service:14`。

服务为保留独立发布器而设置 `KillMode=process`。这对所有服务子进程生效，不只对发布器生效。若运行时退出前未完成 MCP session 清理，或者被超时强杀/OOM/异常终止，systemd 不会兜底清理 MCP、shell、扫描器等其它子进程；重复重启可能叠加存活进程及其内存。

建议把发布器作为独立 systemd unit 或单独监督的服务运行；Web runtime 的 cgroup 使用正常的全组清理策略。不要仅改成 control-group 而破坏既有发布站点常驻语义。

### F3 · P1 · Windows Web 启动失败没有完整回滚【代码确认】

位置：`scripts/start-web.ps1:74`、`:77`、`:81`、`:87`、`:91`。

后端就绪后才解析 Node；Node 缺失、Vite 的 Start-Process 抛错等路径没有统一 finally/catch 回滚，后端会继续运行。已有的健康检查失败/Vite 提前退出分支仅 `Stop-Process $backend.Id`，没有停止整棵 Python redirector/reloader/worker 进程树。PID 文件又是在两个服务成功后才写入，失败后缺乏完整的跟踪信息。

这类残留表现为脚本报错或终端关闭了，内存仍被独立 Python/Node/工具进程使用。当前 `stop-web.ps1` 比启动失败分支完整，会捕获并停止可信进程树，但不能代替启动事务的回滚。

建议先验证解释器、Node、Vite、端口；按启动顺序记录资源；失败时按逆序关闭整棵受管理进程树；使用 Job Object 或可核验的进程注册信息兜底。

### F4 · P2 · SSE 停机没有明确的等待上限【有界观察复现 + 配置确认】

位置：`backend/app/web_auth.py:3428`、`deploy/linux/bin/hydroagent-web:23`、`scripts/start-web.ps1:69`。

Run SSE 可以一直等待尚未结束的 Run。Uvicorn 默认先等待连接/ASGI task 再进入应用 lifespan 的 shutdown，两个启动入口都没有配置 `--timeout-graceful-shutdown`。仅在 lifespan 的 finally 关闭流无法解决先等待流结束的顺序问题。

真实 Uvicorn + 真实认证 Run SSE 的隔离观察：保持连接并设置 `server.should_exit=True`，2 秒后 serve 仍未结束，Foundation 仍有 4 个连接；配置中的 graceful timeout 为 None。之后由探针主动中断连接进行清理。本次只证明“未在观察窗口内退出”，不把 2 秒观察宣称为无限挂起实测。

建议配置停机时限、在进入连接 drain 前设置 shutdown 标记，并使 SSE 检查该标记后结束。退出超时还需处理 F1 中同步线程和工具进程。

### F5 · P2 · 全局上下文缓存没有容量/空闲淘汰【已复现】

位置：`backend/app/runtime.py:3643`、`:4116`、`:4150`。

`_effective_context_cache` 按 thread_id 强引用消息对象及文本；正常 Run 完成、浏览器断开、用户退出登录均不会淘汰。已有删除会话/手动压缩清理部分条目的路径，但长期保留的会话仍使共享进程缓存随用户数、访问过的会话数增长，没有 LRU、字节预算或 TTL。

用实际 `_cache_appended_effective_context` 写入 120 个不同会话、每个 32 KiB prompt 和 32 KiB response：GC 后仍有 120 项、7,865,060 个文本字符，tracemalloc 保留约 7.74 MiB。调用退出流程使用的 MCP 清理函数后仍为 120 项。

这是常驻缓存无容量约束，不意味着整个 Python 进程结束后这些对象仍存在。

建议全局及单账户双重字节预算，配合空闲 TTL/LRU；淘汰重建型 token 估算数据，而非持久历史。测试正常完成、取消、删除、归档、大量用户切换后的缓存回落。

### F6 · P2 · 附件提取锁表只增加不删除【已复现】

位置：`backend/app/attachments/service.py:178`、`:258`、`:389`、`:541`。

文本、转写、视频理解的锁表以 attachment_id、内容/模型指纹、时间范围等为 key。操作结束只释放 Lock，没有从字典移除条目；删除附件/会话也没有清理这些锁。修改模型参数或视频区间还能为同一附件增加不同 key。

对 10,000 个不同附件执行真实文本/音频入口并让其正常返回，再执行 GC，文本锁 10,000 个、转写锁 10,000 个，额外保留 2,871,862 字节（约 2.74 MiB）。探针使用不支持的媒体快速返回，避免真实提取、模型调用与数据库写入；缺陷在格式校验前的锁注册阶段即可重现。视频锁使用同类代码，未单独动态复现。

建议采用带使用者计数的 keyed lock pool，最后一个持有者/等待者离开后移除，不能简单在 finally pop，否则可能让等待旧锁的线程与新锁持有者并发执行。

次要同类项目：`RuntimeService._locks/_lifecycle_locks`、adapter `_thread_locks`、Skills/Agents `_mutation_locks` 也需要容量与合法 key 校验审查；部分只有永久删除时释放，不能直接把所有保留都认定为泄漏。

### F7 · P2 · 关闭预览文件标签后，内容仍被 React 状态强引用【真实 Chromium 已复现】

位置：`frontend/src/preview/PreviewRail.tsx:285`、`:547`。

`closeTab` 清理 tabs、webDrafts、frameKeys、zoom 等状态，但未清理 `contents[tab.path]`。工作区数量限制为 12，单工作区的已关闭文件内容却没有个数/总字节上限；持续打开不同文件能不断增加内存。

在独立 Web-mode 页面挂载真实 PreviewRail，仅 mock 文件响应，顺序打开关闭 40 个 16 KiB 文本文件：

| 阶段 | 标签数 | 缓存文件数 | 缓存文本字符 | 强制 GC 后 JS used heap |
|---|---:|---:|---:|---:|
| 初始 | 0 | 0 | 0 | 15,729,024 B |
| 全部关闭 | 0 | 40 | 655,870 | 17,931,308 B |
| 整个组件卸载 | — | — | — | 16,505,816 B |

React 状态的引用是主要证据；堆差值含开发版 React、DOM、浏览器开销，不能全部算作文件缓存体积。组件卸载后下降说明这些内容并非关闭整个浏览器后仍永久保留。

另需注意 `PreviewRail.tsx:803` 为缓存工作区中的所有打开标签保留组件；`ResourceContentView.tsx:238` 的 Web fallback iframe 通过隐藏而非卸载处理非活动页，已打开网页的脚本/定时器可能继续运行。应明确预览页/标签数量及 inactive iframe 的保活策略。

建议关闭文件时释放干净内容，或采用有字节上限的 LRU；脏编辑缓冲需遵守现有确认语义，不可直接丢弃。

### F8 · P2 · Shell 输出先全量读入再截断，存在瞬时 OOM 风险【代码确认，非持续泄漏】

位置：`backend/app/runtime.py:2227`。

策略 shell backend 使用临时文件避免管道 EOF 被 GUI 子进程占住，但在进程结束后调用无 size 的 `output_file.read()`，完整解码后才与 `_max_output_bytes` 比较。输出很大时会同时保留 bytes、解码字符串、截断结果等临时对象；多用户并发工具调用会叠加内存峰值。超时分支只杀 shell 自身，子进程监督也需要结合 F2/F3 改善。

建议有限读取 `limit+1` 字节并增量解码，执行期控制输出文件体积，补充可控大输出和取消后子进程清理测试。

### F9 · P2 · 迟到的发送响应可在组件卸载后重新打开 SSE【真实 hook + 延迟响应探针已复现】

位置：`frontend/src/useRunLifecycle.ts:279`、`:282`、`:380`。

卸载时仅清理当时已经存在的 activeStreams/activeWebPollTimers。`send` 在 `await api.send(...)` 返回后没有检查 disposedRef，仍会调用 watchRun；watchRun 本身也没有 disposed 检查，因此清理之后又注册新的 EventSource。finishRun 在 await conversation/refreshConversationList 后递归 watchRun 的路径也需要同样的保护。

在 Web 模式下挂载真实 useRunLifecycle，开始一个 deferred send，先卸载组件，再让 send 返回 running Run：实测 api.events 被调用 1 次，返回 stream.close 的调用次数为 0。此探针 mock 了请求与 stream，验证的是实际 hook 的资源注册顺序，不把 mock stream 当成真实网络长连接存活时间的测量。

新连接会保留回调闭包及引用，直至服务端拒绝、连接终止或整个页面被关闭等后续事件发生；不应宣称它在所有退出登录场景中都无限存活。卸载后 poll 即使因 disposed 而不继续执行，也不能替代 SSE 关闭。

建议所有 await 返回后的资源注册/递归 watch 都检查本次挂载的 generation/disposed 状态，对 in-flight 请求使用 AbortController，保证清理后不再新增连接。补充 send/finishRun 在卸载前后不同完成顺序的回归测试。

## 已检查的正常清理路径

- 正常认证 Run SSE：连续连接/读取/断开 20 次后，Uvicorn request task 数为 0；服务端 source 的 finally 会取消并等待 next_event，再关闭 iterator。
- 应用事件队列：慢订阅者队列实测最多 256 项，1,000 次订阅/退订后 subscriber 集合归零；需另做连接总数限制，单队列有界不代表任意连接数下总内存有界。
- 前端 useRunLifecycle 的卸载清理会关闭已记录的 SSE stream、clearTimeout 并清空 active stream/timer map；F9 是清理后才创建资源的例外。常见窗口/文档事件、ResizeObserver、requestAnimationFrame 的 cleanup 路径已抽查；短暂的复制提示 timeout 不作为严重泄漏。
- runtime-events/im-events 采用最后一个订阅者退出时关闭共享 EventSource 的方式。退出登录会切走并卸载工作区；未发现全局 store 永久保存整份退出用户聊天内容的直接证据。
- 标准模型 HTTP transport、Web access/research ToolBundle、MCP AsyncExitStack 有正常 close 路径；主要问题是 shutdown 是否能及时到达它们，以及 close 超时后缺少更强兜底。MCP 空闲回收目前由后续 mcp_toolset 调用触发，没有独立定时回收，因此无人继续调用时不能保证严格按空闲 30 分钟关闭。
- Web 身份状态主要存 SQLite，不是把所有 session 永久放入 Python dict；限流器 key 上限为 10,000。Argon2 每个并发校验约 64 MiB 是容量规划项目，不据单次高占用判定泄漏。
- 附件文件上传按块落盘，并在 finally 关闭 UploadFile/清理临时文件；预览文本限制为 2 MiB，普通文件/blob 使用 FileResponse。并发上传、图像解码、长会话全量读取和事件重放仍有峰值预算问题。
- 独立 publisher 明确有跨宿主退出存活语义；需要独立进程监控，不能通过“后端退出后仍有 publisher”单独判定错误。

## 测试与证据

所有后端命令均使用工程 `.venv`：

```powershell
backend\.venv\Scripts\python.exe output\memory-audit-2026-11-01\backend_probe.py
backend\.venv\Scripts\python.exe output\memory-audit-2026-11-01\shutdown_probe.py
```

探针会创建隔离的临时 Web data/project 根，关闭发布器启动/杀毒数据库更新/依赖预热的外部副作用，用确定性的阻塞适配器替代真实模型调用。任务/连接生命周期及数据库使用真实实现。不会向实际用户账户写入内容。

证据目录：`output/memory-audit-2026-11-01/`（此目录被 gitignore 排除，供本地复查）：

- `backend_probe.py` / `backend-results.json`
- `shutdown_probe.py` / `shutdown-results.json`
- `frontend-harness.html` / `browser_probe.js` / `browser-results.json`
- `memory-audit-late-send.test.tsx`：复跑时临时复制至 frontend/src/__tests__/ 后运行 Vitest；探针断言已知缺陷确实出现，不能当作修复后的保护性测试。

浏览器复跑：把 frontend-harness.html 临时复制为 frontend/memory-audit.html，用 `vite --mode web` 在独立端口提供；Playwright CLI 打开该页后执行 `run-code --filename output/memory-audit-2026-11-01/browser_probe.js`。探针通过真实 React 状态和 Chromium CDP GC/heap usage 验证可达性，不需要生产 API。完成后移除临时 HTML 并停止测试 Vite。

现有回归测试共通过 473 项：

- 后端 180 项：run_cancellation、project_lifecycle、mcp_adapter、api_schedules、web_auth、web_identity、web_mode。
- 后端 228 项：runtime、api_contracts、web_catalog_uploads、web_settings、web_mfa_auth。
- 前端 65 项：useRunLifecycle、web-run-transport、runRecovery、PreviewRail.web、PreviewRail。
- 此外有 1 项专用迟到响应探针通过，记录 openedStreamsAfterUnmount=1、closeCalls=0；其通过表示成功复现问题。
- 前端存在已有的 React act 警告，测试均通过。
- `git diff --check` 通过；Git 输出 LF/CRLF 提示。未修改生产 UI，因此未执行 UI 改动所需的全站样式回归/构建。

GitNexus query/context/detect_changes 已使用；全文搜索扩展缺失，部分进程资源读取未返回结果，因此结合了源码与运行探针，没有把空图查询当成无风险证据。detect_changes 显示工作区原有 33 个 tracked 文件、182 个变更符号，汇总风险 critical；这是既有未提交改动的总范围，不是本次新增修改。此次仅新增审计文档/本地探针，未编辑已有生产符号。

检查启动的 Vite（17974）及其子进程、Playwright 浏览器、Python 探针已退出；原有 Python/Node 服务 PID 24944、11292、24876 仍在。

## 修复验收建议及检查边界

优先处理 F1/F2/F3，再加入停机时限、F9 的卸载竞态保护，以及 F5/F6/F7 的缓存/锁预算。验收应覆盖：空闲退出、执行模型/工具期间退出、等待批准期间退出、SSE 客户端不主动断开、MCP close 阻塞、启动一半失败、反复重启、账户/会话删除、浏览器退出登录和反复开关预览。

应在修复后追加多用户数小时负载与 idle 回落，记录活跃 Run/任务/线程/文件句柄/连接/子进程数，以及 Python tracemalloc 和浏览器 GC 后堆，而非仅比较 RSS。Python 分配器不立即归还已释放内存也会让 RSS 保持高位。

本次未进行真实模型/第三方 MCP/飞书平台的长时间负载，也未运行 Linux systemd 环境。结论确认了上述缺陷和风险，不构成“所有 C 扩展/SDK/native 内存均无泄漏”的证明。没有对用户正在使用的服务执行强杀或重启，因此 Windows 启动失败回滚和 Linux 异常退出项为静态证据。


## 修复与复验（2026-11-01）

| 项目 | 已实施方案 | 验证 |
|---|---|---|
| F1 退出顺序与后台任务 | 在任何启动步骤前建立 finally；先封闭 Run 入口，停调度/IM 入口和 relay，再取消 Run、设置取消信号并中断模型连接，最后关数据库/进程锁。排队推进任务纳入管理，退出时不推进下一 Run。数据库后台线程通过 shield + join 保持所有权。 | 阻塞 Run + IM relay 的隔离真实 lifespan：Run=0、relay=0、连接=0、取消信号=true、transport cancel=1；等待 0.6 秒连接仍=0、事件循环错误=0。另有部分启动失败回滚测试。 |
| F2 Linux 子进程 | Web unit 改为 KillMode=mixed / TimeoutStopSec=40；发布器拆为独立、受 systemd 管理的 foreground unit；Web 客户端在 supervised 模式不再自行派生发布器。安装/卸载/打包同步接入；旧 detached 发布器经身份与控制令牌验证后迁移至新服务。 | Bash 语法检查、监督模式/迁移/拒绝停止外来服务的回归测试、原有发布器进程测试通过；本机 Windows，未实际运行 Linux systemd。 |
| F3 Windows 启动回滚 | 启动前检查 venv、Node、Vite 和端口；启动锁避免并发启动；进程创建后立即记录 PID；API/UI 均做健康检查；失败时根据进程创建时间和父子图回收本次启动树，包含父进程已退出的孤儿 worker。默认关闭后端 reload，继续隐藏子服务窗口。 | scripts/tests/test-web-launch-rollback.ps1：前端派生失败、前端健康检查失败、父进程提前退出三种注入均通过，无残留进程/PID 文件。PowerShell 语法检查通过。 |
| F4 SSE 阻塞退出 | Windows Web / Linux Web 启动入口明确设置 Uvicorn --timeout-graceful-shutdown 10。 | 真实 Uvicorn 探针将相同参数缩为 0.5 秒以加速：SSE 保持连接时 2 秒内完成退出，请求任务/Run/订阅者/数据库连接均=0。超时取消产生预期的 Uvicorn CancelledError 日志。 |
| F5 上下文缓存 | 全局 LRU：最多 64 项，估算保留对象最多 16 MiB，TTL 300 秒；每分钟维护过期缓存与空闲 MCP 会话；shutdown 清缓存并禁止晚到 worker 重新填充。缓存淘汰不删除数据库上下文。 | 120 个不同上下文只保留 64 项，tracemalloc 约 4.35 MB；关闭后 0 项。LRU、容量、过期和超大条目回归通过。 |
| F6 锁表 | 附件改用计数锁池，同时计入持有者与等待者，最后使用者离开时删除。RuntimeService 会话锁和适配器线程锁改用弱引用，空闲时自动释放，活跃调用仍保持强引用。 | 一万次附件 text/audio 处理后两类锁均=0（原共 20,000）；12 线程同 key 竞争时最大并行=1；异常路径回收、空闲会话锁回收测试通过。 |
| F7 预览缓存/iframe | closeTab 删除内容；以每次加载的 pending 对象作令牌，拒绝已关闭/淘汰/重开的旧响应；每工作区最多保留 32 个普通标签及 16 MiB 文本，清理相关标签元数据；Web 版卸载不活跃 fallback iframe，桌面既有保持行为不变。 | 浏览器连续 40 次 open/close：tabs=0、cachedFiles=0、cachedCharacters=0（原 files=40 / chars=655,870）；关闭重开/晚到响应/Web iframe 切换/32 标签限制测试通过。 |
| F8 shell 输出与子进程 | 文件捕获只读取 max_output_bytes+1 后截断，避免先完整读入内存；超时/Run 取消时回收进程树，POSIX 使用独立 process session；正常成功退出不额外关闭用户启动的 GUI 程序。 | 输出读取必须有界的回归测试、取消时进程树回收测试及原 runtime 测试通过。 |
| F9 卸载后异步注册 | 每次 mount/cleanup 推进 lifetime 版本；send、finish、轮询、SSE 回调及取消后的刷新均检查版本；cleanup 清 streams、poll timers、watched IDs 和 sequence cursors。 | 延迟 send 在 unmount 后完成，不创建 SSE；原有恢复/Run transport/预览测试通过。 |

复验测试分组：

- 后端资源生命周期、取消、项目生命周期、MCP、runtime：248 项通过（包含新增 14 项资源生命周期用例）。
- Web 模式、认证、接口契约、调度 API、Web settings/catalog：151 项通过。
- IM gateway/bindings/wizard/API、schedules、attachments、publishing/process/regressions/runtime：159 项通过。
- 前端 Run hook/transport 与预览：62 项通过；Web 构建通过。原有 React act 提示与构建 chunk 大小提示仍存在。
- PowerShell 三种真实子进程故障注入通过；Bash/PowerShell 语法和 git diff --check 通过。

所有后端测试使用 backend/.venv/Scripts/python.exe。隔离探针代码与 JSON 在忽略目录 output/memory-audit-2026-11-01/；原审计数值见前文，修复后的后端与 SSE 结果见 backend-results.json、shutdown-fixed-results.json。浏览器探针使用真实 Chromium、实际 PreviewRail 和 CDP 垃圾回收；堆总量还包含 React、浏览器与开发工具缓存，不能将总堆变化直接解释为业务对象泄漏。

### 边界与交付说明

- Python 无法安全强杀任意卡在第三方 C/网络库中的线程。已跟踪真实 worker、设置取消信号并关闭传输；仍不响应者会记录超时，Linux 由 systemd cgroup 的最终强制清理兜底，Windows stop-web/启动失败回滚按进程树终止。不能保证任意第三方库在正常关闭阶段都合作释放。
- Linux 发布器拆分需要重新部署安装包才能应用 unit 变更；本机未运行 systemd，因此不把语法与单元测试当作 Linux 实机停机验证。
- 缓存的 16 MiB 是对象大小估算预算，不等于进程 RSS 上限。前端未保存的编辑和当前活动文件不自动丢弃，容量属于可重建内容的限制；保留大量未保存内容需要用户显式保存或关闭。
- Web 切到其他预览页后，旧 iframe 被卸载；再次选中会重载页面。其页面内未保存表单状态不会保留。
- 启动脚本仍采用后台服务模型：关闭启动用的 PowerShell 窗口不会停止后台 API/Vite；停止 Web 版请执行 scripts/stop-web.ps1。独立发布器继续提供已发布网站属于设计行为。
- GitNexus 上游分析已执行，但返回 partial/UNKNOWN，未将缺失调用边当作安全证据。最终 detect_changes 对整个混合工作区报 CRITICAL（修复前也为 CRITICAL）；不能把原有约 182 个改动符号归因于本修复。实际 diff 已按上述范围复核，未提交 Git。
