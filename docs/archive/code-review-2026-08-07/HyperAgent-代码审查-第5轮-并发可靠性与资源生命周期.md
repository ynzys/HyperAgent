# HyperAgent 代码审查：第 5 轮 — 并发、可靠性与资源生命周期

日期：2026-08-06

本轮检查 SSE/事件顺序、断连、取消、重试、队列、锁、后台任务和进程退出；同时检查 EventSource、监听器、定时器、订阅、流、socket、子进程、文件句柄、数据库连接等是否在终态释放。

本轮只把有明确持有链、无界增长或可复现可靠性后果的问题列为整改项；不把“理论上可能累积”直接等同于内存泄漏。

## 1. 检查范围

主要对照文件：

- `backend/app/service.py`：Run 队列、生命周期锁、取消、SSE 事件读取、项目/Chat 删除锁。
- `backend/app/runtime.py`：Deep Agents 适配器、后台线程、流式队列、主动 client 注册/释放、checkpoint 访问锁。
- `backend/app/store.py`：事件持久化、Run 状态、SQLite 连接与 WAL。
- `backend/app/main.py`：SSE 路由、资源写锁、外部打开/预览路由。
- `frontend/src/api.ts`、`frontend/src/useRunLifecycle.ts`：EventSource 订阅、前端 Run 状态、取消。
- `frontend/src/App.tsx`、`frontend/src/preview/ResourceContentView.tsx`、`frontend/src/Composer.tsx`：DOM listener、Tauri preview、AbortController 清理。
- 相关测试：`backend/tests/test_run_cancellation.py`、`backend/tests/test_runtime.py`、`frontend/src/__tests__/useRunLifecycle.test.ts`、`frontend/src/__tests__/app-state.test.ts`。

辅助工具：

- GitNexus `query` 已用于定位 Run/SSE/cancel/lock 相关区域；结果对 FastAPI 消费者不够精确，因此结论以源码和测试为准。

## 2. 总体结论

当前 Run 生命周期的核心并发设计是可工作的：后端使用每个 Chat 的 lifecycle lock 串行化 start/archive/delete/model-change；执行期再用 per-conversation lock 确保同一 Chat 同时只执行一个 Run；事件先落库，再由 SSE 订阅者独立 cursor 拉取，因此多订阅者不会相互抢事件。

取消、部分回复落盘、启动前取消、多订阅者读取同一持久流、删除 Chat 后释放锁、Tauri preview listener/ResizeObserver 清理都有测试或清晰 cleanup 路径。

本轮新增 2 个需要处理的问题，另有 1 个跨轮问题在第 1 轮已作为 P1 记录，本轮只引用不重复展开。

## 3. 发现的问题

### R-1：前端 SSE 在任意 `onerror` 时主动关闭，放弃浏览器原生重连和持久事件追赶

优先级：P2  
置信度：高  
建议处理：当前修复

证据：

- `api.events()` 创建 `EventSource` 后，在 `stream.onerror` 中直接调用 `handler("end", {})` 并 `stream.close()`：`frontend/src/api.ts:195-204`。
- 后端事件是持久化的，`RuntimeService.events()` 每个订阅者从 `events_after(run_id, next_sequence)` 独立轮询：`backend/app/service.py:562-572`；`Store.events_after()` 按 run + sequence 返回事件：`backend/app/store.py:869-874`。
- 测试已证明多个订阅者可以收到同一持久流：`backend/tests/test_run_cancellation.py:426-445`。

影响：

- EventSource 本身会在网络闪断、后端短暂不可用或代理断开时尝试重连；当前代码在第一次 `onerror` 就关闭连接，相当于禁用了重试。
- 如果 Run 仍在执行，前端会把错误当成 `end`，进入 `finishRun()`；一旦随后刷新失败或后端还没落到终态，UI 可能失去后续事件追赶机会。
- 这和后端“事件先持久化、订阅者独立 cursor”的可靠性设计不匹配。

建议：

- 不要把所有 `onerror` 都等同于 Run 结束；至少区分：
  - 明确终态事件后的关闭；
  - transient error 保持 EventSource 原生重连；
  - 超时/重试上限后再提示用户刷新。
- 如果要主动实现重连，应带上 last seen sequence 或后端支持 `Last-Event-ID`，否则 durable log 的恢复能力没有被前端用起来。
- 增加前端测试：SSE `error` 不应立即清掉 active run，除非后端 detail 刷新确认 Run 已终态。

### R-2：前端 Run 结束收尾缺少失败兜底，会留下 active/run watcher 状态

优先级：P2  
置信度：高  
建议处理：当前修复

证据：

- `watchRun()` 的 `finishRun()` 先关闭 stream、删除 `activeStreamsRef` 和 `watchedRunIdsRef`，随后直接 `await api.conversation()` 和 `await refreshConversationList()`：`frontend/src/useRunLifecycle.ts:183-203`。
- 这段没有 `try/catch/finally`。若 detail 刷新或列表刷新失败，后续 `MARK_CONVERSATION_RUN active=false` 不会执行。
- 第 1 轮已记录相同根因导致的用户可见问题：`finishRun()` 刷新失败会让 Chat 卡在 running。

影响：

- 后端 Run 可能已经成功/失败/取消并释放资源，但前端仍显示 running。
- 由于 `watchedRunIdsRef` 已删除、stream 已关闭，前端也失去了自然恢复路径；需要用户手动重新选择/刷新。
- 这属于可靠性和资源生命周期的交叉问题：资源释放发生了，但状态机未到终态。

