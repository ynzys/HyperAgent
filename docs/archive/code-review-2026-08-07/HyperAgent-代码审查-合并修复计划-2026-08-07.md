# HyperAgent 代码审查：合并修复计划

> 日期：2026-08-07
> 基线：`54461ea`（master）
> 来源：第 2～10 轮代码审查报告及《十轮完成总览》（简称 R{轮次}-{编号}）。第 1 轮原始审核报告当前缺失，暂不作为本计划的正式依据；`HyperAgent-代码审查报告-qwen3.8max-2026-08-06.md`（简称 Q）是额外模型审查结果，只作为候选信号，需逐项回到源码和轮次报告确认后再进入执行批次。
> 原则：同一问题或强相关项合并为一个修复批次；每批次绑定回归测试；不做大范围无边界重构。

## 1. 优先级定义

| 级 | 含义 |
|---|---|
| P0 | 安全边界/可利用链，立即修 |
| P1 | 正确性、状态恢复、真实可复现 bug，本轮修完 |
| P2 | 容量、门禁、文档、体验、纵深防御，计划内修 |
| P3 | 长期/接受风险/需产品决策，记录并按需修 |

## 2. 候选问题矩阵（待逐项确认）

| 批次 | 原始编号 | 位置 | 摘要 | 级 |
|---|---|---|---|---|
| B1 | Q:S-1,B-2,B-3,B-9；R2:S-1,S-2,S-3；R3:A-2 | main.py:85-102,334-336,968-996 | Host/DNS rebinding 绕过写令牌→RCE；key 明文 GET 免令牌；模型发现外联任意 URL；路由穿透 Store 私有方法 | P0 |
| B2 | R4:C-1,C-2,C-3；Q:B-4,B-10 | main.py:217-236,375-386,855-861,875-881,290 | permission-policy 部分显式字段 500；missing conversation send 409；missing run SSE 先 200 后死流；ProfileRequest 空 model 校验割裂 | P1 |
| B3 | Q:R-2,R-4,F-1,F-4,F-5；R5:R-1,R-2；R9:U-1；R3:A-1 | runtime.py:811；service.py:189-213,574-598；api.ts:195-204；useRunLifecycle.ts:170-231；App.tsx:122-138,348-366 | 取消与审批恢复竞态/终态不单调；SSE onerror 即终态；finishRun 无 finally；active Chat 不重订阅；JSON.parse/payload 无防护；Run 所有权分裂 | P1 |
| B4 | Q:R-1,B-1 | runtime.py:39-70,683；service.py:150-172；main.py:856 | 全局 monkeypatch deepagents 模块函数（并发永久污染）；async 端点内同步 SQLite 阻塞事件循环 | P1 |
| B5 | Q:R-5 | runtime.py:258-275,671 | DENY 仅靠对模型隐藏工具，local_shell 执行层无兜底 | P2 |
| B6 | R6:P-1,P-2,P-3,P-4；Q:B-5 | service.py:222-241；context_usage.py:31-68；main.py:543-563；store.py:85-166；service.py:562-572 | context usage 每次全量估算；tree 分页先全量枚举；SQLite 缺二级索引；SSE 轮询按订阅数放大 | P2 |
| B7 | R7:Q-1,Q-2；R8:D-1；R10:C-5；Q:F-7 | 根目录；README.md:47-55；frontend/package.json:19-34；vitest setup | 无根级质量门禁；README 命令误导 cwd；前端测试泄漏真实 8765 请求；依赖 "latest" 不可复现 | P2 |
| B8 | R8:D-2,D-3,D-4,D-5 | README；docs/HyperAgent-当前实现与持久化边界.md:5-9 | 事实快照基线滞后；缺隔离数据根说明；key reveal 边界文案过轻；当前/未来 API 无索引 | P2 |
| B9 | R9:U-2,U-3,U-4；Q:F-6,F-9 | WorkspaceProjectList.tsx:121-124；useWorkspaceNavigation.ts:117,193-195,321；Settings.tsx:102；ModelPicker.tsx:56-82 | 排序无键盘能力；Project 删除用 window.confirm；菜单焦点管理；stale-closure 覆盖新数据；Settings 重置 effect 清用户输入 | P2 |
| B10 | Q:F-2,F-3,F-8,F-11,F-12,I-1；R7:Q-5 | App.tsx；api.ts:90-102；order-write-queue.ts:24,30；async-pool.ts:12 | App.tsx 巨型组件/delta 整树重渲染；request 无运行时校验；latest-state ref 使用边界需规范；队列 fallthrough onError；async-pool 孤儿请求；539KB chunk | P3 |
| B11 | Q:S-2,F-10,F-13 | tauri.conf.json:26；lib.rs:128；Settings.tsx:293-299 | 主窗口 csp:null；preview webview 无数量上限且导航任意 http(s) 主机；明文 key 入剪贴板无清除策略 | P2 |
| B12 | Q:R-3,R-6,R-7,R-8,R-9,R-10 | runtime.py:513,838,865-876,452-474,598-618,758-804,793-798；context_usage.py:41-48；compaction_quality.py:25 | deepagents 8 个私有 API 耦合；可见文本缓存漂移；publish 忙等/error 丢类型；guard 丢末尾文本；估算重复计数；degraded 正则误判 | P2 |
| B13 | R7:Q-4；R4:C-4；R3:A-3 | main.py 错误映射；models.py:327-368；app-state.ts:1-4 | 无稳定 error code/关联 ID；ConversationDetail.runs 暴露内部 snapshot；核心状态类型反向导入 UI 组件 | P3 |
| B14 | R10:C-1,C-2,C-3,C-4；Q:B-6,B-7,B-8；R5:R-3 | store.py:85-251；main.py:946-962；store.py:65-83；service.py:44-57 | 自愈式迁移无 user_version；双 SQLite 成对清理；.env 双写无事务；线程连接不关闭；锁字典线性增长；新基准重建 | P3 |

