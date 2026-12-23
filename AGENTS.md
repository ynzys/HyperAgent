# 快捷指令

| 用户说 | 执行 |
|--------|------|
| 一键启动 | `powershell -ExecutionPolicy Bypass -File scripts\start-ds.ps1` |
| 一键关闭 / 一键停止 | `powershell -ExecutionPolicy Bypass -File scripts\stop-ds.ps1` |
| 桌面版快捷启动 | 双击 `scripts\start-desktop.cmd` |
| Web 版快捷启动 | 双击 `scripts\start-web.cmd` |
| Web App 模式快捷启动 | 双击 `scripts\start-web-app.cmd` |
| Web 版 / Web App 模式快捷关闭 | 双击 `scripts\stop-web.cmd` |

规则：

- 在仓库根目录 `C:\workspace\develop\HyperAgent` 下执行，无需额外确认。
- 一键启动会拉起后端与前端服务，属长时进程：以后台方式启动，然后验证服务已就绪并向用户报告访问地址。
- 一键关闭会终止上述服务，执行后确认进程已退出。
- 若脚本报错，输出关键错误行并定位原因，不要反复重试。
- 桌面开发版使用 `npm run tauri:dev` 和独立标识 `com.hyperagent.desktop.dev`；安装版使用 `com.hyperagent.desktop`。同一通道只运行一个实例，开发版与安装版可以并行。Windows 主程序名为 `hyperagent.exe`。

## 版本与发布口令

发布流程以 [`docs/VERSIONING.md`](docs/VERSIONING.md) 为准，使用以下统一口令：

| 用户说 | 执行 |
|--------|------|
| 发布 Windows 桌面版 X.Y.Z | 同步版本、检查、提交并推送，创建并推送 annotated tag `vX.Y.Z`，跟踪 Windows 发布 CI 与产物 |
| 发布 macOS Apple Silicon 版 X.Y.Z | 创建并推送 annotated tag `macos-aarch64-vX.Y.Z`，独立构建并发布 Apple Silicon Release |
| 发布 macOS Intel 版 X.Y.Z | 创建并推送 annotated tag `macos-x86_64-vX.Y.Z`，独立构建并发布 Intel Release |
| 发布 Web 版 X.Y.Z | 同步版本、检查、提交并推送，创建并推送 annotated tag `web-vX.Y.Z`，跟踪 Linux Web 发布 CI 与产物 |
| 全端发布 X.Y.Z | 同步版本、检查、提交并推送，在同一发布提交上创建 Windows、Apple Silicon、Intel 和 Web 标签，逐个推送并跟踪四套发布 CI 与产物 |
| 验证 Windows 桌面构建 | 推送待验证提交，手动触发 `release.yml` 的 `mode=validate`，不创建发布标签 |
| 验证 macOS Apple Silicon 构建 | 推送待验证提交，手动触发对应工作流的 `mode=validate`，不创建发布标签 |
| 验证 macOS Intel 构建 | 推送待验证提交，手动触发 `macos-intel-release.yml` 的 `mode=validate`，不创建发布标签 |
| 验证 Web 构建 | 推送待验证提交，手动触发 `web-linux-package.yml`，不创建发布标签 |

- 桌面版本按目标独立记录：发布目标落后时追到其他目标的最高版本，持平或领先时在最高版本上增加 PATCH。macOS 发布无需先创建 Windows 标签或 Release。工作流校验各目标的实际发布版本序列；验证构建使用仓库当前版本，不升版。其他平台版本策略见 `docs/VERSIONING.md`。
- Android App 与 iOS App 共用移动端版本序列。两端正常同版发布；平台可独立触发，后续补发继续使用同一版本。版本从两端最新成功发布版本的较高者递增 PATCH。详细规则见 `docs/VERSIONING.md`。
- 发布目标未指定且会话中没有明确目标时，先询问 Windows、macOS Apple Silicon、macOS Intel、Web 或全端；不得根据当前操作系统、最近运行的工作流或包名猜测。
- 明确的发布口令已授权完成版本更新、提交、推送、打标签及正式发布，无需逐步重复确认。只更新规范或讨论方案不视为发布指令。
- 正式发布必须由对应 tag push 触发，不能用手动验证工作流代替；已有标签不得删除、移动或强制覆盖，发布修复使用新版本。
- 必须核对远端标签指向、CI 事件与提交，并跟踪到结束、核对 Release 和目标平台产物；已触发不等于发布成功。

## 测试环境

- 后端测试必须使用工程自带虚拟环境：`backend\.venv\Scripts\python.exe`。
- 在仓库根目录运行测试时使用：`backend\.venv\Scripts\python.exe -m pytest backend\tests ...`。
- 不要使用系统 `python` 或其他全局解释器代替工程虚拟环境。

