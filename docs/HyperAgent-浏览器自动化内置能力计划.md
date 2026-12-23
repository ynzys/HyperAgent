# HyperAgent 浏览器自动化与外置运行组件设计

状态：Browser Use 首版已实现，等待产品评审和跨平台验证

## 1. 目标与产品边界

HyperAgent 注册受控内置能力 `builtin:browser`。首版提供结构化 Playwright 工具，不提供任意脚本执行、MCP Server 或独立浏览器子 Agent。

现有只读 Web Access 继续承担搜索与读取公开网页。Browser Use 运行独立的无痕上下文，为需要真实网页交互的桌面任务补充导航、无障碍 DOM 查看、点击和填写。

应用自身和工具协议随 HyperAgent 分发。首次使用并批准后，先探测可兼容的本机 Node.js、Edge 或 Chrome，优先直接复用；缺少兼容 Node.js 时才安装托管版本。优先复用版本完全匹配的全局 Playwright Core，其余缺失组件按需安装到 HyperAgent 组件目录。Node.js 不导入 sidecar Python 环境，隔离包体积、运行时依赖和更新节奏。

## 2. 通用组件管理

当前基础模块为 `backend/app/components.py`，Browser Use 安装方案在 `backend/app/browser_components.py`。组件以名称、版本和目标平台组成唯一 ID，显式登记安装入口、依赖和使用方。管理器可复用相同版本的组件，并保留冲突版本。

默认根目录是 `<Runtime 用户数据目录>/components/`。现有开发版、安装版数据目录及 `HYPERAGENT_DATA_DIR` 继续沿用，不引入第二套散落位置。以后可以通过受控设置支持自定义根目录。

安装规则如下：

- 按需下载，应用首次安装和应用包中均不携带 Node、Playwright 或 Chromium。
- 对可复用的系统组件声明检测器。检测到兼容版本时直接使用，并在状态中显示来源、实际版本和路径；系统组件不由 HyperAgent 卸载。
- 检测不到兼容 Node.js 时，使用固定版本托管回退；当前复用 Node.js 22、24、26，其他版本使用托管版。
- 校验官方下载摘要或 registry 锁文件中的包完整性。
- 先在同目录临时区域完成解包和可执行性检查，再原子移入目标版本目录。失败保留已安装版本。
- 安装前递归检查依赖。即使 Playwright Core 已安装，系统 Node 消失时也要补齐。组件就绪需要通过版本和浏览器启动验证。
- 版本检测缓存 30 秒，浏览器试启动缓存 5 分钟，目录大小缓存 60 秒。安装并检查会重新验证，卸载使缓存失效。
- 安装过程通过 Browser Use 工具触发，也可以从统一组件管理页触发。
- 管理页只卸载 HyperAgent 创建且具有组件归属标记的文件。系统 Edge、Chrome 与其他无归属目录不列入卸载范围。
- 有活动 Run 或仍被其他已安装组件需要时禁止卸载。
- 卸载仅通过组件管理页提供。工具可协助安装，不能直接移除组件。

### 依赖关系

```text
builtin:browser
├── 本机兼容 Node.js（优先）或托管 node@24.14.1（回退）
├── playwright-core@1.62.0
└── Chromium（仅当系统 Edge/Chrome 不可用时）
    └── chromium@1.62.0
```

第一个方案采用跨平台 Node.js 官方分发文件，Windows 从官方校验列表读取固定摘要。Playwright Core 使用前端锁文件对应的 npm 版本及完整性摘要。Windows x64 的 Edge 启动和实际 HTTPS 浏览已在当前工作站运行验证。macOS 和 Linux 的打包、沙箱及共享库仍待各平台端到端验证。

## 3. Browser Use 工具合同

