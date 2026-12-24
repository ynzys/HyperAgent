# HyperAgent 浏览器自动化与外置运行组件设计

Windows 桌面版已通过有界面和无头模式冒烟测试。macOS Intel 与 Apple Silicon 已加入托管组件下载、进度和安装测试；真实桌面流程与 Linux 仍待验证。

## 1. 目标与产品边界

HyperAgent 注册受控内置能力 `builtin:browser`。首版提供结构化 Playwright 工具，不提供任意脚本执行、MCP Server 或独立浏览器子 Agent。

现有只读 Web Access 继续承担搜索与读取公开网页。Browser Use 默认使用独立的临时环境，也可以连接用户授权的日常浏览器，为需要真实网页交互的桌面任务补充导航、无障碍 DOM 查看、点击和填写。

应用自身和工具协议随 HyperAgent 分发。首次缺少运行组件时，按当前运行的访问策略完成安装授权后，先探测可兼容的本机 Node.js、Edge 或 Chrome，优先直接复用；缺少兼容 Node.js 时才安装托管版本。优先复用版本完全匹配的全局 Playwright Core，其余缺失组件按需安装到 HyperAgent 组件目录。Node.js 不导入 sidecar Python 环境，隔离包体积、运行时依赖和更新节奏。

## 2. 通用组件管理

当前基础模块为 `backend/app/components.py`，通用断点续传与多下载源逻辑在 `backend/app/component_download.py`，Browser Use 安装方案在 `backend/app/browser_components.py`。组件以名称、版本和目标平台组成唯一 ID，显式登记安装入口、依赖和使用方。管理器可复用相同版本的组件，并保留冲突版本。

默认根目录是 `<Runtime 用户数据目录>/components/`。现有开发版、安装版数据目录及 `HYPERAGENT_DATA_DIR` 继续沿用，不引入第二套散落位置。以后可以通过受控设置支持自定义根目录。

安装规则如下：

- 按需下载，应用首次安装和应用包中均不携带 Node、Playwright 或 Chromium。
- 对可复用的系统组件声明检测器。检测到兼容版本时直接使用，并在状态中显示来源、实际版本和路径；系统组件不由 HyperAgent 卸载。
- 检测不到兼容 Node.js 时，使用固定版本托管回退；当前复用 Node.js 22、24、26，其他版本使用托管版。
- 每个依赖配置主下载源和 npmmirror 镜像。多源下载前先用小范围读取探测速度并排序；传输中断或过慢时切换到下一个源，已下载的 `.part` 文件通过 HTTP Range 续传。未完成文件保存在组件根目录的 `.downloads/`，成功安装后清理。
- 校验官方下载摘要、registry 完整性摘要或 Chrome for Testing 的固定平台 SHA-256。校验失败的文件不会进入组件目录，而是删除后尝试其他下载源。
- 先在同目录临时区域完成解包和可执行性检查，再原子移入目标版本目录。失败保留已安装版本。
- 安装前递归检查依赖。即使 Playwright Core 已安装，系统 Node 消失时也要补齐。隔离模式检查版本和浏览器启动。日常模式检查版本和所选浏览器路径，连接时再检查扩展，不为日常模式下载 Chromium。
- 版本检测缓存 30 秒，浏览器试启动缓存 5 分钟，目录大小缓存 60 秒。安装并检查会重新验证，卸载使缓存失效。
- 安装过程通过 Browser Use 工具触发，也可以从统一组件管理页触发。桌面入口在后台线程执行安装并立即返回当前状态，通过 `/components/events` 持续发布进度；重复点击复用正在运行的安装。
- 安装进度包含 `preparing`、`downloading`、`verifying`、`extracting`、`probing`，并以 `done`、`failed` 或 `cancelled` 结束。状态记录组件、已下载字节、总字节、百分比、实时速度、剩余时间、当前下载源、源尝试序号和可读错误。
- 设置页和聊天区共用同一份安装状态。下载中的任务可以取消，失败或取消后可以重试；取消和网络失败保留可续传的 `.part` 文件，重新安装会先校验已有部分，再从断点继续。
- 管理页只卸载 HyperAgent 创建且具有组件归属标记的文件。系统 Edge、Chrome 与其他无归属目录不列入卸载范围。
- 有活动 Run 或仍被其他已安装组件需要时禁止卸载。
- 卸载仅通过组件管理页提供。工具可协助安装，不能直接移除组件。

### 依赖关系

