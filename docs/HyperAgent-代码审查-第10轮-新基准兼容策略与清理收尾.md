# HyperAgent 代码审查：第 10 轮 — 新基准、兼容策略与清理收尾

日期：2026-08-07

本轮按照当前项目状态做收尾：项目尚未发布，现有工程、会话和本机数据按测试数据处理，因此不把历史兼容作为默认承诺。本轮目标是给出“建立新基准”的清单和边界，而不是执行迁移、删除或源码清理。

本轮不执行任何破坏性动作，不删除数据，不改源码。

## 1. 检查范围

主要对照文件：

- `backend/app/main.py`：默认数据根、Runtime 状态目录、API key `.env`。
- `backend/app/store.py`：当前 schema、启动迁移、旧字段 drop、开发期 catalog 重建、删除语义。
- `backend/app/runtime.py`：LangGraph checkpoint 文件、thread 删除、effective context cache。
- `frontend/scripts/tauri-smoke.mjs`：隔离数据根和 smoke 临时数据。
- `.gitignore`：测试输出、构建产物、GitNexus、pnpm store 等仓库卫生。
- 第 2-9 轮审查报告：需要纳入新基准前的收尾问题。

辅助工具：

- GitNexus `query` 用于定位迁移、schema、checkpoint、测试数据相关入口；结论以源码和文件状态为准。

## 2. 基准选择

建议采用“重建基准”作为默认策略：

- 当前未正式发布，不承诺旧本机会话/测试数据库的长期兼容。
- 保留代码中必要的开发期兼容逻辑，直到完成一次干净数据根验证。
- 完成第 2-9 轮 P1/P2 修复后，建立新的空数据目录、schema、fixture、测试命令和文档基线。
- 对确实想保留的开发数据，只做一次性导出/备份，不因此引入产品级迁移层。

这符合用户已确认的约束：现有工程和会话都是测试用，可以以当前建立新基准；兼容和迁移统一放到最后一轮处理。

## 3. 发现的问题 / 收尾项

### C-1：迁移逻辑是开发期“自愈式”而非明确版本迁移，适合新基准后收敛

优先级：P2  
置信度：高  
建议处理：建立新基准时清理或固化

证据：

- `Store.migrate()` 直接执行 `CREATE TABLE IF NOT EXISTS`，随后按列存在性进行 `ALTER TABLE`：`backend/app/store.py:85-190`、`backend/app/store.py:196-240`。
- 没有 `PRAGMA user_version` 或独立 migrations 目录。
- 代码会直接 drop 旧列 `model_profiles.context_window`、`output_token_reserve`：`backend/app/store.py:168-169`、`backend/app/store.py:248-251`。
- `_migrate_model_catalog()` 对不符合当前结构的 `model_catalog` 直接 `DROP TABLE` 并重建，注释也说明是丢弃开发期 URL-scoped catalog：`backend/app/store.py:253-288`。

影响：

- 对未发布项目，这是务实的；能把开发数据库拉回当前形态。
- 但一旦进入发布或保留用户数据阶段，启动时隐式 drop/recreate 就不可接受。
- 第 6 轮还建议在新基准后补索引；如果继续用无版本自愈迁移，后续很难判断哪些 schema 是新基准必需、哪些是历史残留。

建议：

- 以第 10 轮为界，先决定新基准 schema。
- 如果选择重建基准：清空/备份测试数据后，把迁移逻辑收敛为“创建当前 schema + 少量安全默认修复”，删除开发期 drop/recreate 分支。
- 如果选择保留开发数据：只写一次性导出/导入脚本，不引入完整产品迁移层。

### C-2：默认本机数据根与测试隔离路径需要正式分层

优先级：P2  
置信度：高  
建议处理：当前文档补齐；清理前必须确认

证据：

- 默认数据根为 `Path.home() / ".hyperagent"`，实际状态目录为 `DATA_ROOT / "hyperagent"`：`backend/app/main.py:44-48`。
- README 说明 API key 在 `%USERPROFILE%\.hyperagent\hyperagent\.env`：`README.md:45`。
- smoke 使用 `HYPERAGENT_DATA_DIR` 隔离数据根：`frontend/scripts/tauri-smoke.mjs:92-101`。
- `.gitignore` 已忽略根目录 `test-tmp*`、`.tmp`、`output`、`.playwright-cli` 等本地测试目录：`.gitignore:10-16`。

影响：

- 当前有“真实默认数据”和“测试隔离数据”两种路径，但 README 未明确建议测试使用隔离路径。
- 新基准清理如果不先列出实际数据根，可能误删用户仍想保留的默认目录。

建议：

- 清理前只列清单，不执行删除：
  - 默认数据：`%USERPROFILE%\.hyperagent\hyperagent\foundation.sqlite3`
  - 默认 runtime checkpoint：`%USERPROFILE%\.hyperagent\hyperagent\runtime\langgraph.sqlite3`
  - 默认 secrets：`%USERPROFILE%\.hyperagent\hyperagent\.env`
  - 仓库测试目录：`test-tmp/`、`test-tmp-final/`、`test-tmp-responses/`、`.tmp/`、`output/`、`.playwright-cli/`
- 后续如果要清理，应先备份或明确用户选择，尤其是 `.env`。

### C-3：LangGraph checkpoint 是独立持久化面，不能只清 Foundation SQLite

优先级：P2  
置信度：高  
建议处理：纳入新基准清理清单

证据：

