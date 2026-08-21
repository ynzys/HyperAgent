# HyperAgent M3 后主要实现 - 十维审查汇总报告

> 日期：2026-08-19
> 审查基线：`84381ad`（2026-08-15 M3 首轮审查闭环）至 `7a574a2`（当前 HEAD）。
> 审查方式：十个独立维度、GitNexus 调用/影响分析、源代码与测试审阅、真实 Vite 页面只读核验。
> 本报告仅汇总，不替代各轮的证据、测试缺口和验收条件；未修改业务代码。

## 总体结论

本阶段完成了 M3 后最主要的扩展：视觉附件、内置 Web Access（DuckDuckGo/Tavily）、内置工具 bundle 基座、MCP 局部环境变量与设置页、上下文用量与前端本地化/体验收口。核心 Run、取消、持久化、MCP session 生命周期和公开 API 合同总体稳定，自动化质量门禁当前通过。

但现在不应把它视为完全可放量的 Web/凭据功能：发现 **2 项 P1**（代理路径的 SSRF 防护降级、MCP 敏感值 reveal 缺少 Runtime token）与 **9 项 P2**。优先完成 P1 和 Web/附件总量控制，再扩展 Provider 或新增内置工具；否则后续功能会建立在不完整的安全和容量边界上。

## 十维结论

| 轮次 | 维度 | 已确认问题 | 结论 |
| --- | --- | ---: | --- |
| 01 | 核心正确性与生命周期 | 1 P2 | 过期附件草稿只在启动时清理。 |
| 02 | 安全、权限与信任边界 | 2 P1 | 系统代理跳过最终 peer SSRF 校验；MCP reveal 未校验 token。 |
| 03 | 架构边界与代码物理质量 | 1 P2 | builtin catalog 通用，但 Runtime/Composer 仍 Web 特化。 |
| 04 | API、领域模型与数据契约 | 0 | 当前新增 DTO、snapshot、v9-v12 migration 未见契约破坏。 |
| 05 | 并发、可靠性与资源生命周期 | 2 P2 | 异常后 MCP 图片副本可残留；多 factory 初始化失败会泄漏先前 bundle。 |
| 06 | 性能与容量 | 2 P2 | `web.open` 无每 Run 预算；视觉图片无 Run 级聚合预算。 |
| 07 | 测试、可观测性与质量门禁 | 1 P2 | 可恢复 Web 失败被 Timeline 记为 completed。 |
| 08 | 文档与实现对齐 | 1 P2 | M4 文档仍写 Web Research MCP，和内置实现冲突。 |
| 09 | 前端与桌面体验 | 1 P2 | 选择 Tavily 后隐私提示仍显示 DuckDuckGo。 |
| 10 | 新基准、兼容策略与清理收尾 | 0 | v12 新基准与 fail-fast 旧库策略一致；连续迁移覆盖仍待补。 |

## 已确认问题清单

### P1：必须在广泛使用前修复

| ID | 问题 | 建议处理 |
| --- | --- | --- |
| M3P-02-P1-01 | `trust_env=True` 时 Web Access 无法验证实际连接 peer，SSRF 防护在系统代理路径降级。 | M4 定义显式受信任代理策略；无法验证最终目标时 fail-closed，并单独决定 Tavily key 是否允许经代理。 |
| M3P-02-P1-02 | MCP settings/config 的 `reveal_sensitive=true` 可绕过 Runtime request token 返回明文 env/header。 | 与模型/Tavily/env reveal 复用 token 校验及 `Cache-Control: no-store`，补无 token/错 token 403 回归。 |

### P2：按以下依赖顺序修复

| 顺序 | ID | 问题 | 处理时机 |
| --- | --- | --- |
| 1 | M3P-06-P2-01 | `web.open` 无每 Run 预算。 | 与 P1 一起完成 M4 Web 安全/容量闭环。 |
| 2 | M3P-06-P2-02 | 图片仅有单消息限制，排队 Run/历史 hydration 无总数量或字节预算。 | 与 P1 一起完成，避免模型请求和内存失控。 |
| 3 | M3P-07-P2-01 | Web 的 `{ok:false}` 在 Timeline 显示为 `tool.completed`。 | 与 Web 闭环一起修，保留 Run 可恢复语义。 |
| 4 | M3P-09-P2-01 | Tavily 已选时隐私提示仍称 DuckDuckGo。 | 立即小修，和 Web 设置回归一起验证。 |
| 5 | M3P-08-P2-01 | M4 路线仍称外部 Web Research MCP。 | 立即更新路线/设计文档，避免下一阶段方向返工。 |
| 6 | M3P-01-P2-01 | 附件草稿清理只在 Runtime 初始化发生。 | 维护修复：单一周期或节流惰性清理入口。 |
| 7 | M3P-05-P2-01 | stdio MCP 图片临时副本在异常后可能残留于项目目录。 | 与附件清理一并处理，启动期扫固定前缀+TTL。 |
| 8 | M3P-03-P2-01 | 新 builtin 不能只注册 factory 即工作，base-chat 策略/提示/Web UI 有硬编码。 | 在实现第二个 builtin 之前修复，不提前做插件系统。 |
| 9 | M3P-05-P2-02 | 多 builtin factory 中途失败时，先创建 bundle 不会关闭。 | 与上一项同时修复，并加两 factory 回归。 |

## 当前接受风险与后续项

