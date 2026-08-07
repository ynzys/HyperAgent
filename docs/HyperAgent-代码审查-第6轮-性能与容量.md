# HyperAgent 代码审查：第 6 轮 — 性能与容量

日期：2026-08-06

本轮检查高频路径、数据库查询和 I/O、序列化、缓存、无界队列、前端渲染、启动和长会话资源占用。

本轮不臆造性能指标；没有真实负载或测量证据时，不把微优化列为整改。以下问题都是基于当前源码中明确的复杂度、调用频率或容量边界。

## 1. 检查范围

主要对照文件：

- `backend/app/store.py`：SQLite schema、conversation detail、events、compaction、删除和列表查询。
- `backend/app/service.py`：context usage、startup reconciliation、Run start pruning。
- `backend/app/context_usage.py`：token 估算。
- `backend/app/main.py`：资源树分页、资源内容读写。
- `frontend/src/ContextUsageIndicator.tsx`：上下文估算触发频率。
- `frontend/src/preview/PreviewRail.tsx`：资源树加载和文件内容缓存。
- `frontend/src/App.tsx`、`frontend/src/useRunLifecycle.ts`：长 transcript 渲染和流式更新。
- 相关测试：`backend/tests/test_project_resources.py`、`backend/tests/test_context_usage.py`、`backend/tests/test_store.py`、前端 ContextUsage/PreviewRail/App 测试。

## 2. 总体结论

当前性能风险不是“启动即慢”或“常规小项目不可用”，而是几个容量边界还没有被显式锁住：

- 长 Chat 的 detail/context usage 会反复全量读取、排序和 token 估算。
- 大目录分页表面上返回一页，实际上每次先全量枚举和排序。
- SQLite schema 主要依赖主键/唯一索引，缺少一些未来长历史下明显会用到的外键/状态索引。

这些都适合在当前基准确定后补小型优化和容量测试，不需要现在大改架构。

## 3. 发现的问题

### P-1：Context usage 在输入草稿变化时重复全量估算长历史

优先级：P2  
置信度：高  
建议处理：当前修复或短期优化

证据：

- 前端 `ContextUsageIndicator` 在 `conversationId`、`conversationRevision`、`draft`、`modelSelectionKey` 任一变化后启动 300ms debounce，然后调用 `api.contextUsage()`：`frontend/src/ContextUsageIndicator.tsx:52-75`。
- 后端 `context_usage()` 每次都会读取 `conversation_detail()`，再读取 checkpoint effective context，再按全量 history 估算 token：`backend/app/service.py:222-241`。
- `estimate_context_usage()` 会分别计算 history、draft、system，并再次对 system + history + draft 组合计数：`backend/app/context_usage.py:31-68`。
- `conversation_detail()` 对该 Chat 的 messages/runs/approvals/artifacts 都会查询并组装：`backend/app/store.py:682-723`。

影响：

- 对短 Chat 没问题；对长 Chat，大段历史 + 用户持续输入会让后端重复做全量 detail 查询和 token 估算。
- 前端有 300ms debounce 和 AbortController，但 Abort 只能让前端丢弃结果；如果请求已到后端，后端仍会完成当前估算。
- 长会话正是 context usage 最有价值的场景，因此这个热点会随产品核心路径放大。

建议：

- 后端避免通过完整 `ConversationDetail` 来服务 context usage；只读取估算所需的 user/assistant 消息或 effective context。
- 缓存历史 token 计数，draft 只增量计数；或者按 `conversationRevision` 缓存 history/system 部分。
- 前端可提高 debounce 或改为“停止输入后估算 + 手动刷新”，但根本优化应在后端减少重复全量工作。
- 增加长历史测试/基准：例如 1k/5k messages 下 context usage 响应不退化到不可接受。

### P-2：资源树分页每次先全量枚举和排序目录

优先级：P2  
置信度：高  
建议处理：当前修复或记录为容量待办

证据：

- `/projects/{project_id}/tree` 使用 `entries = sorted(target.iterdir(), key=...)`，再按 `offset:offset + RESOURCE_TREE_PAGE_SIZE` 切片：`backend/app/main.py:543-563`。
- 测试覆盖的是 251 个文件分页：`backend/tests/test_project_resources.py:157-168`，证明分页契约存在，但没有覆盖大目录成本。
- 前端 root refresh 只请求第一页，并保存 `next_offset`：`frontend/src/preview/PreviewRail.tsx:183-190`；后端每一页请求仍会重新枚举/排序整目录。

影响：

- 在几百文件下可接受；在 node_modules、构建产物、图片素材目录或大型项目根目录下，分页不会降低后端目录扫描成本。
- offset 越靠后，用户请求后续页时仍重复同样全量排序。

建议：

- 短期：记录大目录容量边界，必要时过滤常见重目录如 `.git`、`node_modules`、`dist`，或在 UI 上延迟展开。
- 中期：改成可缓存的 directory snapshot + cursor，或者至少对同一路径短时间缓存 sorted entries。
- 增加一个大目录基准测试，不需要断言绝对耗时，可以先断言分页策略不会重复读取不必要内容。

### P-3：SQLite 缺少常用外键/状态二级索引，长历史下 detail/delete/list 会放大