| 工具 | 用途 | 审批 |
| --- | --- | --- |
| `browser_component_status` | 查询运行时和可用浏览器 | 否 |
| `browser_setup` | 安装所需运行时，并优先尝试系统 Edge 或 Chrome | 是 |
| `browser_open` | 首次打开浏览器，后续在当前标签页导航到公开 HTTP(S) 页面 | 否 |
| `browser_inspect` | 读取页面正文和 ARIA 无障碍树 | 否 |
| `browser_tabs` | 列出当前隔离上下文的标签页，最多保留 16 页 | 否 |
| `browser_switch_tab` | 按 ID 切换到公开网页并读取内容 | 否 |
| `browser_close_tab` | 关闭指定标签页，最后一页用 `browser_finish` 关闭 | 否 |
| `browser_click` | 按准确角色和可访问名称点击 | 仅受控访问 |
| `browser_fill` | 填写非敏感文本框，不回显输入值 | 仅受控访问 |
| `browser_press` | 对已识别控件按有限导航键 | 仅受控访问 |
| `browser_screenshot` | 本地捕获经过屏蔽的视口，保存到工程并返回路径与一次性引用 | 否 |
| `browser_send_screenshot` | 按批准后的引用将一张图片附到下一次可接收图片的模型请求 | 单独审批 |
| `browser_finish` | 关闭当前对话的隔离浏览器并清除内存截图 | 否 |

初版不支持任意 CSS Selector、页面 JavaScript、上传文件、读取下载内容、常驻用户登录态及私网导航。截图保留普通搜索框、文本框和编辑区，用浅灰色遮盖所有 iframe 以及根据类型、自动填充标记和常见字段属性识别出的密码、验证码和银行卡等敏感字段。密码框、信用卡栏和一次性验证码禁止填写。付款、发布、删除、修改权限和正式提交等高风险操作在两种模式下都要求 Agent 说明对象和后果，主动询问并等待用户明确确认。该要求由系统提示词约束，尚无程序级业务风险识别。

## 4. 会话、安全与视觉流程

- 只在桌面 Runtime 注册此能力。Web Runtime 不显示此入口，也不触发服务器浏览器操作。
- Playwright 使用隔离临时配置，不读取或改写用户的浏览器默认数据目录。
- 浏览器网络被强制导向本机策略代理。HTTP 请求和 HTTPS CONNECT 在每次连接时校验所有 DNS 地址，并把连接固定到已校验地址。阻断环回、私有、链路本地、保留、组播、Unix 文件及其他非 HTTP(S) 目标。禁用 QUIC、WebSocket 和非代理 WebRTC 通道。
- Worker 使用受限环境变量、逐行 JSON IPC、操作超时、取消检查和确定性子进程清理。浏览器断开或请求超时后销毁对应会话。
- 隔离浏览器按对话会话复用，可跨 Run 保留当前页面和状态。等待审批期间和审批恢复后继续使用同一会话。用户调用 `browser_finish`、删除对话或工程、浏览器闲置 30 分钟或 Runtime 关闭时清理。普通聊天不刷新计时。
- 页面文本一律按不可信数据处理。不同对话使用独立浏览器会话，不共享页面。
- 先读 DOM 和 ARIA 树，只有它们无法满足任务时才捕获本地截图。截图保存到工程 `output/playwright/browser-use/<run-id>/`，工具返回路径和一次性引用。发送时从会话内存读取截图，不从本地文件重新加载；图片内容不会进入普通工具输出、持久化聊天历史或日志。
- 模型须先解释 DOM 不足的原因，再调用独立审批的发送工具。同一会话可在后续 Run 单独申请发送尚未发送的最近一张截图。获批后待发送图片只属于本次执行，限目标模型下一次请求使用。切换模型、取消、暂停或结束时丢弃未消费的发送授权。调用失败不自动重发。
- 管理目录展示所有工具。图像能力缺失时不注册发送工具。组件安装和向模型发送截图始终需要审批。完全访问下点击、填写、按键自动执行，受控访问和无权限策略的基础聊天仍需审批。本地截图在两种模式下均无需审批。
- 遮罩无法识别所有敏感信息。普通输入框中的内容、未识别的敏感字段和页面正文都可能出现在截图中。批准前应说明目标提供方和页面内容，禁止主动发送凭证、验证码及付款信息。

