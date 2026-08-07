# HyperAgent 代码审查：第 7 轮 — 测试、可观测性与质量门禁

日期：2026-08-06

本轮检查关键状态和错误路径是否有单元、集成或端到端证据，是否覆盖并发/取消/恢复等边界；同时检查日志、关联 ID、错误分类、指标、诊断信息、启动校验和 CI 门禁是否足以定位故障。

本轮执行了当前本地门禁命令作为证据，但不修改源码和配置。

## 1. 检查范围

主要对照文件：

- `backend/pyproject.toml`、`backend/tests/*`：后端 pytest 配置和测试覆盖。
- `frontend/package.json`、`frontend/vitest.config.ts`、`frontend/src/__tests__/*`：前端 test/build 脚本和测试覆盖。
- `frontend/scripts/tauri-smoke.mjs`：Tauri/native preview smoke。
- `backend/app/main.py`、`backend/app/service.py`、`backend/app/runtime.py`、`backend/app/store.py`：日志、错误分类、健康检查。
- `README.md`、`docs/*`：门禁命令和测试基线说明。

本轮实际执行结果：

- 后端正确目录：`backend/.venv/Scripts/python.exe -m pytest -q` from `backend`：`159 passed in 12.46s`。
- 前端：`npm.cmd test -- --run` from `frontend`：`16 files / 96 tests passed`，但进程输出了多条 `ECONNREFUSED 127.0.0.1:8765`。
- 前端 build：`npm.cmd run build` from `frontend`：通过；Vite 报告单 chunk `539.47 kB`，超过默认 500 kB warning。
- 从仓库根目录直接执行 `backend/.venv/Scripts/python.exe -m pytest -q`：失败，pytest 误收集根目录 `test-tmp*` 并触发权限错误。

## 2. 总体结论

测试资产比一般早期项目扎实：后端覆盖 Store、Runtime、取消、compaction、资源 API、模型配置、安全边界；前端覆盖 App、API、PreviewRail、Settings、Composer、ContextUsage、RunLifecycle 等；Tauri smoke 脚本也已经具备真实桌面路径验证能力。

主要缺口不在“没有测试”，而在门禁组合还不够产品化：

- 根目录没有 CI workflow 或统一质量命令。
- 后端测试命令对工作目录敏感，错误工作目录会产生误报。
- 前端 vitest 成功退出但仍有真实网络连接噪声。
- 错误可观测性缺少稳定错误码/请求关联 ID，定位跨前后端问题仍依赖文本和日志。

## 3. 发现的问题

### Q-1：缺少根级 CI / 一键质量门禁，当前测试容易“跑对了才可信”

优先级：P2  
置信度：高  
建议处理：当前补齐

证据：

- 仓库根目录没有 `.github` workflow。
- 后端测试配置在 `backend/pyproject.toml`，`testpaths = ["tests"]`：`backend/pyproject.toml`。
- 从仓库根目录直接执行 `backend/.venv/Scripts/python.exe -m pytest -q` 会误收集根目录 `test-tmp`、`test-tmp-final`、`test-tmp-responses`，并因权限错误失败。
- 从 `backend` 目录执行同一 venv 的 pytest 则 `159 passed`。
- 前端脚本存在 `test`、`build`、`smoke:tauri`：`frontend/package.json`。

影响：

- 审查和开发人员很容易因为运行目录不同得到相反结论。
- 目前没有 CI 作为“真相源”来统一后端 venv、前端 test/build、Tauri smoke 的执行方式。
- 这类误报已经在旧审查文档中出现过，说明不是纯理论风险。

建议：

- 增加根级质量脚本，例如：
  - backend：`cd backend && .venv/Scripts/python.exe -m pytest -q`
  - frontend：`cd frontend && npm.cmd test -- --run && npm.cmd run build`
  - 可选：`cd frontend && npm.cmd run smoke:tauri`
- 增加 CI workflow 或至少一个 `scripts/check.ps1`，把正确 cwd 固化。
- 把根目录临时目录 `test-tmp*` 加入 pytest ignore 或统一迁移到明确的 ignored workspace。

### Q-2：前端测试通过但输出真实 Runtime 连接失败噪声

优先级：P2  
置信度：高  
建议处理：当前修复

证据：

- `npm.cmd test -- --run` 报告 `16 passed / 96 passed`，退出码为 0。
- 同一输出末尾出现多条 `Error: connect ECONNREFUSED 127.0.0.1:8765`。
- 前端 API 默认指向 `http://127.0.0.1:8765`：`frontend/src/api.ts:1`。

影响：

- 测试门禁“绿”但存在真实网络请求泄漏，说明至少有异步调用没有完全 mock/await/消化。
- 这会掩盖真正的未处理异步错误，也会让 CI 日志变脏。
- 如果本机刚好有 Runtime 在 8765 端口运行，测试还可能被真实外部状态污染。