覆盖核对：第 2～10 轮报告中的 R2-S-1..S-3、R3-A-1..A-3、R4-C-1..C-4、R5-R-1..R-3、R6-P-1..P-4、R7-Q-1..Q-5、R8-D-1..D-5、R9-U-1..U-4、R10-C-1..C-5 已落入上表。Q 报告中的 S-1..S-2、R-1..R-10、B-1..B-10、F-1..F-13、I-1 只作为候选信号；进入修复前必须逐项回到源码或正式轮次报告确认。第 1 轮原始报告缺失，暂不纳入覆盖核对。

## 3. 批次定义与验收

### B1 安全边界收拢（P0）
- Host 白名单中间件（配置派生：`HYPERAGENT_ALLOWED_HOSTS`，默认 `127.0.0.1:{port}`、`localhost:{port}`），非白名单一律 404，基于原始 Host 头匹配。
- 写令牌校验移除 `hostname == "127.0.0.1"` 条件，对所有写方法无条件生效。
- `GET /runtime/request-token`：带 Origin 且不在 CORS 白名单 → 403。
- `GET /model-profiles/{id}/api-key` 纳入令牌保护；前端该调用补令牌头。
- 模型发现：随 Host 白名单阻断恶意链；UI/README 边界提示归 B8。
- `store._profile_or_raise` 补公共方法 `profile_or_raise()`，路由改调公共方法（A-2 最小收拢）。
- 验收：恶意 Host 写/读 → 404；合法 Host 无令牌写 → 403；无令牌读 key → 403；恶意 Origin 取令牌 → 403；预览 iframe 流程与现有 159 条后端测试全绿（TestClient 基地址调整为白名单 Host）。

### B2 API 错误语义（P1）
- permission-policy：部分显式字段与当前/默认 policy 合并后构造（保留 preset 路径）；空 body 422。
- send_message：`KeyError`→404，`RuntimeError`→409，`ValueError`→400。
- run_events：建流前预检 run 存在，missing → 404。
- ProfileRequest.model 非空校验上移到 API 层。
- 验收：四条路径各补回归测试。