优先级：P2  
置信度：中高  
建议处理：当前基准确定后补索引

证据：

- schema 中 `messages.conversation_id`、`approvals.run_id`、`artifacts.run_id` 等字段是高频过滤条件，但建表语句没有显式二级索引：`backend/app/store.py:85-166`。
- 临时 SQLite schema 检查显示，除 primary key / unique autoindex 外，主要表没有额外索引。
- `conversation_detail()` 按 `messages.conversation_id`、`runs.conversation_id`、`approvals run_id IN (...)`、`artifacts run_id IN (...)` 聚合 Chat detail：`backend/app/store.py:682-723`。
- 删除 Chat/项目时也按 conversation/run 外键路径批量删除：`backend/app/store.py:510-523`、`backend/app/store.py:627-645`。
- Chat 列表按 `project_id + lifecycle_state + list_order` 查询：`backend/app/store.py:524-537`。

影响：

- 当前开发数据量下可能感知不到；但一旦保留长会话、长期事件、审批和 artifact，detail、删除、列表刷新都会更依赖这些过滤路径。
- 第 5 轮和第 6 轮都显示前端会频繁刷新 detail/list；索引缺口会把这些刷新从“常数级用户体验”推向“随历史线性退化”。

建议：

- 当前项目未发布，适合在第 10 轮确定新基准后直接加入索引，而不是设计复杂迁移层。
- 候选索引：
  - `conversations(project_id, lifecycle_state, list_order, id)`
  - `messages(conversation_id, created_at, id)`
  - `messages(run_id)`
  - `runs(conversation_id, sequence)`
  - `approvals(run_id, requested_at)`
  - `artifacts(run_id, created_at)`
  - `events(run_id, sequence)` 已由唯一约束覆盖，可保留。
- 加 `EXPLAIN QUERY PLAN` 或小型 fixture 测试，避免索引建议变成口味偏好。

### P-4：SSE 轮询模式对少量 Run 合理，但多订阅者下会按订阅数放大 DB 查询

优先级：P3  
置信度：中  
建议处理：记录待办，不建议当前重写

证据：

- `RuntimeService.events()` 每个订阅者每 50ms 查询 `events_after()`，直到 run 非 active：`backend/app/service.py:562-572`。
- 后端测试确认多个订阅者都能收到同一持久流：`backend/tests/test_run_cancellation.py:426-445`。
- `events_after()` 由 `events(run_id, sequence)` 唯一索引支持：`backend/app/store.py:143-147`、`backend/app/store.py:869-874`。

影响：

- 单用户本地 app 下通常只有 1 个订阅者，风险低。
- 如果后续引入多窗口、恢复订阅、调试面板或 RunTimeline，多订阅者会按 20 次/秒/订阅者放大 SQLite 查询。

建议：

- 当前不重写为 pub/sub。
- 若第 9 轮或后续产品引入多视图订阅，优先考虑：
  - 增加 sleep backoff；
  - 将 active run 的事件 fan-out 放在内存层；
  - 或支持 SSE Last-Event-ID + 较低频补偿轮询。

## 4. 已检查且暂不建议修改的点

### 资源内容编辑的单文件大小边界明确

- inline text resource 上限为 2MB，读写前都检查文件大小：`backend/app/main.py:611-661`。
- payload UTF-8 编码大小也有测试：`backend/tests/test_project_resources.py`。

当前不建议为资源内容读写做流式编辑；PreviewRail 的 inline editor 定位本来就是轻量文本编辑。

### 流式输出有 batching 和 bounded queue

- DeepAgentsAdapter 使用 bounded queue，且流式 delta 按字符/时间批量输出：`backend/app/runtime.py:592-599`、`backend/app/runtime.py:763-815`。
- 这比每 token/每 chunk 直接写 UI 更稳，不建议本轮改动。

### 前端 transcript 暂未引入虚拟列表，但当前不是本轮阻塞项

- `App.tsx` 直接 map `state.conversation.messages` 渲染 transcript：`frontend/src/App.tsx`。
- 对几百条消息可接受；对几千条消息会出现渲染压力。
- 但第 1、5、6 轮更高价值的问题在 Run 状态、context usage 和数据库容量；虚拟列表可作为长会话体验优化，不列为当前 P1/P2。

## 5. 测试/测量建议

1. 后端新增轻量 benchmark 或 pytest 性能哨兵：
   - 1k/5k messages 的 `conversation_detail()`；
   - 1k/5k messages 的 `context_usage()`；
   - 10k files 目录的 tree 第一页/第二页。
2. SQLite 增加 `EXPLAIN QUERY PLAN` 断言或开发脚本，用来验证索引被使用。
3. 前端新增长 transcript smoke：至少覆盖 1k messages 下不会出现明显同步阻塞。

## 6. 建议处理顺序

1. 先优化 context usage：这是用户输入高频路径。
2. 再处理大目录 tree：这是项目真实目录很容易踩到的容量边界。
3. 第 10 轮确定新基准后补 SQLite 索引，避免现在引入迁移包袱。
4. SSE polling 和 transcript virtual list 先记录，等多窗口/RunTimeline/长会话体验进入主线时再处理。
