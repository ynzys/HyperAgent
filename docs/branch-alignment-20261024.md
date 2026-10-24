# master 与 transformer-design 双向对齐记录

日期：2026-10-24。目标是对齐两边通用能力，保留产品身份、独立数据与环境、发行渠道以及变压器/SolidWorks 专用能力。

## 基线与最新开发

- 主分支工作区：`C:\workspace\develop\HydroAgent`，分支 `master`，开始基线 `65b70a7`。
- 变压器工作区：`C:\workspace\develop\HydroAgent-transformer-design`，分支 `transformer-design`，开始基线 `d79c100`。
- `d79c100` 为新发现的 `feat: bind SW native context tools to Web runs`。本次在它之后增量修改，没有整文件覆盖 SW 协议、绑定、服务和生命周期实现。
- 两条分支均在原工作区分步提交；没有合并整条分支，没有推送或发布。主分支原有 AGENTS.md / CLAUDE.md 本地修改保留。

## 对齐方向与结果

“A → B”表示 B 缺少这项通用能力，由 B 向 A 对齐。

| 方向 | 通用差异 | 完成后的行为 |
| --- | --- | --- |
| 变压器 → 主分支 | shell 输出捕获 | 通过临时文件捕获输出，命令启动脱离进程后不因继承管道而一直等待 |
| 变压器 → 主分支 | Skill / script 只读 backend | 同步和异步原生 `delete` 均拒绝，不能通过递归删除绕过只读限制 |
| 变压器 → 主分支 | 对话历史归档清理 | 覆盖线程不同 checkpoint 命名空间和 session；清理失败时保留 checkpoint，避免丢失可重试依据 |
| 变压器 → 主分支 | 桌面日志目录 | 优先尊重产品 `LOG_DIR` 环境变量 |
| 变压器 → 主分支 | 输入区运行提示 | Run 活跃时显示运行指示；结束后消失 |
| 变压器 → 主分支 | 模型按钮无障碍名称 | 明确设置 `aria-label` |
| 变压器 → 主分支 | 桌面端口配置读取 | backend、前端、Tauri、开发与停止脚本统一读取 `product.config.json` 的 `ports`；保留各产品端口值 |
| 变压器 → 主分支 | Agent 编写规范 | 新模板默认 `max_turns: 60`；解释省略时无 Agent 级轮数上限，不改变运行时缺省语义 |
| 主分支 → 变压器 | 历史嵌入会话启动恢复 | 引用已删除 Agent Service 应用的旧记录被跳过，其他会话继续恢复 |
| 主分支 → 变压器 | 视频预加载 | 使用 `preload="metadata"`，保持可用的媒体元数据 |
| 主分支 → 变压器 | 普通聊天图标和视觉能力标记 | 恢复标准发送图标及视觉标记边框；SW 紧凑图标和透明标记样式限定在 `.sw-app` |
| 主分支 → 变压器 | DeepAgents 技术说明 | 使用当前原生 `delete`、文件写权限及递归删除说明，补入 0.7.28 升级历史文档 |
| 双方 | MCP 复用说明 | 以实际作用域描述共享边界；主机级共享已存在于两边，不再列为变压器独有能力 |

## 已提交的代码阶段

| 阶段 | master | transformer-design |
| --- | --- | --- |
| 1. 运行时与恢复 | `9af9249`：清理、只读保护、shell、日志目录 | `c16702c`：跳过已删除应用的历史会话 |
| 2. 前端与配置 | `4a49ab3`：运行提示、无障碍名称、配置端口 | `d4f76be`：普通控件和媒体行为，保留 SW 紧凑样式 |
| 3. 文档与编写模板 | 本记录所在提交：编写模板、MCP 说明、对齐记录 | 本记录所在提交：DeepAgents 说明、历史对比订正、对齐记录 |

## 验证

- 使用各工程 `backend\.venv\Scripts\python.exe -m pytest backend\tests -q`：主分支 **957 passed**，变压器分支 **1026 passed**。变压器全量包含 SW native、scripts、workspace 和删除回归。
- 前端完整 Vitest：主分支 **48 文件 / 478 passed**，变压器分支 **51 文件 / 516 passed**。新增运行提示造成的同名文本断言已更新。主分支一次原生预览异步断言失败，单文件及最终全量复跑通过。
- 两边 `npm run build`、`npm run build:web` 通过；主分支 `cargo test --lib` **5 passed**；PowerShell Parser 与两个 shell 脚本 `bash -n` 通过。
- Playwright 使用临时数据、独立后端及前端，不操作用户正在运行的 SW 服务。检查主聊天、侧栏、设置、Skills、MCP、预览和 390px 移动布局的实际计算样式及 hover/selected 状态；普通输入字号 15px，标准设置输入/下拉字号 14px、高 40px，两边一致，检查的页面无横向溢出。
- SW 浏览器预览使用临时 Web backend：紧凑发送图标 19px，按钮 28px，普通聊天为 28px 图标 / 32px 按钮；SW 的权限图标保留。没有调用真实 SolidWorks COM 或模型提供商，因此不代表完成真机全链路验收。
- 提交前运行 GitNexus impact / detect_changes，并人工核对调用点。部分 impact 返回 `UNKNOWN`/不完整结果，不能据此认定零影响。运行时阶段曾报告 critical 范围，已告知并以两边后端全量测试补足验证；前端/端口阶段报告 master medium（2 条流程）、变压器 low。
- `git diff --check` 通过。提交后刷新两边 GitNexus 索引，索引生成的说明头不纳入业务提交。

## 保留的差异与后续开发边界

保留产品名、图标、主题、环境变量前缀、数据目录、存储键、端口数值和发布标识。主分支继续支持旧身份数据迁移及多平台发行；变压器分支保持独立数据策略、Windows 发行及 SW 专用 Web 页面、bridge、原生通道、Run 绑定、工具与工作区能力。

SW 的 `main.py`、`service.py`、`api.ts`、`useRunLifecycle.ts`、`solidworksBridge.ts`、`SwApp.tsx` 与 `sw_native.py` 不从主分支整文件替换；本次变压器 `main.py` 只修改历史应用恢复的局部异常分支。正在进行的 SW 开发以后仍需正常合并各自改动；本次分步提交降低交叉范围，不保证未来任何提交都没有 Git 冲突。

端口字段结构与读取方式一致，不要求两个产品使用相同端口；Web 部署端口和发行身份也不强行统一。`docs/master与transformer-design分支状态对比.md` 的旧记录作为历史留存，当前状态以本记录为准。
