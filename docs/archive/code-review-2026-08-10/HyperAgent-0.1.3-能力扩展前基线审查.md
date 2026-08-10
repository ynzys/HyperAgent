# HyperAgent 0.1.3 能力扩展前基线审查

审查时间：2026-08-10
审查基线：`v0.1.0..HEAD`
当前版本：`0.1.3`
当前提交：`63e91c6 chore: release v0.1.3 第二优先级加固`

## 结论

未发现阻止进入第三优先级能力扩展的 P0/P1 问题。`0.1.3` 可以作为下一阶段的基础版本，但第三优先级第一刀应先做小范围合同收口，而不是直接接入更多 Skill/MCP 能力。

GitNexus 对 `v0.1.0..HEAD` 的变更面给出 `critical`，原因是本阶段横跨 Runtime、Store、API、Provider 和 Tauri 启动底座，共 44 个文件、400 个变更符号、99 个受影响对象。这是符合预期的基础架构变更风险，不等价于发现了阻断性缺陷。

## 债务处理记录

2026-08-10 本轮已处理本审查列出的能力扩展前置债务：

- 前端 `Run` 类型已删除 raw `capability_snapshot` / `permission_policy` 字段，只消费稳定 `capability_summary`。
- 后端公开 `RunSummary` 已新增 `run_capability_summary.v1` 投影，内部 `capability_snapshot_json` 继续保留为 Store/Runtime 审计结构。
- Run SSE 合同已预留稳定 side-effect 事件名：`tool.started`、`tool.completed`、`tool.failed`、`approval_required`、`approval_resolved`、`capability.snapshot.updated`。
- 已补充后端 API/模型合同测试和前端 API/parser 测试。
- 手测发现 Reject 工具审批后会继续 resume 同一个 Run，导致模型可反复申请同一工具；已调整为 Reject 终止当前 Run，标记为 `interrupted` / `tool_rejected`，并持久化 `approval_resolved` 后结束 SSE。

## 已验证的稳定面

- Runtime / Store：Run 创建会冻结模型快照、能力快照和权限策略；`run_capability_snapshots` revision 会持久化，审批恢复会更新快照。
- API 合同：公开 `RunSummary` 不暴露 `model_snapshot`、`capability_snapshot`、`permission_policy`、`conversation_id` 等内部字段。
- Provider：OpenAI-compatible、Anthropic、Gemini 已统一到 provider/protocol/transport 的规范化模型；原生 provider 使用 `provider_native` 占位协议，OpenAI-compatible 仍保留 `chat_completions` / `responses`。
- Model discovery：三类 provider 都有独立 discovery 路径；Anthropic 原生只按 `{base_url}/v1/models` 探测，探测不到时提示手动输入，不做 DeepSeek 等特殊 fallback。
- 权限与事件：项目权限会在 Run 创建时快照化；Deep Agents native tool interrupt、local_shell policy guard、审批通过/拒绝/恢复路径已有覆盖。
- 桌面底座：启动脚本、日志/数据目录、运行时端口、isolated smoke 入口已经产品化到可验证路径。

## 发现与建议

### P2：前端 Run 类型仍残留内部字段

后端公开合同已经收口到 `RunSummary`，测试也断言公开 payload 不包含 `capability_snapshot` / `permission_policy`。但 `frontend/src/api.ts` 的 `Run` 类型仍保留这两个可选字段。当前未被业务代码实际消费，不构成运行时 bug；但它会诱导后续 UI 在第三优先级中重新依赖内部结构。

建议：第三优先级启动时先删除前端 `Run` 类型里的内部字段；如果 UI 需要展示能力或权限，应新增显式 public projection，例如 `RunCapabilitySummary`，不要透传内部 snapshot JSON。

### P2：Capability snapshot 已持久化，但 public projection 还没固定

`CapabilitySnapshotV1` 已经版本化并随 Run 持久化；这很好。但下一阶段如果要展示 workspace/MCP/Skill 能力，不应直接把内部 `capability_snapshot_json` 暴露给前端。

建议：能力扩展第一步定义前端可消费的稳定字段，例如 capability id、display name、permission preset、approval mode、tool count、snapshot revision/hash。内部 snapshot 继续作为 Store/Runtime 审计结构。

### P2：Side-effect / MCP 事件语义需要先定名

当前 `RuntimeEvent.kind` 后端允许未来字符串，前端只对已注册事件源建 listener。这对兼容性友好，但接 Skill/MCP 后，如果新增 tool/MCP 事件没有统一命名和 UI 入口，可能出现“后端有事件、前端无感知”的隐性问题。

建议：在接第一个真实 MCP capability 前，先固定 side-effect 事件最小集合，例如 `tool.started`、`tool.completed`、`tool.failed`、`approval.required`、`approval.resolved`、`capability.snapshot.updated`，并明确哪些进入会话区、哪些进入审计/Timeline。

### P3：`/health` 暴露本地路径，当前可接受但要守住 local-only 假设

`/health` 返回 data/log/db/runtime 路径，对当前本机桌面调试很有价值；同时 Host 白名单和写令牌已经加固。若未来允许 LAN 或远程访问，应把路径型诊断收窄到本地 diagnostics 或开发模式，避免把本机路径作为通用公开健康信息。

### P3：自动 route shape 覆盖不足

GitNexus `shape_check` 当前没有找到同时具备响应 shape 与前端 consumer 的路由对，说明自动化 shape 漂移检测还不能依赖。现有手写合同测试覆盖了关键 Run/API 路径，但第三优先级新增 API 时应同步补充后端合同测试和前端 API parser 测试。

## 验证结果

- `git diff --stat v0.1.0..HEAD`：44 files changed，2638 insertions，335 deletions。
- `gitnexus detect_changes --compare v0.1.0`：400 changed symbols，99 affected，risk `critical`（符合核心架构改造范围）。
- `backend`: `python -m pytest -q`：238 passed。
- `frontend`: `pnpm vitest run src/__tests__/Settings.test.tsx src/__tests__/api.test.ts src/__tests__/run-events.test.ts src/__tests__/useRunLifecycle.test.ts`：43 passed。
- `frontend`: `pnpm build`：通过。
- `git diff --check v0.1.0..HEAD`：通过。
- `frontend`: `pnpm run smoke:tauri`：本轮未完成；失败原因是已有 `frontend/src-tauri/target/debug/app.exe` 进程占用构建输出，PID `37288`，错误为 Windows `os error 5`。这不是业务断言失败，关闭当前桌面实例后应补跑。

## 建议下一步

可以进入第三优先级，但第一步不要先接更多外部能力。建议先做一个很小的“能力扩展合同收口”切片：

1. 删除前端 `Run` 类型中残留的内部 snapshot 字段。
2. 定义 `RunCapabilitySummary` / `CapabilityDisplaySnapshot` 这类公开投影。
3. 固定 side-effect tool / approval / capability snapshot 事件命名。
4. 补一组 API contract + frontend parser 测试。
5. 关闭当前 Tauri app 后补跑 `pnpm run smoke:tauri`，把桌面 smoke 重新置绿。