### B3 Run 状态恢复与 SSE 稳健（P1）
- 后端：cancel 与 decide_approval 共用 lifecycle 锁；终态写入单调（CANCELLED/FAILED/SUCCEEDED 不被旧恢复覆盖）；取消语义注释明确为尽力而为。
- 前端：`finishRun()` try/finally；`onerror` 区分瞬时断连与终态（断连先刷新 detail 确认终态再 end，或带 last sequence 重连）；选中 active Chat 恢复订阅（A-1 最小收拢：useRunLifecycle 暴露 ensureRunWatched）；SSE JSON.parse 与 payload 访问加防护。
- 验收：cancel→approve 与 approve→cancel 两序回归；SSE error 不卡 running；finishRun 刷新失败仍清 marker；重订阅测试。

### B4 运行时正确性（P1）
- 移除 `_patch_summarization_defaults` 全局 monkeypatch：改为按 Run 实例传参/实例级配置（若 deepagents 不支持则封装单 Run 串行化 + 版本哨兵，需先验证 API 形态）。
- async 端点内同步 store 调用改 `asyncio.to_thread` 或端点改 `def`（按端点最小选择），优先 service.start 与 send_message 热路径。
- 验收：并发不同阈值 Run 不互相污染（回归测试）；159+ 测试全绿。

### B5 DENY 执行期兜底（P2）
- local_shell 执行前按 permission policy 做服务端检查；SDK permissions 传递或执行前拦截二选一，先出最小方案与测试。

### B6 容量与索引（P2）
- context usage：不走完整 detail，只读估算所需消息；history token 按 revision 缓存，draft 增量。
- tree：同路径短期缓存 sorted entries，或过滤 `.git/node_modules/dist` 重目录（UI 延迟展开）。
- SQLite：补候选索引（conversations/messages/runs/approvals/artifacts），随 migrate 增加。
- SSE 轮询：加 backoff；多订阅 fan-out 记录为后续项。

### B7 质量门禁与可复现（P2）
- 根级 `scripts/check.ps1`（backend pytest 正确 cwd+venv、frontend test/build、可选 smoke）。
- README 验证命令改正。
- vitest setup 拦截未 mock fetch，未匹配即失败。
- 依赖固定为 lockfile 实际版本；typescript/vite 移 devDependencies。

### B8 文档对齐（P2，D-4 依赖 B1）
- 事实快照基线更新或改"最后人工复核日期"口径；README 补 `HYPERAGENT_DATA_DIR` 隔离说明与 key reveal 边界文案；轻量"当前 Runtime API 清单"。

### B9 前端体验与可达性（P2）
- 两个 DnDContext 加 KeyboardSensor + sortableKeyboardCoordinates；Project 删除改受控确认弹窗；菜单打开聚焦首项/Escape 返回；修 F-6 stale closure 与 F-9 重置 effect。

### B10 前端工程卫生（P3）
- App.tsx memo/拆分、delta 移出全局 reducer、规范 latest-state ref 使用边界、request 轻量运行时校验、chunk 动态拆分、async-pool/order-queue 语义修正。
- 不把 B9 中为异步回调、并发请求、拖拽排序队列和列表刷新竞态引入的 `stateRef` 视为必须消除的反模式；B10 只删除无必要的双事实源 ref，保留“state 为权威、ref 只读最新快照”的受控模式。

> **B10 执行拆分（2026-08-07 用户裁定）**：分两批。
> - **第一批（本次执行）**：F-3 `request<T>` 轻量运行时校验；F-11 order-write-queue reconcile 成功后不再 fallthrough `onError`；F-12 async-pool 语义修正（含取消/孤儿请求处理）。
> - **第二批（延期，将来合适时机修正）**：
>   - **F-2** App.tsx memo/拆分 + delta 移出全局 reducer（大改动、易引入回归，需在有完整前端回归覆盖的版本窗口做）。
>   - **F-8** App.tsx 中 `selectedConversationIdRef` / `conversationStateRef` / `projectListStateRef` 与 `state` 的双事实源规范化（B9 的 `stateRef` 受控模式已吸收大部分；仅剩 3 个镜像 ref，服务于异步回调读最新值，按本批次定义保留）。
>   - **I-1** 主 chunk 分包（当前 545kB > 500kB 警告，动态 import 需验证 Tauri 生产路径）。
>   - **触发时机**：F-2/F-8 建议在发布前或前端架构调整时（配合 B14 新基准验收）；I-1 建议在 Tauri 可分发打包前。三者均不阻塞当前功能，接受为已知待办。