- 当前实现文档说明业务库为 `foundation.sqlite3`，LangGraph checkpoint 为 `runtime/langgraph.sqlite3`：`docs/HyperAgent-当前实现与持久化边界.md:29-48`。
- Runtime adapter 删除 thread 时操作 `runtime/langgraph.sqlite3`，并调用 `checkpointer.delete_thread(thread_id)`：`backend/app/runtime.py:388-407`。
- Store 删除 conversation/project 只删 Foundation 业务记录和 `runtime_bindings`；conversation 删除注释明确 checkpoint 删除属于 `RuntimeService`：`backend/app/store.py:627-645`。

影响：

- 如果第 10 轮只重建 `foundation.sqlite3`，旧 LangGraph checkpoint 可能继续残留。
- 如果只删 checkpoint，不删 Foundation `runtime_bindings`，会留下无法恢复的运行时绑定。

建议：

- 新基准清理要把两个 SQLite 作为一组处理。
- 若采用空基准，推荐新建全新 `HYPERAGENT_DATA_DIR` 验证，而不是在默认目录上局部删除文件。
- 如果要保留部分会话，必须按 `runtime_bindings` thread_id 成对导出/清理，不手工改 checkpoint 表。

### C-4：运行时内存缓存和锁无需迁移，但容量预期应随新基准明确

优先级：P3  
置信度：中高  
建议处理：记录容量边界；不单独重构

证据：

- `DeepAgentsAdapter` 持有 `_thread_locks`、`_active_clients`、`_effective_context_cache`：`backend/app/runtime.py:351-359`。
- `delete_thread()` 会清理对应 effective context cache：`backend/app/runtime.py:388-407`。
- 第 5 轮已记录 `RuntimeService` conversation locks 会按 Chat 数量保留到删除时清理。

影响：

- 这些不是磁盘迁移问题，不需要放到 schema 兼容中处理。
- 但如果决定保留大量测试 Chat，运行时进程内 metadata 会随会话数量增长。

建议：

- 重建基准后将容量预期写清楚：本机个人应用的默认目标是少量项目、有限活跃 Chat，不承诺无限会话常驻。
- 如果后续做长期会话保留，再补 TTL/弱引用/指标，而不是当前为理论上限重构。

### C-5：依赖版本 `"latest"` 应作为新基准固化的一部分

优先级：P2  
置信度：高  
建议处理：建立新基准前修复

证据：

- `frontend/package.json` 中 `@vitejs/plugin-react`、`react`、`react-dom`、`typescript`、`vite`、`@types/react`、`@types/react-dom` 使用 `"latest"`：`frontend/package.json:19-26`、`frontend/package.json:33-34`。
- 第 7 轮已经把质量门禁的可复现性列为问题。

影响：

- 新基准不只是数据基准，也应包括可复现依赖基准。
- 未固定版本会让后续审查和测试结果随安装时间变化。

建议：

- 在正式建立新基准前，把 `"latest"` 固定为当前 lockfile 实际解析版本。
- 这属于代码/配置改动，当前轮只记录，不执行。

## 4. 可清理/保留清单

以下只作为后续清理计划，不在本轮执行：

### 默认建议保留或备份后再处理

- `%USERPROFILE%\.hyperagent\hyperagent\.env`：包含模型 API key，必须先确认。
- `%USERPROFILE%\.hyperagent\hyperagent\foundation.sqlite3`：业务测试数据，可作为导出候选。
- `%USERPROFILE%\.hyperagent\hyperagent\runtime\langgraph.sqlite3`：checkpoint 测试数据，需与 Foundation binding 成对处理。

### 可视为测试/生成物候选

- 仓库根：`test-tmp/`、`test-tmp-final/`、`test-tmp-responses/`、`.tmp/`、`output/`、`.playwright-cli/`。
- 前端生成物：`frontend/dist/`、`frontend/tsconfig.tsbuildinfo`。
- 后端缓存：`backend/.pytest_cache/`、`backend/**/__pycache__/`。
- 依赖缓存：`frontend/node_modules/`、`.pnpm-store/`。
- GitNexus 索引：`.gitnexus/`，不要随意删；若删需重新 analyze。

这些路径已大多被 `.gitignore` 覆盖：`.gitignore:1-20`。

## 5. 新基准验收建议

建立新基准前，建议先完成前几轮 P1/P2 中最影响基准稳定性的项：

1. 第 2 轮：Host/write-token 安全边界。
2. 第 4 轮：permission-policy 显式字段 500、missing conversation send 404/409 语义。
3. 第 5 轮：SSE transient error 与 finishRun 兜底。
4. 第 6 轮：context usage 高频全量估算、大目录 tree 策略、SQLite 常用索引。
5. 第 7 轮：根级一键质量门禁、前端测试未 mock 网络噪声。
6. 第 8 轮：README 验证命令与数据根说明。
7. 第 9 轮：键盘排序、Project 删除确认一致性。

然后用隔离数据根跑一遍：

- 后端 pytest：从 `backend` cwd 使用项目 venv。
- 前端 test/build。
- 可选 Tauri smoke：使用隔离 `HYPERAGENT_DATA_DIR`。
- 打开空数据目录，创建项目、Chat、Run、权限策略、模型配置、资源预览，确认 schema 和 UI 都以新基准为准。

## 6. 最终收尾判断

当前不建议为旧测试数据设计完整迁移层。更高价值路线是：

1. 先修影响安全、状态恢复、门禁和容量的 P1/P2。
2. 使用隔离数据根建立新空基准。
3. 固化 schema、依赖版本、README 命令和质量门禁。
4. 对默认本机目录只做“备份/确认后清理”，不在审查报告中直接删除。

这样既符合未发布阶段的现实，也避免把测试期历史包袱变成长期产品复杂度。