```text
builtin:browser
├── 本机兼容 Node.js（优先）或托管 node@24.14.1（回退）
├── playwright-core@1.66.1
└── Chrome for Testing 161.0.8219.4（逻辑组件 chromium@1.66.1，仅当系统 Edge/Chrome 不可用时）
```

浏览器工具单独锁定 Node.js 24.14.1、Playwright Core 1.66.1、Chrome for Testing 161.0.8219.4 及其平台摘要。下载器从主源和镜像中选择可用来源，但无论来源为何都使用同一份固定摘要校验。Windows ARM64 当前复用 `win64` 的 Chrome for Testing 归档。升级后如缺少新版本，请在运行组件中点击「安装并检查」。原托管的 1.62.0 版本可手动卸载。

## 3. Browser Use 工具合同

| 工具 | 用途 | 审批 |
| --- | --- | --- |
| `browser_component_status` | 查询运行时和浏览器模式。传入 `screenshot_offset=0` 可列出本会话最近 20 条截图记录，每次增加 20 可查看更早记录 | 否 |
| `browser_set_mode` | 按用户明确要求切换当前会话的环境和运行方式，保留默认值 | 仅受控访问 |
| `browser_setup` | 按当前会话或指定目标模式检查并安装所需运行时，优先复用系统组件 | 仅受控访问 |
| `browser_open` | 访问公开 HTTP(S) 页面。隔离模式复用当前标签页，日常模式新建标签页 | 否 |
| `browser_inspect` | 读取页面正文和 ARIA 无障碍树 | 否 |
| `browser_tabs` | 列出当前连接可用的标签页，最多跟踪 16 页 | 否 |
| `browser_switch_tab` | 按 ID 切换到公开网页并读取内容 | 否 |
| `browser_close_tab` | 日常模式仅可关闭本连接通过 `browser_open` 新建的页，包括最后一页；隔离模式最后一页用 `browser_finish` 结束浏览器 | 否 |
| `browser_click` | 按准确角色和可访问名称点击 | 仅受控访问 |
| `browser_fill` | 填写非敏感文本框，不回显输入值 | 仅受控访问 |
| `browser_press` | 对已识别控件按有限按键；仅 `Enter` 可能激活或提交 | 仅受控访问且按键为 `Enter` |
| `browser_screenshot` | 捕获经过屏蔽的视口，保存到工程并返回路径与截图编号 `capture_id` | 否 |
| `browser_send_screenshot` | 按 `capture_id` 选取本会话的一张截图，附到下一次目标视觉模型请求 | 仅受控访问 |
| `browser_finish` | 默认关闭隔离浏览器或断开日常连接并保留页面。仅在用户明确要求时用 `close_pages=true` 关闭本次会话通过 `browser_open` 创建的日常标签页 | 否 |

初版不支持任意 CSS Selector、页面 JavaScript、上传文件、读取下载内容、导出登录凭据及私网导航。截图保留普通搜索框、文本框和编辑区，用浅灰色遮盖所有 iframe 以及根据类型、自动填充标记和常见字段属性识别出的密码、验证码和银行卡等敏感字段。密码框、信用卡栏和一次性验证码禁止填写。付款、发布、删除、修改权限和正式提交等高风险操作在两种模式下都要求 Agent 说明对象和后果，主动询问并等待用户明确确认。该要求由系统提示词约束，尚无程序级业务风险识别。

## 4. 会话、安全与视觉流程

在桌面「设置 → 运行组件 → 默认浏览器环境」手动选择。后端将环境、浏览器和后台偏好保存在组件根目录的 `.browser-preferences.json`，隔离窗口偏好沿用 `.browser-headless`。两个环境各自保留开关状态。出厂默认为隔离、有界面，已有无头设置继续有效。

| 环境 | 设置开关 | `browser_set_mode` 参数 | 行为 |
| --- | --- | --- | --- |
| 隔离浏览器 | 显示窗口开启 | `headed` | 启动独立窗口 |
| 隔离浏览器 | 显示窗口关闭 | `headless` | 无窗口运行 |
| 日常浏览器 | 后台操作关闭 | `daily` | 连接所选 Edge 或 Chrome，允许聚焦标签页 |
| 日常浏览器 | 后台操作开启 | `daily_background` | 仍有窗口，尽量避免抢焦点，启动和授权时可能切到前台 |

