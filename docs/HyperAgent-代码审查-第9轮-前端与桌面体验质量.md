# HyperAgent 代码审查：第 9 轮 — 前端与桌面体验质量

日期：2026-08-07

本轮检查加载、空态、失败、取消、恢复、长会话下的状态表现，前端缓存与 API 状态同步，桌面壳与浏览器开发路径的一致性，以及键盘操作、焦点、可访问性和明显渲染性能问题。

本轮不把个人视觉偏好转成整改项。只记录会影响真实使用、可达性、恢复能力或桌面一致性的点。

## 1. 检查范围

主要对照文件：

- `frontend/src/App.tsx`：整体 shell、布局、notice、transcript、preview 开关。
- `frontend/src/useRunLifecycle.ts`：Run/SSE 体验问题沿用第 5 轮结论。
- `frontend/src/useWorkspaceNavigation.ts`、`WorkspaceProjectList.tsx`、`ConversationRow.tsx`：项目/Chat 列表、排序、删除、菜单。
- `frontend/src/Composer.tsx`、`ModelPicker.tsx`、`Settings.tsx`：输入、模型选择、权限菜单、设置页面。
- `frontend/src/preview/PreviewRail.tsx`、`ResourceTree.tsx`、`ResourceContentView.tsx`：资源树、文件/网页/图片预览、native webview。
- `frontend/scripts/tauri-smoke.mjs`、`frontend/src-tauri/src/lib.rs`：桌面壳 smoke 与 native preview 桥。
- 相关前端测试：`App.test.tsx`、`PreviewRail.test.tsx`、`Composer.test.tsx`、`Settings.test.tsx`、`useRunLifecycle.test.ts`。

辅助工具：

- GitNexus `query` 用于定位前端/桌面体验相关入口；结论以源码和测试为准。

## 2. 总体结论

前端/桌面体验已经具备可用产品雏形：空态、loading、notice、归档提示、Run active strip、权限菜单、上下文估算、预览最大化、布局持久化、native preview 驻留、Web/Markdown 外链隔离等都有实现或 smoke 覆盖。

最值得处理的体验问题并不在 UI 视觉，而在三个“会卡用户”的边界：

- 第 5 轮已确认的 SSE/Run 收尾恢复问题，会直接造成前端 running 状态卡住。
- 排序交互只注册 PointerSensor，拖拽排序对键盘用户不可完成。
- Project 删除仍使用 `window.confirm`，而 Chat 删除已有自定义确认弹窗；同类破坏性动作体验不一致，也难以做更细的状态/测试控制。

## 3. 发现的问题

### U-1：Run/SSE 状态恢复缺口会表现为用户可见的“卡住”

优先级：P2  
置信度：高  
建议处理：当前修复

证据：

- 第 5 轮已确认：`api.events()` 在 EventSource `onerror` 时直接触发 `"end"` 并关闭 stream：`frontend/src/api.ts:195-203`。
- 第 5 轮已确认：`finishRun()` 刷新失败缺少 `finally`，可能留下 active/run watcher 状态。
- UI 层通过 `isSelectedConversationRunning` 控制 Composer stop/send 状态，并在 transcript 中显示 “Run active”：`frontend/src/App.tsx:623-632`。

影响：

- 用户看到的是 Chat 仍在 running、不能自然恢复发送/模型切换/归档/删除。
- 这比普通错误 notice 更严重，因为它会阻断下一步操作。

建议：

- 与第 5 轮 R-1/R-2 一起修，不在本轮另起一套前端状态方案。
- 修复后补 UI 回归：SSE transient error、finish detail 刷新失败、重新打开 active Chat 恢复订阅。

### U-2：项目和 Chat 排序只注册 PointerSensor，缺少键盘排序能力

优先级：P2  
置信度：高  
建议处理：当前修复或短期补齐

证据：

- `WorkspaceProjectList` 的项目排序和 Chat 排序都只用 `useSensor(PointerSensor, { activationConstraint: { distance: 6 } })`：`frontend/src/WorkspaceProjectList.tsx:121-124`。
- 拖拽 handle 是 button，并接入 dnd-kit attributes/listeners：`frontend/src/WorkspaceProjectList.tsx:18-28`、`frontend/src/WorkspaceProjectList.tsx:41-48`。
- 没有注册 `KeyboardSensor` 或 `sortableKeyboardCoordinates` 等键盘排序策略。
- 菜单里有 “Pin to top” 作为部分替代，但它不能完成任意位置重排：`frontend/src/WorkspaceProjectList.tsx:162-163`、`frontend/src/ConversationRow.tsx:56-63`。

影响：

- 鼠标/触控用户可拖拽；键盘用户无法完成同等排序任务。
- 排序是当前产品核心导航体验之一，不是边缘设置项。

建议：

- 为两个 DnDContext 增加 KeyboardSensor，并按 dnd-kit sortable 推荐方式配置键盘坐标。
- 或在菜单中提供完整的 Move up / Move down 操作。若短期只保留 Pin to top，应在可访问性债务中明确。
- 增加一条前端测试，覆盖键盘方式调整项目/Chat 顺序后调用 reorder API。

### U-3：Project 删除使用 `window.confirm`，与 Chat 删除确认体验和测试控制不一致

优先级：P3  
置信度：高  
建议处理：短期统一；不阻塞当前主线

证据：

