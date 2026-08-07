# HyperAgent 代码审查：第 8 轮 — 文档与实现对齐

日期：2026-08-07

本轮检查 README、当前实现快照、设计文档、运行命令、API/持久化说明与当前代码是否对齐。判断标准不是“文档是否覆盖一切”，而是差异是否会误导开发、测试、使用或后续决策。

本轮只记录文档和实现之间有实际影响的差异；历史设计稿中尚未实现的目标，不作为代码缺陷。

## 1. 检查范围

主要对照文件：

- `README.md`：本地运行、验证命令、当前实现概览。
- `docs/HyperAgent-当前实现与持久化边界.md`：事实快照、数据边界、后续守门。
- `docs/HyperAgent-代码审查维度计划.md` 与第 2-7 轮审查报告：当前审查口径。
- `backend/app/main.py`：Runtime API、数据根、写令牌、敏感读取、SSE。
- `backend/app/store.py`：SQLite schema、启动迁移、删除语义。
- `frontend/src/api.ts`：前端实际 API 消费与运行时地址。
- `frontend/package.json`、`backend/pyproject.toml`、`.gitignore`：验证脚本、依赖与仓库卫生。

辅助工具：

- GitNexus `query` 用于定位文档/Runtime/API/持久化相关入口；结论以源码和文档逐项核对为准。

## 2. 总体结论

文档整体质量不错，尤其是“当前实现与持久化边界”明确说明了当前是本机个人工作流、浏览器/Tauri 只走 HTTP/SSE、`thread_id` 不作为 UI API 合同、`canonical_path` 迁移放到 S6。这些边界与当前代码基本一致。

本轮发现的主要问题不是设计文档方向错误，而是 README 和事实快照有几处会影响实际执行的滞后：

- README 的验证命令会让开发者在错误工作目录下运行 pytest，和第 7 轮实跑结论不一致。
- 当前实现快照的“最近更新至”提交仍停在旧基线，容易弱化它作为事实快照的可信度。
- README 的本地运行说明没有明确当前真实数据根、`HYPERAGENT_DATA_DIR` 隔离方式和敏感 API key reveal 的安全边界。
- 设计文档已有大量未来 API/事件方案，但当前 README 没有明确“哪些是当前可用 API，哪些是未来合同”，容易让后续实现者误读。

## 3. 发现的问题

### D-1：README 的后端验证命令与实际可靠门禁不一致

优先级：P2  
置信度：高  
建议处理：当前修复

证据：

- README 当前建议在仓库根目录执行 `python -m pytest backend/tests -q`：`README.md:47-55`。
- 后端 pytest 配置位于 `backend/pyproject.toml`，`testpaths = ["tests"]`：`backend/pyproject.toml:19-20`。
- 第 7 轮已实跑确认：从 `backend` 目录执行项目 venv pytest 通过；从仓库根直接执行容易误收集根目录 `test-tmp*` 并失败。
- `.gitignore` 已说明根目录存在被忽略的本地测试输出目录：`.gitignore:10-16`。

影响：

- 新开发者或审查者按 README 跑测试，可能得到与真实门禁相反的结果。
- 这不是单纯文档瑕疵：旧审查曾因错误 Python/工作目录产生误判，第 7 轮已经把它列为质量门禁问题。

建议：

- README 的后端验证命令改成明确 cwd，例如：
  - `cd backend`
  - `.venv\\Scripts\\python.exe -m pytest -q`
- 或新增根级 `scripts/check.ps1` / CI workflow，把后端、前端 test/build、可选 Tauri smoke 的正确命令固化。
- README 不必展开测试哲学，只要避免误导执行路径即可。

### D-2：当前实现事实快照的基线日期和提交号滞后

优先级：P2  
置信度：高  
建议处理：当前修复

证据：

- `docs/HyperAgent-当前实现与持久化边界.md` 声称“最近更新至 `bcce8f6`（2026-08-05）”：`docs/HyperAgent-当前实现与持久化边界.md:5-9`。
- 当前审查基线已经是 `54461ea`，GitNexus status 也显示索引 commit 为 `54461ea` 且 up-to-date。
- 该文档第 4 节描述了当前已完成项，包括权限管理、工具挂载、Approval/resume 链路、Tauri 开发壳等：`docs/HyperAgent-当前实现与持久化边界.md:68-82`。

影响：

- 文档内容大体对，但“最近更新至”停在旧提交，会让后续审查者不确定它是否覆盖当前权限/runtime 变更。
- 该文档被 README 明确作为“complete factual storage and contract boundary”的入口：`README.md:17`，因此基线滞后比普通设计文档更容易误导。

建议：

- 更新该事实快照的基线提交和日期。
- 若不想频繁改提交号，可改成“事实优先级：当前代码 > 本文；本文最后人工复核日期为 …”，避免每次提交都造成文档陈旧。

### D-3：README 没有说明测试/开发应使用隔离数据根

优先级：P2  
置信度：中高  
建议处理：当前修复或短期补齐