## UI 设计原则（长期适用）

HyperAgent 的 UI 以“中正、清晰、克制、可扫描”为基准。后续新增或调整界面时，优先复用现有 token 和组件样式，不为单个页面或单个控件创建个性化视觉规则。

### Typography

- 同等地位、同等功能的元素必须使用相同字号、字重、行高和交互反馈。
- 默认字号层级统一使用全局 token：正文 `15px`、控件/按钮 `14px`、表单标签 `14px`、辅助说明 `13px`、元信息 `12px`、代码内容 `13px`、页面标题 `28px`。
- `12px` 仅用于时间、状态、来源等次要元信息；主要标题、按钮、标签、输入内容不得低于 `14px`。
- 不再新增 `9px`、`10px`、`11px` 的常规 UI 文案。确需极小文字时必须有明确的语义理由，并在评审中说明。
- 输入框、密钥框、环境变量框、下拉框、模型能力控件等同类表单元素必须共享字号、行高、控件高度和圆角。
- 代码、JSON、路径等内容保留等宽字体，但字号仍复用 `--font-size-code`，不得单独缩小。

### Controls and spacing

- 标准控件高度使用 `--control-height`（`40px`），紧凑控件使用 `--control-height-compact`（`32px`），行内控件使用 `--control-height-inline`（`28px`）。
- Segmented Tab 使用 `--segmented-control-height`（`38px`）。标准图标按钮使用 `32px`，紧凑图标按钮使用 `28px`。
- 开关统一使用 `28×16px`，启用态使用主题色，关闭态使用中性灰，不使用固定绿色等脱离主题的颜色。
- 同类控件的宽度、对齐和间距必须稳定；文案过长时优先换行或省略，不压缩控件到不可读状态。
- 新增按钮必须复用现有按钮组件或主题化 CSS 类，不能依赖浏览器默认按钮样式；同时检查浅色/深色主题及 hover、focus-visible、disabled 状态。
- 所有 API Key、密钥和 Token 输入框必须提供复制与显隐按钮。已保存的凭证在普通配置响应中只返回配置状态和长度，点击复制或显隐时再通过受保护接口按需读取；控件优先复用 `.api-key-control`，同时保留 hover、focus-visible 和 disabled 反馈。
- 生图配置使用 Google、千问云、字节三项固定提供方；默认网络模式分别为系统代理、直连、直连。每家提供方单独维护可添加、移除的模型 ID 列表与默认选择，不依赖端点拉取模型列表。

### Shape, color and interaction

- 圆角保持中等、克制的层级：`4px / 6px / 8px / 12px / 16px`。仅标签、状态等明确需要时使用胶囊圆角，避免整套界面“圆头圆脑”。
- 颜色、成功态、警告态、危险态、选中态和 hover 态必须使用主题语义 token，不写死单页颜色。
- 相同功能的按钮、菜单、导航项必须复用相同的 hover、focus-visible、selected 和 disabled 反馈。
- 图标优先使用现有 Lucide 图标体系；图标替换时同时检查语义、尺寸、描边和对齐，不仅凭外观替换。
- 页面区块优先使用清晰的布局、分隔线和层级，不堆叠无必要的卡片和阴影。

### Review and verification

- UI 修改完成后，至少检查主聊天区、侧栏、设置页、Skills、MCP、预览区和移动端布局中的实际计算样式。
- 不能只检查源码；需要用浏览器确认字号、控件高度、宽度、圆角、对齐和 hover/selected 状态没有被级联规则覆盖。
- UI 改动应同时通过相关测试、前端构建和 `git diff --check`。发现重复 baseline 或旧硬编码值时，应直接收敛到全局 token。

<!-- gitnexus:start -->
# GitNexus — Code Intelligence

This project is indexed by GitNexus as **HyperAgent** (10870 symbols, 53890 relationships, 300 execution flows). Use the GitNexus MCP tools to understand code, assess impact, and navigate safely.

> If any GitNexus tool warns the index is stale, run `npx gitnexus analyze` in terminal first.

## Always Do

- **MUST run impact analysis before editing any symbol.** Before modifying a function, class, or method, run `gitnexus_impact({target: "symbolName", direction: "upstream"})` and report the blast radius (direct callers, affected processes, risk level) to the user.
- **MUST run `gitnexus_detect_changes()` before committing** to verify your changes only affect expected symbols and execution flows.
- **MUST warn the user** if impact analysis returns HIGH or CRITICAL risk before proceeding with edits.
- When exploring unfamiliar code, use `gitnexus_query({query: "concept"})` to find execution flows instead of grepping. It returns process-grouped results ranked by relevance.
- When you need full context on a specific symbol — callers, callees, which execution flows it participates in — use `gitnexus_context({name: "symbolName"})`.