- Project 删除直接调用 `window.confirm(...)`：`frontend/src/useWorkspaceNavigation.ts:193-195`。
- Chat 删除使用 `DeleteConversationDialog` 受控组件：`frontend/src/App.tsx:440-463`、`frontend/src/App.tsx:643-644`。
- 两者都是破坏性动作；Project 删除影响范围更大，包含 chats、runs、approvals、artifacts 和 runtime history。

影响：

- 原生 confirm 难以统一主题、按钮文案、焦点管理、测试断言和“正在删除”状态。
- Project 删除比 Chat 删除风险更高，但确认体验反而更粗糙。

建议：

- 复用/扩展现有删除确认组件，增加 Project 删除弹窗。
- 保持文案当前边界：“不会删除本地源目录”。
- 该问题不要求重构数据删除逻辑，只统一 UI 层确认。

### U-4：弹出菜单/选择器缺少明确焦点管理与菜单键盘导航

优先级：P3  
置信度：中高  
建议处理：记录待办；与可访问性回归一起做

证据：

- Project/Conversation 菜单使用 `role="menu"` / `menuitem`，但打开后没有把焦点移入菜单，也没有 ArrowUp/ArrowDown/Home/End 的 roving focus：`frontend/src/WorkspaceProjectList.tsx:162-163`、`frontend/src/ConversationRow.tsx:54-64`。
- `ModelPicker` 使用 `role="dialog"` 和 menu 列表，但打开后同样没有明确 focus trap 或初始焦点：`frontend/src/ModelPicker.tsx:56-82`。
- Composer 权限菜单有 Escape/outside click cleanup：`frontend/src/Composer.tsx:109-123`，但也没有完整菜单键盘导航：`frontend/src/Composer.tsx:172-184`。

影响：

- Tab 键仍可逐个进入按钮，因此不是不可用。
- 但对于 role=menu/dialog 的语义，屏幕阅读器和键盘用户预期会有更明确的焦点进入、Escape 关闭和方向键导航。

建议：

- 不要一次性引入复杂 headless UI 重构。
- 先为最常用菜单补：打开后 focus 第一个可选项、Escape 返回触发按钮、ArrowUp/Down 在菜单项间移动。
- 对 `ModelPicker` 明确它是 popover/menu 还是 dialog，角色不要混用。

## 4. 已检查且表现较好的点

### 空态、loading、notice 和归档提示已经覆盖主要路径

- 没选 Chat 时有 Start in a project / New chat 空态：`frontend/src/App.tsx:623`。
- 选中 Chat 加载时有 `role="status"`：`frontend/src/App.tsx:623`。
- 全局 notice 用 `role="alert"` 并可 dismiss：`frontend/src/App.tsx:643`。
- 归档 Chat 会阻止发送/模型切换，并有状态提示：`frontend/src/App.tsx:624`、`frontend/src/Composer.tsx:170-190`。

### 布局和 preview 生命周期比普通 demo 稳

- Layout 偏好从 localStorage 读取并 clamp 到当前 viewport：`frontend/src/App.tsx:48-70`。
- preview/sidebar resizer 有 `role="separator"`、`tabIndex=0` 和键盘左右调整：`frontend/src/App.tsx:612`、`frontend/src/App.tsx:642`。
- preview 工作区有 LRU 上限 `MAX_WORKSPACES = 12`，避免跨项目/Chat 无界增长：`frontend/src/preview/PreviewRail.tsx:38-40`、`frontend/src/preview/PreviewRail.tsx:118-134`。

### Native preview 的桌面路径已有较强 smoke

- Tauri smoke 使用隔离数据根和专用端口启动 Runtime：`frontend/scripts/tauri-smoke.mjs:92-101`。
- 覆盖原生预览隔离、Ctrl+R、Settings 覆盖/恢复、local link 新开预览、Markdown 外链不替换 shell、编辑/关闭/重开保持 webview 驻留：`frontend/scripts/tauri-smoke.mjs:141-204`。
- Rust 侧拒绝预览新窗口默认导航，改为向主窗口发 open request：`frontend/src-tauri/src/lib.rs:193-205`。
- React native preview listener 对 StrictMode cleanup 有处理：`frontend/src/preview/ResourceContentView.tsx:127-164`。

### 资源预览降级路径清晰

- Office/未知文件提示外部打开：`frontend/src/preview/ResourceContentView.tsx:342-345`。
- Markdown HTTP(S) 链接转为 web open request，不直接导航 app shell：`frontend/src/preview/ResourceContentView.tsx:349-361`。
- 图片预览支持 fit、zoom、pan，并显示 zoom badge：`frontend/src/preview/ResourceContentView.tsx:327-331`。

## 5. 测试建议

1. 跟随第 5 轮修复补 Run 恢复类测试：
   - SSE transient error 不应让 UI 卡死；
   - finishRun detail 刷新失败仍清理本地 running marker；
   - 重新打开 active Chat 恢复订阅。
2. 补键盘排序测试：
   - 项目排序；
   - Chat 排序。
3. Project 删除弹窗化后补一条确认/取消测试。
4. 可访问性 smoke 不必上来就做完整 axe 矩阵，先覆盖菜单打开后的焦点和 Escape 返回。

## 6. 建议处理顺序

1. 先修 Run/SSE 状态恢复，这是当前最影响用户继续工作的体验问题。
2. 补键盘排序能力；这个改动小、价值高。
3. 统一 Project 删除确认体验。
4. 菜单焦点管理作为可访问性小批次推进，不做大规模 UI 框架替换。