建议：

- 在 `src/test-setup.ts` 或 vitest setup 中默认拦截所有未 mock 的 `fetch`，未匹配请求直接 fail。
- 对确实需要 Runtime 的测试改为显式 mock 或单独 smoke。
- 将 “test 通过但有 unhandled network error” 作为失败条件。

### Q-3：关键错误路径仍缺少回归测试，前几轮发现的问题没有被门禁锁住

优先级：P2  
置信度：高  
建议处理：随修复补测试

证据：

- 第 4 轮临时验证发现 `PUT /projects/{id}/permission-policy` 部分显式字段返回 500；现有测试只覆盖 preset 和完整显式字段成功路径：`backend/tests/test_project_lifecycle.py`。
- 第 4 轮发现 missing conversation send 返回 409；现有测试覆盖 archived conversation 返回 409，但未覆盖 missing conversation send。
- 第 4/5 轮发现 missing run SSE 和前端 SSE transient error 语义缺口；现有测试覆盖 cancel missing/finished 和多订阅者持久流，但没有覆盖 SSE route missing 或前端 `onerror` 重连策略。
- 第 5 轮复用第 1 轮结论：active Chat 重新打开和 `finishRun()` 失败兜底没有被充分锁住。

影响：

- 当前测试面广，但几个真正影响用户状态恢复和 API 契约的问题仍能进入主线。
- 这些都是小型、可定位的测试，不需要大 E2E 才能覆盖。

建议：

- 把第 4-6 轮每个 P1/P2 修复都绑定一条最小回归测试。
- 不建议新建庞大的 contract 测试矩阵；优先补失败路径和状态恢复路径。

### Q-4：错误可观测性主要依赖文本，缺少稳定 error code / request correlation

优先级：P3  
置信度：中高  
建议处理：记录待办；产品化前收敛

证据：

- API 多数错误直接 `HTTPException(status, str(exc))` 或文本 detail：`backend/app/main.py`。
- 日志使用模块 logger，并在关键异常处 `logger.exception` / `logger.warning`：`backend/app/service.py`、`backend/app/runtime.py`、`backend/app/store.py`。
- 没有发现 HTTP request id / correlation id / stable error code 的统一中间件。
- Runtime events 有 `run_id` 作为自然关联键，但 HTTP API 错误没有统一携带它。

影响：

- 本地开发时够用；但当用户报告“Chat 卡住 / 发送失败 / preview 失败”时，只靠文本 detail 很难跨前端 notice、后端日志和持久 Run 对齐。
- 第 4 轮的 404/409 混淆、第 5 轮的 SSE 收尾失败，都说明错误分类和诊断信息会影响恢复策略。

建议：

- 先为核心错误路径引入稳定 code，例如 `conversation_not_found`、`run_not_found`、`run_conflict_active`、`resource_stale_revision`。
- 为每个 Run 相关 HTTP/SSE 日志携带 `conversation_id`、`run_id`；普通 HTTP 请求可增加 request id。
- 不需要马上引入指标系统；先把错误结构化到足以定位即可。

### Q-5：前端 build 通过但主 chunk 超过默认 warning 阈值

优先级：P3  
置信度：高  
建议处理：记录待办

证据：

- `npm.cmd run build` 通过。
- Vite/Rolldown warning：`dist/assets/index-*.js 539.47 kB`，超过默认 500 kB。

影响：

- 当前本地桌面应用不一定受网络下载影响。
- 但 chunk warning 是真实门禁信号，说明未来如果引入更多 preview、markdown、Tauri 和 DnD 依赖，首屏包会继续增长。

建议：

- 暂不把它列为阻塞。
- 第 9 轮或后续 UI 优化时考虑 Settings/Preview/markdown 渲染动态拆分。

## 4. 已检查且表现较好的点

- 后端测试覆盖广，当前正确命令下 159 passed。
- 前端测试覆盖广，当前 96 passed。
- Tauri smoke 脚本覆盖真实桌面壳、Runtime、native preview、隔离、链接、复用和关闭路径：`frontend/scripts/tauri-smoke.mjs`。
- 后端 logging 已覆盖 service/runtime/store/API 的关键异常点。
- 取消、并发、多 SSE 订阅和 runtime dependency 冷启动已有针对性测试。

## 5. 建议处理顺序

1. 先建立一键质量门禁/CI，固定正确 cwd 和命令。
2. 收敛前端测试的未 mock 网络请求，让测试日志真正安静。
3. 跟随第 4-6 轮修复补最小回归测试。
4. 产品化前增加错误 code / request correlation；不急于引入完整 metrics。