### B11 桌面壳加固（P2）
- 恢复基线 CSP；preview webview 数量上限 + 导航主机限制（保留白名单/内网拒绝策略）；剪贴板清除策略评估（可接受风险则记录）。

### B12 运行时加固与上游耦合（P2）
- deepagents 私有 API 版本哨兵测试；可见文本缓存与 checkpoint 对齐或明确降级；error 事件带异常类型；guard 末尾文本保留；估算去重计数；degraded 正则收紧。

### B13 可观测性与契约收敛（P3）
- 核心错误稳定 code + run/conversation 关联日志；RunSummary DTO 收敛公开面；appearance 类型移出 Settings.tsx。

### B14 新基准与清理（P3，最后执行）
- migrate 收敛为 user_version 版本化；.env 双写事务化；线程连接关闭钩子；锁 TTL/弱引用评估；双 SQLite 成对清理清单（执行前必须用户确认，尤其 .env）；隔离数据根重建验收。

## 4. 执行顺序与依赖

```
B1(P0) → B2 → B3 → B4（P1 串行，互不阻塞可并行开工）
     → B5 → B6 → B7 → B8(D-4 依赖 B1) → B9 → B11 → B12（P2）
     → B10 → B13 → B14（P3，B14 收尾）
```

## 5. 执行约定

- 后端验证：`cd backend; .venv\Scripts\python.exe -m pytest -q`；前端：`cd frontend; npm.cmd test -- --run && npm.cmd run build`。
- 每批次先跑 GitNexus impact（若 CLI 可用）或手工调用方核对；改动最小化、外科式。
- 每批次完成即更新本文件状态列并补对应回归测试；不提交 commit，除非用户要求。
- 流程：每批次动手前先与用户确认方案。
- 符号全量核对：动手前全量 grep 目标符号，与两份报告的数量/位置断言交叉核对形成检查单；完工时再 grep 复核（B1 曾因只按旧行号修改漏掉 3 处调用）。

## 6. 执行记录