证据：

- 后端默认数据根来自 `HYPERAGENT_DATA_DIR`，否则使用 `Path.home() / ".hyperagent"`；实际状态目录为 `DATA_ROOT / "hyperagent"`：`backend/app/main.py:44-48`。
- README 只说明 API key 写入 `%USERPROFILE%\.hyperagent\hyperagent\.env`：`README.md:45`，但没有告诉开发者如何用 `HYPERAGENT_DATA_DIR` 隔离临时数据。
- Tauri smoke 已经用 `HYPERAGENT_DATA_DIR` 创建隔离 Runtime：`frontend/scripts/tauri-smoke.mjs:92-101`。

影响：

- 本项目仍处于未发布测试阶段，用户也已明确“现有工程和会话都是测试用的，可以建立新基准”。这时 README 应鼓励测试用隔离数据根，避免把 smoke/审查数据混入真实 `%USERPROFILE%\.hyperagent`。
- 后续第 10 轮如果要清理旧测试数据，也需要文档先区分“默认本机数据”和“临时审查/测试数据”。

建议：

- 在 README 的运行或验证段补一句：测试/审查建议设置 `HYPERAGENT_DATA_DIR` 到临时目录；默认目录才是 `%USERPROFILE%\.hyperagent\hyperagent`。
- 不要在 README 里提供删除命令；清理动作应放到第 10 轮明确清单后执行。

### D-4：敏感 API key reveal 的产品边界在 README 中过轻

优先级：P3  
置信度：高  
建议处理：随第 2 轮安全修复一起补文档

证据：

- README 写明“saved key may be explicitly revealed in the local settings UI”：`README.md:45`。
- 当前后端确实提供 `GET /model-profiles/{profile_id}/api-key` 返回明文 key：`backend/app/main.py:968-972`；前端通过 `api.profileApiKey()` 消费该端点：`frontend/src/api.ts:179-184`。
- 第 2 轮已把该端点与 Host/DNS rebinding 链路合并为敏感边界风险。

影响：

- “可显式 reveal”本身是产品功能，但 README 没有说明它是本机信任边界内的敏感操作，也没有提示它依赖 Runtime 本机防护。
- 单独看 README，容易低估此功能对 S-1 修复优先级的依赖。

建议：

- README 不需要写攻击链，但应明确：显示/复制 API key 只适用于可信本机 Runtime；修复 Host/write-token 边界前，这属于敏感本机能力。
- 最好等第 2 轮安全修复落地后，再把 README 文案定稿。

### D-5：未来设计 API 与当前可用 API 的边界缺少统一索引

优先级：P3  
置信度：中  
建议处理：记录待办；不要现在大写 API 文档

证据：

- 当前可用 API 集中在 `frontend/src/api.ts`：项目、会话、资源、Run/SSE、模型配置、context settings、application settings、权限策略等：`frontend/src/api.ts:142-205`。
- 未来设计文档包含目标 API，如 `GET /runs/{id}/events?after={sequence}`、typed event parser、capability/approval routes 等：`docs/HyperAgent-通用Agent能力运行时详细设计.md`。
- 当前实际 SSE route 是 `GET /runs/{run_id}/events`，没有 `after` 参数；服务端直接 streaming `event.kind`：`backend/app/main.py:875-881`。

影响：

- 对当前内部开发尚可接受；但如果后续多人/多 Agent 并行推进，很容易把设计目标误当成当前合同。
- 这会放大第 4 轮 API 契约问题和第 7 轮测试门禁问题。

建议：

- 暂不写庞大 OpenAPI 文档。
- 增加一个简短“当前 Runtime API 清单”或 README 小节，明确“当前可用”和“设计中”的边界；自动生成更好。

## 4. 已检查且对齐较好的点

- README 对当前 local-first、非托管多用户服务的描述与代码一致：后端监听 `127.0.0.1:8765`，前端默认 API 也是 `http://127.0.0.1:8765`：`README.md:7`、`README.md:26`、`frontend/src/api.ts:1`。
- 当前实现快照对两个 SQLite 文件、`.env`、localStorage 的边界描述与代码一致：`docs/HyperAgent-当前实现与持久化边界.md:29-48`、`backend/app/main.py:44-48`、`backend/app/runtime.py:396-405`。
- `canonical_path` 不扩展为通用合同、`thread_id` 不返回 UI API 的守门口径清晰：`docs/HyperAgent-当前实现与持久化边界.md:54-57`、`docs/HyperAgent-当前实现与持久化边界.md:88-93`。
- Tauri 仍是开发壳、尚未可分发的说明与 README 一致：`README.md:37-43`。

## 5. 建议处理顺序

1. 先修 README 验证命令，这是最容易造成误判的文档问题。
2. 更新当前实现快照的基线信息。
3. 补 `HYPERAGENT_DATA_DIR` 隔离说明。
4. 等第 2 轮安全修复后，再一起调整 API key reveal 文案。
5. API 清单先轻量化，不做完整文档工程。
