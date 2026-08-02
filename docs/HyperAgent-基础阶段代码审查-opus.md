# HyperAgent 基础阶段代码审查报告（opus）

> 审查者：Opus
> 日期：2026-08-02
> 范围：仅审查已完成功能代码，不评估未实现设计（Approval UI、MCP、Skill registry、运行时 Lane 化等）。
> 依据：通读 `backend/app/`（main.py / store.py / service.py / runtime.py / models.py 关键区）、`frontend/src/`（Settings.tsx / ResourceContentView.tsx / api.ts / Composer.tsx / ModelPicker.tsx / ModelCapabilityEditor.tsx）与测试套件。

## 总体结论

已完成功能的代码质量整体扎实，架构分层清晰，安全边界与设计文档一致。未发现 critical/high 级缺陷。主要问题集中在测试覆盖的一个结构性缺口，以及几处中低风险的健壮性改进点。

## 安全 — 通过

| 检查项 | 结论 |
|---|---|
| 写令牌中间件 | `require_runtime_write_token` 对 127.0.0.1 上所有非 GET/HEAD/OPTIONS 请求强制校验，用 `secrets.compare_digest` 防时序攻击 |
| CORS | 白名单仅 `localhost:7173` + `tauri.localhost`，本地工具恰当 |
| API key | 仅存 `.env`，SQLite 不落明文；`profile_response` 只回 `configured`/`length` |
| 路径穿越 | `project_resource_path` 统一 `resolve()` + `relative_to(root)`，blob/preview/rename/tree 全部走它 |
| SQL 注入 | 全参数化；动态部分只拼 `?` 占位符，不拼值 |
| 预览源隔离 | `restrict_local_preview_origin` 把 `localhost` 源限制为仅预览资源，隔离 API 面；预览响应带 `nosniff` + CSP |

本地工具的攻击面控制得当，无需改动。

## 数据完整性 — 通过

- 事务原子性：`transaction()` 用 `BEGIN IMMEDIATE` + commit/rollback，多步写入正确包裹。
- 级联删除顺序：`delete_conversation` / `delete_project` 均先删子表（events/approvals/artifacts/runs）再删父表（messages/conversations），符合 FK 依赖（`runs.trigger_message_id → messages`）。
- checkpoint 清理时序：`service.delete_*` 先删 LangGraph checkpoint 再删 Foundation 记录，失败抛 `CheckpointCleanupError` 保留会话可重试。
- profile 删除：`delete_profile` 先把引用它的 `conversations.model_profile_id` 置 NULL 再删，避免 FK 冲突；默认 profile 删除后自动提升替补。
- 模型目录 manual/provider 语义：`replace_models_for_profile`（刷新）保留 `manual` 条目；`delete_model_capability` 幂等且限定范围。

## 正确性 — 通过

- 前端 `addModelId` / `removeModelId`：去重正确，删除时 `nextModel` 在变更前基于当前目录计算，自动改选逻辑正确。
- `ResourceContentView` 拖拽：`endPan` 释放 pointer capture，ResizeObserver 断开，无泄漏。
- `runtime.py` 流式 worker：`run_coroutine_threadsafe` 带超时与 `consumer_detached` 检查，取消时正确退出。

## 发现清单（按严重性）

### ~~MEDIUM-1：HTTP API 层在当前环境无可通过的集成测试~~ —— 已作废（审查失误）

> 更正（2026-08-02）：此条结论错误，予以作废。当初记录的「38 失败」是因为用**全局 `C:\Python313`**（被无关的 `fastmcp-slim`/`transformers` 污染，starlette 被顶到 1.3.1）运行了 pytest。在项目自有 venv（`backend/.venv`，fastapi 0.140.0 / starlette 0.52.1 / langgraph-checkpoint-sqlite 3.1.0）中实测 **139 passed**。HTTP 路由层测试（project_resources、写令牌、路径穿越等）实际存在且通过。这是审查执行失误，非代码或环境缺陷。

### MEDIUM-2（降级为 LOW）：新建 profile + 手动加模型的交叉点无直接断言

- 文件：`frontend/src/Settings.tsx` `addModelId`（未保存 profile 分支写本地 catalog）
- 复核后更正：两半路径其实**都已单独测试**——「新建 profile + 刷新拉取 → 保存落 `discovered_models`」（Settings.test.tsx:67）与「已保存 profile + 手动加模型」（Settings.test.tsx:102）。仅它们的**交叉点**（新建未保存 profile + 手动加模型 → 保存落库）无单独断言。
- 影响：低。核心机制已被两条已测路径覆盖，交叉点回归风险有限。
- 建议：可选补一个交叉点测试。非阻塞。

### LOW-1：`cancel_run` 对同步流的中断是尽力而为

- 文件：`runtime.py:206` `cancel_run`
- 现象：取消靠关闭该 Run 的 http_client 打断同步 `agent.stream()`；旧 worker 在真正退出前仍可能短暂持有 `thread_id` 锁。
- 影响：低——`cancel_event` 在流循环内也会被检查，且 `service.cancel` 会 `await task`。与《运行时生命周期》文档中「暂缓的 Lane 化」已知项一致，非新缺陷。
- 建议：保持现状；待运行时 Registry（R1/R2）实施时一并解决。

### LOW-2：`_on_execute_done` 在 done-callback 内 `create_task`

- 文件：`service.py:397`
- 现象：done 回调里 `asyncio.get_running_loop().create_task(...)` 启动下一个排队 Run。
- 影响：低——done 回调运行在事件循环线程内，`get_running_loop()` 可用；但新任务未被持有引用，异常仅进事件循环默认处理。
- 建议：可选——保留对该 task 的弱引用或加 `add_done_callback` 记录异常。非必须。

## 测试现状（已更正）

- 前端：74 个测试全绿（vitest）。
- 后端：**139 个测试全绿**（`backend/.venv/Scripts/python.exe -m pytest`），含 HTTP 路由层、runtime adapter、store、compaction 等。
- 注意：跑后端测试须用项目 venv，勿用全局 `C:\Python313`（被无关包污染，会误报失败）。

## 收尾动作（更正后）

经校正，本阶段无必须处理的阻塞项。可选：

1. （可选）补新建 profile + 手动加模型交叉点的前端测试。
2. （可选，1 行）清理 `useRunLifecycle.ts:125` 冗余条件。
3. LOW-1 归入运行时治理阶段，现在不动。