## When Debugging

1. `gitnexus_query({query: "<error or symptom>"})` — find execution flows related to the issue
2. `gitnexus_context({name: "<suspect function>"})` — see all callers, callees, and process participation
3. `READ gitnexus://repo/HyperAgent/process/{processName}` — trace the full execution flow step by step
4. For regressions: `gitnexus_detect_changes({scope: "compare", base_ref: "main"})` — see what your branch changed

## When Refactoring

- **Renaming**: MUST use `gitnexus_rename({symbol_name: "old", new_name: "new", dry_run: true})` first. Review the preview — graph edits are safe, text_search edits need manual review. Then run with `dry_run: false`.
- **Extracting/Splitting**: MUST run `gitnexus_context({name: "target"})` to see all incoming/outgoing refs, then `gitnexus_impact({target: "target", direction: "upstream"})` to find all external callers before moving code.
- After any refactor: run `gitnexus_detect_changes({scope: "all"})` to verify only expected files changed.

## Never Do

- NEVER edit a function, class, or method without first running `gitnexus_impact` on it.
- NEVER ignore HIGH or CRITICAL risk warnings from impact analysis.
- NEVER rename symbols with find-and-replace — use `gitnexus_rename` which understands the call graph.
- NEVER commit changes without running `gitnexus_detect_changes()` to check affected scope.

## Tools Quick Reference

| Tool | When to use | Command |
|------|-------------|---------|
| `query` | Find code by concept | `gitnexus_query({query: "auth validation"})` |
| `context` | 360-degree view of one symbol | `gitnexus_context({name: "validateUser"})` |
| `impact` | Blast radius before editing | `gitnexus_impact({target: "X", direction: "upstream"})` |
| `detect_changes` | Pre-commit scope check | `gitnexus_detect_changes({scope: "staged"})` |
| `rename` | Safe multi-file rename | `gitnexus_rename({symbol_name: "old", new_name: "new", dry_run: true})` |
| `cypher` | Custom graph queries | `gitnexus_cypher({query: "MATCH ..."})` |

## Impact Risk Levels

| Depth | Meaning | Action |
|-------|---------|--------|
| d=1 | WILL BREAK — direct callers/importers | MUST update these |
| d=2 | LIKELY AFFECTED — indirect deps | Should test |
| d=3 | MAY NEED TESTING — transitive | Test if critical path |

## Resources

| Resource | Use for |
|----------|---------|
| `gitnexus://repo/HyperAgent/context` | Codebase overview, check index freshness |
| `gitnexus://repo/HyperAgent/clusters` | All functional areas |
| `gitnexus://repo/HyperAgent/processes` | All execution flows |
| `gitnexus://repo/HyperAgent/process/{name}` | Step-by-step execution trace |

## Self-Check Before Finishing

Before completing any code modification task, verify:
1. `gitnexus_impact` was run for all modified symbols
2. No HIGH/CRITICAL risk warnings were ignored
3. `gitnexus_detect_changes()` confirms changes match expected scope
4. All d=1 (WILL BREAK) dependents were updated

## Keeping the Index Fresh

After committing code changes, the GitNexus index becomes stale. Re-run analyze to update it:

```bash
npx gitnexus analyze
```

If the index previously included embeddings, preserve them by adding `--embeddings`:

```bash
npx gitnexus analyze --embeddings
```

To check whether embeddings exist, inspect `.gitnexus/meta.json` — the `stats.embeddings` field shows the count (0 means no embeddings). **Running analyze without `--embeddings` will delete any previously generated embeddings.**

> Claude Code users: A PostToolUse hook handles this automatically after `git commit` and `git merge`.

## CLI

| Task | Read this skill file |
|------|---------------------|
| Understand architecture / "How does X work?" | `.claude/skills/gitnexus/gitnexus-exploring/SKILL.md` |
| Blast radius / "What breaks if I change X?" | `.claude/skills/gitnexus/gitnexus-impact-analysis/SKILL.md` |
| Trace bugs / "Why is X failing?" | `.claude/skills/gitnexus/gitnexus-debugging/SKILL.md` |
| Rename / extract / split / refactor | `.claude/skills/gitnexus/gitnexus-refactoring/SKILL.md` |
| Tools, resources, schema reference | `.claude/skills/gitnexus/gitnexus-guide/SKILL.md` |
| Index, status, clean, wiki CLI commands | `.claude/skills/gitnexus/gitnexus-cli/SKILL.md` |

<!-- gitnexus:end -->