| 批次 | 状态 | 验证 | 备注 |
|---|---|---|---|
| B1 | ✅ 完成（2026-08-07） | 后端 166/166、前端 96/96 | Host 白名单（`HYPERAGENT_ALLOWED_HOSTS` 可配置派生）+ 写令牌无条件校验 + request-token Origin 检查 + api-key 端点令牌化 + `profile_or_raise` 公共方法（路由层 6 处私有调用全部收拢）；测试经用户确认采用 conftest 自动注入令牌适配 |
| B2 | ✅ 完成（2026-08-07，另一模型实施/qwen 验收） | 后端 167/167 | C-1 部分字段与当前 policy 合并 + 空 body 422；C-2 KeyError404/ValueError400/RuntimeError409；C-3 建流前预检 404；偏差批准：B-10 未降级而是前移校验（SavedProfileRequest，400→422，store 层原本即要求非空，无回归）；用户裁定 2026-08-02 合并结论文档保持删除 |
| B3 | ✅ 完成（2026-08-07，含补测） | 后端 173/173、前端 100/100、build OK | cancel 入 lifecycle 锁与 decide_approval 串行；mark_run from_statuses 原子守卫保证终态单调；SSE 事件带 id/支持 Last-Event-ID 与 after 续传；前端 onerror 不再即终态（CONNECTING 原生重连、CLOSED 才 end）、finishRun try/finally、sequence 去重防重放、ensureRunWatched 重订阅、JSON.parse/payload 防护。补测：service 层 cancel→approve / approve→cancel / gather 并发×5 终态单调回归；App 级点击会话行重订阅回归 |
| B4 | ✅ 完成（2026-08-07） | 后端 174/174 | monkeypatch 移除：改为一次安装、ContextVar 传阈值的 wrapper（并发不互染、无 restore）；service.start 同步段拆 `_prepare_start` 经 asyncio.to_thread 执行，任务派发保留在事件循环；回归测试覆盖每上下文阈值/并发线程/默认上下文无污染；grep 复核旧符号 0 残留 |
| B5 | ✅ 完成（2026-08-07，另一模型实施/本次复核验收） | 后端 175/175 | `_local_shell_backend_for_policy`：子类化 LocalShellBackend 做执行期 DENY 兜底（execute/filesystem_read/write 各方法返回拒绝结果，不触碰宿主）；async 路径经协议层默认委托到 sync 覆盖同样生效；`execute_accepts_timeout`/`supports_execution` isinstance 契约保持；部分 DENY 组合（fs ALLOW + execute DENY）委托与拦截各归其位；补测覆盖直接 backend 调用短路与文件未落盘；复核时额外验证 aexecute/aread 异步路径与部分 DENY 组合 |
| B6 | ✅ 完成（2026-08-07） | 后端 176/176 | P-3 索引：migrate 补 5 条 `CREATE INDEX IF NOT EXISTS`（messages_conversation/messages_run/approvals_run/artifacts_run/conversations_project），runs/events 的 UNIQUE 自动索引已覆盖；P-1 context_usage：预计算 `_BASE_CHAT_SYSTEM_TOKENS` 模块常量 + 算术求和消除重复 tokenize（验证 `count_tokens_approximately` 可加性），`service.context_usage` 改用 `conversation_summary` + `conversation_user_assistant_messages` 替代完整 `conversation_detail`；P-2 tree：`_TREE_CACHE` 按 (project_id,path)+mtime 短期缓存 sorted entries（256 条上限自动清空）；P-4 SSE：空轮询自适应退避 50→100→200→500ms，有事件立即重置；`idx_conversations_project` 补 `lifecycle_state` 列覆盖 `WHERE project_id=? AND lifecycle_state=?`；新增索引存在性回归测试 |
| B7 | ✅ 完成（2026-08-07） | 后端 176/176、前端 100/100、build OK、`check.ps1` 一键通过 | B-5 依赖：7 个 `"latest"` 全部固定为 lockfile 实际版本（`^` 前缀），`@vitejs/plugin-react`/`typescript`/`vite` 从 dependencies 移至 devDependencies；D-1 守卫：`test-setup.ts` 对未 mock 的 `fetch`/`EventSource` 抛错，所有测试经 `vi.spyOn(api,*)` 在模块层 mock 不受影响；Q-2 README：验证命令改用 venv python + 正确 cwd + test 先于 build + 引用 `check.ps1`；Q-1 门禁：`scripts/check.ps1` 三步（backend pytest/frontend test/frontend build）串行，任一失败即退出 |
| B8 | ✅ 完成（2026-08-07） | 文档变更，无需测试 | D-2 事实快照基线：改用"最后人工复核日期"口径（2026-08-07，HEAD `a12cde4`），第 4 节补 B1-B7 已交付行为；D-3 README 补 `HYPERAGENT_DATA_DIR` 隔离数据根说明与示例；D-4 key reveal 边界文案定稿（B1 已落地：Host 白名单 + 写令牌，明文注明"仅可信本机"）；D-5 新建 `docs/HyperAgent-当前Runtime-API清单.md`（基于 main.py 路由 + api.ts 消费，覆盖鉴权/项目会话/消息 Run SSE/模型资源五组 + 未来合同边界），README Documentation 链接入；D-1 验证命令已随 B7 完成，不重复 |
| B9 | ✅ 完成（2026-08-07，另一模型实施/本次复核验收） | 前端 103/103、后端 179/179、build OK、`check.ps1` 通过 | U-2 两个 DndContext 加 `KeyboardSensor + sortableKeyboardCoordinates`；U-3 新增 `DeleteProjectDialog` 受控确认弹窗（`requestProjectDeletion`/`deleteProject` 接线，失败保留弹窗）；U-4 新建 `menu-focus.ts`（focusFirstMenuItem/restoreTriggerFocus/handleMenuKeyDown），Project/Conversation 菜单 + ModelPicker 接入；F-6 `stateRef` 镜像，await 后 `state.X` 全迁移 `stateRef.current`（grep 复核残留 4 处均为同步路径）；F-9 `loadedProfileIdRef` 守卫 + effect 依赖收敛 `[selectedId]`，`createProfile()` 重置 ref。补测：菜单焦点/Escape、删除弹窗确认+取消、Settings 刷新保留输入 |
| B10 | ✅ 第一批完成（2026-08-07，另一模型实施/本次复核验收）；第二批已记录延期 | 前端 112/112、build OK | F-3 `request<T>` 新增第 5 参 `validate` + `validate*`/`expect*` 校验器，覆盖 Project/Conversation/Message/Run/Approval/Detail/OpenProject/ChooseProject（轻量，次要类型未校验）；F-11 order-write-queue reconcile 成功后 `return` 不再 fallthrough `onError`（31 行死代码残留已反馈清理）；F-12 async-pool `stopped` 标志，单任务失败停止派发新任务。补测：malformed 响应 2、pool 失败停止、queue 语义 2。第二批 F-2/F-8/I-1 已记录延期（见 B10 定义处标注） |
| B11 | ✅ 完成（2026-08-07，另一模型实施） | `92f9c1c` | 桌面壳加固：恢复基线 CSP、preview webview 数量上限 + 导航主机限制（白名单/内网拒绝）、剪贴板策略评估记录 |
| B12 | ✅ 完成（2026-08-07，本次实施） | 后端 201/201、前端 112/112、build OK、`check.ps1` 通过 | R-10 `compaction_quality.py` degraded 正则收紧：移除 `.{0,80}` DOTALL 误判，改为紧密短语（unable/cannot/... to summarize、failed to produce/create/... a summary），补正常摘要不误判回归；R-7 error 事件 payload 加 `exception_type`（`type(exc).__name__`）；R-8 双层 guard 末尾文本保留：worker 端 `agent.stream` 异常时 flush `response_filter.finish()`、消费端 `flush_visible_text()` 在 error/tool_interrupt 分支刷 `stream_guard` 尾巴；R-6 `_cache_appended_effective_context` docstring 明确降级语义（可见文本近似快照、checkpoint_id 变化即失效重建）；R-3 新建 `test_deepagents_contract.py` 版本哨兵（9 测试，pin 0.6.x、私有 API 签名/形状/Result 构造）；R-9 已由 B6 覆盖（算术求和消除重复计数）。补测：error exception_type、base_chat guard 尾刷、compaction 正则 7 条 |
| B13 | ✅ 完成（2026-08-07，另一模型实施/本次复核验收） | 后端 183/183、前端 112/112、build OK | C-4 `RunSummary.from_run` + `ConversationDetail.runs`/`send`/`decide_approval`/`cancel` 返回收敛（Store 内部 `Run` 保留完整模型）；A-3 新建 `appearance-types.ts`，Settings/WorkspaceSidebar/app-state 统一导入；Q-4 `api_error(code, detail)` helper + 核心路径（conversation detail/send/decide_approval/run events/cancel）稳定 code + `logger.warning` 带 conversation_id/run_id；前端 `errorMessageFromBody` 兼容嵌套结构化 detail。补测：`test_api_contracts.py` 4 条（三路 RunSummary + 结构化错误） |
| B14 | ✅ 完成（2026-08-07，本次实施） | 后端 209/209、`git diff --check` 通过、GitNexus analyze 已刷新 | C-1 建立 v1 存储新基准：`SCHEMA_VERSION = 1`、新库写入版本、旧开发库 fail-fast，删除开发期自愈迁移链；C-2/C-3 README 明确隔离 `HYPERAGENT_DATA_DIR`、旧库重建与整组 data root 备份，Foundation SQLite 与 LangGraph checkpoint 作为一组处理；`.env` set/remove 写失败回滚内存与 `os.environ`；B-8 `Store.close()` 接入 FastAPI lifespan，并关闭所有已登记线程 SQLite 连接；双 SQLite 删除路径保持先 checkpoint 后 Foundation，失败保留业务记录；R-3 锁增长接受为容量观察项，删除会话/项目时释放锁。 |