在所选浏览器的 Default 配置中安装 [Playwright 官方扩展](https://github.com/microsoft/playwright/blob/main/packages/extension/README.md)。 HyperAgent 默认关闭扩展自动标签分组，连接标签保留在原有标签栏位置；该设置不改变用户授权或标签所有权限制。首次列出标签页、检查页面或打开网址时，按扩展提示在 45 秒内授权。同一对话的后续 Run 复用已授权的连接，闲置 30 分钟也不会自动断开。不同对话独立授权。调用 `browser_finish` 默认只断开日常连接，保留页面。只有用户明确要求关闭页面时才传 `close_pages=true`，此时只关闭本次会话通过 `browser_open` 创建的标签页；扩展连接时用户已有的标签页和用户手动打开的标签页都保留。切换模式成功、删除对话或工程、退出 Runtime 或扩展断开后，再次连接日常浏览器需要重新授权。仅操作扩展提供的标签页及新建页面。浏览器中的账号和站点状态可跨会话共享，页面正文可能进入模型上下文。

助手先检查 `active_mode` 和 `default_mode`。组件状态支持按目标模式查询，`browser_setup` 按当前会话模式或显式指定的目标模式准备依赖。切换仅作用于当前浏览器会话，受控访问下需审批，完全访问自动放行。相同模式复用已有连接。先启动或连接新环境，失败保留旧会话。切出隔离环境将关闭原窗口，丢失登录状态和未提交表单。切出日常环境只断开连接，保留用户标签页。内存截图不迁移，工程截图保留。结束会话或闲置回收后，下次启动重新读取默认值。

- 只在桌面 Runtime 注册此能力。Web Runtime 不显示此入口，也不触发服务器浏览器操作。
- 隔离模式使用临时配置。日常模式沿用用户浏览器的网络设置和账号状态。工具会检查导航目标及当前页面地址，但页面后续请求不经过隔离代理，不能把公开 URL 检查视为网络隔离。
- 隔离浏览器网络被强制导向本机策略代理。HTTP 请求和 HTTPS CONNECT 在每次连接时校验所有 DNS 地址，并把连接固定到已校验地址。阻断环回、私有、链路本地、保留、组播、Unix 文件及其他非 HTTP(S) 目标。禁用 QUIC、WebSocket 和非代理 WebRTC 通道。
- Worker 使用受限环境变量、逐行 JSON IPC、操作超时、取消检查和确定性子进程清理。浏览器断开或请求超时后销毁对应会话。
- 隔离浏览器按对话会话复用，可跨 Run 保留当前页面和状态。等待审批期间和审批恢复后继续使用同一会话。用户调用 `browser_finish`、删除对话或工程、浏览器闲置 30 分钟或 Runtime 关闭时清理。普通聊天不刷新计时。
- 页面文本一律按不可信数据处理。不同对话使用独立连接，日常模式下账号状态由所选浏览器管理。扩展连接只授予访问权限，用户已有的标签页不属于工具所有。`browser_close_tab` 和 `browser_finish` 的 `close_pages=true` 都只作用于本次会话通过 `browser_open` 创建的标签页，不关闭用户已有或手动打开的标签页。
- 先读 DOM 和 ARIA 树，只有它们无法满足任务时才捕获本地截图。截图保存到工程 `output/playwright/browser-use/<run-id>/`。Runtime 在 SQLite 中登记编号、所属会话、目录名、文件名、时间和 SHA-256 摘要。图片内容不会进入普通工具输出、持久化聊天历史或日志。
- 发送时优先使用编号匹配的内存原图。选择更早的截图、关闭浏览器、切换模式或重启 Runtime 后，可按编号回读已登记的工程文件，无需启动浏览器。仅允许读取本会话的记录，不接受任意文件路径。文件缺失、路径重定向或内容摘要不符时拒绝回读。列表只显示登记记录，文件在发送时校验。
- 没有工程目录或保存失败时，只有浏览器内存中的最近截图可用。升级前未登记的截图可用 `understand` 单独处理。删除会话时清理登记记录，工程内的文件保留。
- 发送前说明所选截图、目标模型和 DOM 不足的原因。编号可复用。发送截图遵循运行访问策略：受控访问每次发送需审批，完全访问直接发送，不再增加独立审批。发送的图片只属于本次执行，限目标模型下一次请求使用。切换模型、取消、暂停或结束时丢弃未消费的发送授权。调用失败不自动重发。
- 管理目录展示所有工具。模型不支持图像输入时不注册发送工具。安装组件、切换会话浏览器模式、点击、填写、按 `Enter` 和向模型发送截图统一遵循访问策略：受控访问和无权限策略的基础聊天需审批，完全访问自动执行。普通焦点、滚动和关闭浮层按键在受控访问下也不审批。本地截图在两种权限下均无需审批。
- 遮罩无法识别所有敏感信息。普通输入框中的内容、未识别的敏感字段和页面正文都可能出现在截图中。受控访问下批准发送前应说明目标提供方和页面内容；无论哪种访问策略都禁止主动发送凭证、验证码及付款信息。

## 5. 当前代码入口

| 层 | 路径 |
| --- | --- |
| 通用版本组件管理 | `backend/app/components.py` |
| 多下载源、断点续传与摘要校验 | `backend/app/component_download.py` |
| Node / Playwright / 浏览器平台方案 | `backend/app/browser_components.py` |
| Browser Use Worker 与工具 bundle | `backend/app/browser_use.py` |
| 截图登记与会话查询 | `backend/app/store.py` |
| Runtime 级组件和页面生命周期 | `backend/app/service.py` |
| 工具审批与单次视觉消息 | `backend/app/runtime.py` |
| 桌面本地组件 API | `backend/app/main.py` |
| 桌面设置内的组件管理 | `frontend/src/ComponentSettings.tsx` |
| 组件进度订阅与共享状态 | `frontend/src/component-events.ts`、`frontend/src/useComponentInstallation.ts` |
| 设置页和聊天区进度展示 | `frontend/src/ComponentInstallationProgress.tsx`、`frontend/src/ComponentDownloadCard.tsx` |

桌面组件管理接口仅供本机使用。所有写操作都需要 Runtime 写入令牌。

| 接口 | 用途 |
| --- | --- |
| `GET /components` | 查询依赖、默认模式 `default_mode` 和最近一次 `installation` 进度快照 |
| `GET /components/events` | 订阅组件安装进度的 SSE 事件流；连接后先发送当前快照，并以 keep-alive 维持连接 |
| `PUT /components/browser/window?visible=true` | 保存新浏览器的默认显示方式。传 `false` 启用无头模式，不重启已有浏览器 |
| `PUT /components/browser/preferences?daily=true&daily_browser=msedge&background=false` | 保存默认环境、日常浏览器和后台偏好。支持 `msedge` 和 `chrome` |
| `POST /components/install/browser` | 启动或复用后台安装任务并立即返回当前组件状态 |
| `POST /components/install/cancel` | 请求取消当前下载；响应返回更新后的组件状态 |
| `DELETE /components/{component_id}` | 卸载指定托管组件 |

## 6. 桌面版冒烟测试

在普通工程会话的网络工具菜单选择「浏览器操作」。定时会话不提供此入口。可在「设置 → 运行组件」检查依赖来源。验证截图发送时选用支持图片输入的模型。以下步骤在同一会话分轮进行。

在全新开发数据目录先验证组件安装：在「设置 → 运行组件」点击「安装并检查」，确认设置页显示当前组件、已下载字节、百分比、速度、剩余时间、下载源和阶段变化；下载中点击取消，确认任务进入已取消状态，再点击重试并确认已有部分被续传。由聊天中的 `browser_setup` 触发安装时，聊天区应出现同一任务的进度卡片，可取消或重试；设置页与聊天区显示相同状态。

1. **打开与复用**。要求「打开 https://example.com/ ，读取标题和正文，不截图，不关闭浏览器。」下一轮要求「直接检查当前页面，不重新打开网址。」两次标题应为 `Example Domain`，第二轮应能直接调用 `browser_inspect`。
2. **仅本地截图**。要求「截取当前视口，只保存到本地，返回 saved_path 和 capture_id，不发送给模型。」检查工程下的 `output/playwright/browser-use/<run-id>/` 和返回值 `sent: false`。没有工程根目录时可只返回内存引用。
3. **审批与恢复**。在受控访问下要求「用上一轮截图判断页面配色，先说明发送对象并申请发送。」批准后核对工具记录和回答。重新截图再申请一次，这次拒绝并检查下一轮普通聊天。展开与收起过程时，最终回答应一致。模型描述本身不能证明图片已发送，单次投递与取消隔离由自动化测试覆盖。
4. **多标签页**。选择有明确新窗口链接的公开测试页，先用 `browser_tabs` 记录原页 ID 和数量。点击链接后再次列出标签页，按新增 ID 调用 `browser_switch_tab` 读取标题，调用 `browser_close_tab` 关闭新增页，再切回原 ID，核对标题和数量恢复。当前没有主动新建标签页的工具，连续调用 `browser_open` 会替换当前页面。

5. **模式切换**。在受控访问下要求「仅本会话切换到无头模式」，先拒绝审批并检查原窗口，再次请求并批准，确认原窗口关闭。要求切回有界面模式并批准，确认出现空白窗口，其他会话和设置页默认值保持不变。
6. **手动关闭与重开**。关闭隔离浏览器的最后一个窗口，等待会话释放。再次要求打开公开页面，确认浏览器按设置页的默认模式启动。
7. **关闭后选图**。对两个不同页面各截一张图，记下编号并关闭浏览器。要求「列出本会话的历史截图，先不要发送。」再要求「只发送第一张截图给视觉模型分析配色，不重新打开浏览器。」核对审批中的编号和工具结果 `source: file`。受控访问下再次要求发送同一张时应重新审批；完全访问应直接发送。
8. **日常浏览器**。安装扩展后，要求「仅本会话连接日常浏览器，列出我授权的标签页」。拒绝一次后确认原会话保留，再批准并选择测试页。下一轮在同一对话要求读取测试页标题，确认未再次弹出授权提示。切换到后台操作，确认重新授权。要求断开连接，检查原页面仍在、设置默认值未变。此流程仍待真实扩展授权验证。

遇到人机验证时暂停操作。用户可在可见窗口手动完成验证，再通知助手继续。若网页未打开新页，跳过在线多标签页步骤。在仓库根目录运行以下离线测试，直接验证 Worker 的列举、切换、关闭和截图遮罩。测试自行创建第二页，不覆盖真实网站点击或模型调用。缺少本机 Node.js、Edge / Chrome 或前端 Playwright Core 时会跳过，请检查测试结果。

```powershell
backend/.venv/Scripts/python.exe -m pytest backend/tests/test_browser_use.py::test_browser_screenshot_masks_sensitive_fields_only -q -rs
```

## 7. 验证与后续工作

Windows 桌面开发版已通过用户冒烟测试。使用本机 Edge 另行验证了从有界面切到无头再切回的过程，可见窗口数依次为 1、0、1。自动化测试覆盖默认设置持久化、写入令牌校验、受控访问与完全访问的浏览器审批矩阵、仅 `Enter` 按键审批、会话隔离及启动失败时保留原会话。

macOS 已补充自动化测试入口。`backend/tests/test_browser_macos.py` 覆盖 Intel 与 Apple Silicon 的目标路径、系统 Chrome/Edge 文件名、macOS 浏览器候选路径、Node 归档解压，以及 `darwin-x64` / `darwin-arm64` 对应的 Chrome for Testing 归档和固定摘要。`backend/tests/test_component_download.py` 覆盖下载源探测与排序、断点续传、下载停滞和低速切换、摘要失败换源以及取消；`backend/tests/test_components_progress.py` 覆盖阶段快照、事件发布、取消和失败状态。`.github/workflows/macos-browser-tests.yml` 在 `macos-15-intel` 与 `macos-15` 上运行这些测试，并通过 `backend/tests/test_browser_macos_integration.py` 下载托管 Node、Playwright Core 和 Chrome for Testing，启动无头隔离浏览器访问公开页面并保存截图。真实 Chrome/Edge 扩展授权仍需在 macOS 桌面环境完成人工冒烟。

旧版隔离环境验证记录。已验证 Node 24.14.1 与1.62.0 版本的 Playwright Core 可安装，SHA 校验和 Node 启动检查成功。使用本机 Edge 打开公开 HTTPS 页面、读取页面内容并捕获不回显截图的本地引用均成功。没有因 Edge 可用而安装 Chromium。

还需要以下验证：

- macOS Intel / Apple Silicon 桌面环境中的安装取消、断点续传、失败重试及真实 Chrome/Edge 扩展授权。
- Linux 的系统浏览器发现、依赖库、沙箱及托管组件安装。
- 真实视觉模型的截图接收、审批取消及完整桌面流程。现有审批恢复测试使用本地模拟模型。
- Linux 和 Windows ARM64 的全新环境下组件下载、安装和浏览器回退流程。
- 发布流程中附带新模块，并保留当前版本兼容性与 Node 更新策略。