- 本地单用户 Runtime 的 `.env` 明文存储继续以 OS 账户权限为信任前提；本轮不引入系统密钥库重构。
- DuckDuckGo/外部 Provider 的网络超时是正常外部失败，当前应通过清晰事件、预算和替代来源恢复，而不是承诺网络可用性。
- Foundation v1 baseline 前的开发数据库要求重建，且高于 v12 的数据库 fail-fast；这是未发布阶段有意选择，发布前只需补连续迁移和备份/恢复说明。
- 本地 `check.ps1` 已可运行，但仓库尚无自动触发该门禁的 CI；是否加入由协作/发布策略决定。
- 前端生产 build 当前产生约 711 kB 的主 JavaScript chunk 警告，功能不受影响；在功能稳定后再以路由/设置分块评估是否值得优化。

## 修复状态（2026-08-19）

| ID | 状态 | 本轮处理 |
| --- | --- | --- |
| M3P-02-P1-01 | 暂缓 | 保持 `trust_env=True` 以保证当前网络可用；待本轮其余修复完成后，单独确定受控代理与最终 peer 校验方案。 |
| M3P-02-P1-02 | 已修复 | MCP settings/config 仅在 `reveal_sensitive=true` 时校验 Runtime token，并以 `Cache-Control: no-store` 返回；前端显隐请求同步携带 token。 |
| M3P-06-P2-01 | 未纳入本轮 | `web.open` 每 Run 预算仍待单独容量收口。 |
| M3P-06-P2-02 | 待确认方案 | 建议每 Run 默认最多 10 个视觉附件、累计 20 MiB；超限拒绝新增附件，已接收附件继续可用，计数在 Run 结束释放。 |
| M3P-07-P2-01 | 已修复 | 稳定 `{ ok: false, error }` 工具结果现在记录为 `tool.failed`，Run 仍可恢复。 |
| M3P-09-P2-01 | 已修复 | Web Settings 隐私提示按当前选择显示 DuckDuckGo 或 Tavily。 |
| M3P-08-P2-01 | 已修复 | 当前路线与设计文档统一为内置 `builtin:web-access`；`research` 明确为后续 Agent 编排工作流。 |
| M3P-01-P2-01 | 已修复 | 过期附件草稿在启动时以及新草稿创建路径中按一小时节流惰性清理。 |
| M3P-05-P2-01 | 已修复 | 每次 Run 启动时，仅清理项目 `media/` 下超过 24 小时的 `.hyperagent-vision-*` 遗留目录。 |
| M3P-03-P2-01 | 已修复 | builtin bundle 现在自带 Base Chat allow-list 与运行指令；Runtime、系统提示和 Base Chat policy 不再以 Web 名称硬编码。 |
| M3P-05-P2-02 | 已修复 | 任一后续 builtin factory 或 bundle 合并失败时，已创建 bundle 以反向顺序关闭。 |

本轮继续仅记录前端生产 build 的约 711 kB 主 JavaScript chunk 警告，不进行分块优化。

## 建议的下一步

1. 完成 P1：受控代理/最终 peer 策略和 MCP reveal token 边界，并补负向 API 回归。
2. 以一个小的 `web_access` snapshot 扩展完成 P2 容量闭环：统一 Web 请求预算、Run 级图片预算、可恢复失败的 Timeline 事件。
3. 同一维护提交完成 Tavily 提示、M4 文档对齐、草稿/临时副本清理；运行全量质量门禁和真实 DuckDuckGo/Tavily 手测。
4. 再开始第二个内置工具或 Web Provider 扩展；在此之前先解除 builtin Web 特化和多 bundle 失败泄漏。

## 审查产物与验证

- 独立报告：第 01 至第 10 轮，均位于本目录并使用相同范围与模板。
- GitNexus：索引刷新至 `7a574a2`；对 `RuntimeService`、`LocalEnvStore`、`ToolBundle`、`ToolRunEventCallback`、`image_content_for_model` 和 `Settings` 的调用/影响进行了复核。未改动受 HIGH 影响符号。
- 真实页面：Vite `http://127.0.0.1:7173` 已验证 Settings 分区、Tavily key 控件和实际错误文案；唯一控制台错误为缺失 `favicon.ico` 的 404。
- 质量门禁：`scripts/check.ps1` 通过，后端 `382 passed`；前端 `25` 个测试文件、`187 passed`；生产 build 成功。`git diff --check` 通过。

## 关联报告

- [第 01 轮：核心正确性与生命周期](HyperAgent-M3后主要实现-第01轮-核心正确性与生命周期审查-2026-08-19.md)
- [第 02 轮：安全、权限与信任边界](HyperAgent-M3后主要实现-第02轮-安全权限与信任边界审查-2026-08-19.md)
- [第 03 轮：架构边界与代码物理质量](HyperAgent-M3后主要实现-第03轮-架构边界与代码物理质量审查-2026-08-19.md)
- [第 04 轮：API、领域模型与数据契约](HyperAgent-M3后主要实现-第04轮-API领域模型与数据契约审查-2026-08-19.md)
- [第 05 轮：并发、可靠性与资源生命周期](HyperAgent-M3后主要实现-第05轮-并发可靠性与资源生命周期审查-2026-08-19.md)
- [第 06 轮：性能与容量](HyperAgent-M3后主要实现-第06轮-性能与容量审查-2026-08-19.md)
- [第 07 轮：测试、可观测性与质量门禁](HyperAgent-M3后主要实现-第07轮-测试可观测性与质量门禁审查-2026-08-19.md)
- [第 08 轮：文档与实现对齐](HyperAgent-M3后主要实现-第08轮-文档与实现对齐审查-2026-08-19.md)
- [第 09 轮：前端与桌面体验](HyperAgent-M3后主要实现-第09轮-前端与桌面体验质量审查-2026-08-19.md)
- [第 10 轮：新基准、兼容策略与清理收尾](HyperAgent-M3后主要实现-第10轮-新基准兼容策略与清理收尾审查-2026-08-19.md)