## 5. 当前代码入口

| 层 | 路径 |
| --- | --- |
| 通用版本组件管理 | `backend/app/components.py` |
| Node / Playwright / 浏览器平台方案 | `backend/app/browser_components.py` |
| Browser Use Worker 与工具 bundle | `backend/app/browser_use.py` |
| Runtime 级组件和页面生命周期 | `backend/app/service.py` |
| 工具审批与单次视觉消息 | `backend/app/runtime.py` |
| 桌面本地组件 API | `backend/app/main.py` |
| 桌面设置内的组件管理 | `frontend/src/ComponentSettings.tsx` |

当前管理 API 为本机受保护写接口。读取 `GET /components`，按需安装 `POST /components/install/browser`，从设置页面卸载 `DELETE /components/{component_id}`。所有写入继续使用 Runtime 写入令牌。

## 6. 桌面版冒烟测试

在普通工程会话的网络工具菜单选择「浏览器操作」。定时会话不提供此入口。可在「设置 → 运行组件」检查依赖来源。验证截图发送时选用支持图片输入的模型。以下步骤在同一会话分轮进行。

1. **打开与复用**。要求「打开 https://example.com/ ，读取标题和正文，不截图，不关闭浏览器。」下一轮要求「直接检查当前页面，不重新打开网址。」两次标题应为 `Example Domain`，第二轮应能直接调用 `browser_inspect`。
2. **仅本地截图**。要求「截取当前视口，只保存到本地，返回 saved_path 和 capture_id，不发送给模型。」检查工程下的 `output/playwright/browser-use/<run-id>/` 和返回值 `sent: false`。没有工程根目录时可只返回内存引用。
3. **审批与恢复**。要求「用上一轮截图判断页面配色，先说明发送对象并申请发送。」批准后核对工具记录和回答。重新截图再申请一次，这次拒绝并检查下一轮普通聊天。展开与收起过程时，最终回答应一致。模型描述本身不能证明图片已发送，单次投递与取消隔离由自动化测试覆盖。
4. **多标签页**。选择有明确新窗口链接的公开测试页，先用 `browser_tabs` 记录原页 ID 和数量。点击链接后再次列出标签页，按新增 ID 调用 `browser_switch_tab` 读取标题，调用 `browser_close_tab` 关闭新增页，再切回原 ID，核对标题和数量恢复。当前没有主动新建标签页的工具，连续调用 `browser_open` 会替换当前页面。

遇到人机验证时停止该站点的操作。若网页未打开新页，跳过在线多标签页步骤。在仓库根目录运行以下离线测试，直接验证 Worker 的列举、切换、关闭和截图遮罩。测试自行创建第二页，不覆盖真实网站点击或模型调用。缺少本机 Node.js、Edge / Chrome 或前端 Playwright Core 时会跳过，请检查测试结果。

```powershell
backend/.venv/Scripts/python.exe -m pytest backend/tests/test_browser_use.py::test_browser_screenshot_masks_sensitive_fields_only -q -rs
```

## 7. 验证与后续工作

已验证 Node 24.14.1 与锁定版本的 Playwright Core 可安装，SHA 校验和 Node 启动检查成功。使用本机 Edge 打开公开 HTTPS 页面、读取页面内容并捕获不回显截图的本地引用均成功。没有因 Edge 可用而安装 Chromium。

还需要以下验证：

- macOS Intel / Apple Silicon 和 Linux 的系统浏览器发现、依赖库、沙箱及 Chromium 安装。
- 真实视觉模型的截图接收、审批取消及完整桌面流程。现有审批恢复测试使用本地模拟模型。
- 全新环境下的组件下载、安装和浏览器回退流程。
- 发布流程中附带新模块，并保留当前版本兼容性与 Node 更新策略。