建议：

- `finishRun()` 应用 `try/finally` 保证本地 active marker 最终被清理。
- 刷新失败时保留 notice，并允许重新订阅或重新加载 detail。
- 与第 1 轮“重新打开 active Chat 不会重新订阅 SSE”一起修，避免补一处漏另一处。

### R-3：每个已交互 Chat 的后端锁对象只在删除时释放，长时间大量测试 Chat 会线性增长

优先级：P3  
置信度：中  
建议处理：记录待办；不建议立即重构

证据：

- `RuntimeService` 持有 `_locks` 和 `_lifecycle_locks` 两个 dict：`backend/app/service.py:44-57`。
- `_lifecycle_lock(conversation_id)` 使用 `setdefault` 创建锁；start、rename、model change、archive、restore、delete、project delete 都会使用：`backend/app/service.py:50-57`、`backend/app/service.py:150-182`、`backend/app/service.py:370-429`。
- `_locks` 在 `_execute()` 中按 conversation id 创建：`backend/app/service.py:450-463`。
- 两类锁只在 `delete_conversation()` / `delete_project()` 后通过 `_discard_conversation_locks()` 清理：`backend/app/service.py:392-429`。
- 现有测试覆盖了删除 Chat 会释放锁：`backend/tests/test_run_cancellation.py:201-216`。

影响：

- 对真实用户保留 Chat 历史的产品语义来说，每个存在的 Chat 保留极小锁对象不一定是缺陷。
- 但当前工程还处于测试基准阶段，若本地长时间创建大量临时 Chat 而不删除，runtime 进程内会保留 O(Chat 数量) 的 lock 字典项。
- 这不是立即的内存泄漏，也没有证据显示当前规模会造成压力；但它是明确持有链，适合作为第 10 轮清理/新基准时的观察项。

建议：

- 当前不为它单独改结构。
- 若后续支持大量会话或长期驻留 runtime，可考虑：
  - 在 Run 终态且无等待操作时释放 `_locks`；
  - 对 `_lifecycle_locks` 使用弱引用或空闲 TTL；
  - 或接受它作为“每个持久 Chat 的 runtime metadata”，并在文档/指标中明确容量预期。

## 4. 已检查且暂不建议修改的点

### 后端取消路径已有较强证据

- `cancel()` 设置 cancel event、取消 asyncio task、调用 adapter 的 `cancel_run()`，最后 `_record_cancellation()` 落库：`backend/app/service.py:574-598`。
- `_on_execute_done()` 会从 `_tasks` / `_cancel_events` 中移除完成 Run：`backend/app/service.py:443-448`。
- 测试覆盖部分回复取消、启动前取消、cancel endpoint missing/finished 语义：`backend/tests/test_run_cancellation.py:234-281`、`backend/tests/test_run_cancellation.py:501-515`。

当前不建议重写取消模型。

### 后端流式 worker 和 HTTP client 有明确释放路径

- `DeepAgentsAdapter.start()` 使用 bounded queue：`backend/app/runtime.py:592-599`。
- HTTP client 在 context manager 内注册 active client，并在 `finally` 中释放：`backend/app/runtime.py:653-659`、`backend/app/runtime.py:756-757`。
- consumer detach 时设置 `consumer_detached`、取消 pending get、必要时取消 worker：`backend/app/runtime.py:763-812`。
- 测试覆盖冷启动依赖加载不阻塞 event loop，以及 consumer detach 期间依赖加载完成：`backend/tests/test_runtime.py:629-720`。

当前不建议为理论上的 thread cancellation 做大改；真正要补的是前端如何利用 durable event log。

### 前端常规 listener / observer 清理整体合格

- App 的菜单、resize、matchMedia、requestAnimationFrame 都有 cleanup：`frontend/src/App.tsx:214-301`。
- Composer 的 AbortController 和 document listener 都有 cleanup/version guard：`frontend/src/Composer.tsx:56-123`。
- Native preview listener 处理了 React StrictMode 下 Promise 尚未 resolve 时 cleanup 先发生的情况：`frontend/src/preview/ResourceContentView.tsx:127-164`。
- Native preview layout 使用 ResizeObserver + rAF，并在 cleanup 中取消/断开：`frontend/src/preview/ResourceContentView.tsx:188-230`。

没有发现需要本轮提出整改的前端 listener 泄漏。

## 5. 测试缺口

建议补充以下聚焦测试：

1. SSE transient `error`：
   - 前端收到 `onerror` 时不应立即视为 Run `end`；
   - 或者至少必须在 detail 确认终态后才清 active marker。
2. `finishRun()` 刷新失败：
   - detail 刷新失败时 active marker、watcher、stream 状态仍进入可恢复状态；
   - notice 可见。
3. 重新打开 active Chat：
   - 已在第 1 轮提出；应验证 active run detail 加载后会恢复订阅。
4. 长会话/多 Chat 锁持有：
   - 不要求现在加性能测试；如果第 10 轮决定保留开发数据，再补一条容量观察脚本或指标。

## 6. 建议处理顺序

1. 与第 1 轮一起修 `useRunLifecycle`：active Run 重新订阅、`finishRun()` finally、SSE transient error。
2. 保持后端取消/持久事件设计不动，优先让前端用好它。
3. 锁对象线性增长留到第 10 轮基准清理/容量预期中处理，不作为当前阻塞项。
