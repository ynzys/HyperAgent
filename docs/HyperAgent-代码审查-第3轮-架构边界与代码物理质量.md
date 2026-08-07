# HyperAgent 代码审查第 3 轮：架构边界与代码物理质量

> 日期：2026-08-06
>
> 基线：`54461ea`
>
> 状态：只读审查结论。本轮不修改源码。

## 检查范围

本轮按《HyperAgent 代码审查维度计划》的第 3 轮执行，重点检查模块职责、依赖方向、状态所有权、过大文件、重复/死代码和测试边界。文件大小只作为线索；只有当它已经造成真实耦合、变更风险或测试困难时才列为问题。

实际核查包括：

- GitNexus 查询 `architecture boundaries module responsibilities app state store runtime preview settings`。
- 源码行数和定义数量扫描。
- 抽样阅读 `frontend/src/App.tsx`、`frontend/src/useRunLifecycle.ts`、`frontend/src/useWorkspaceNavigation.ts`、`backend/app/main.py`、`backend/app/store.py`、`backend/app/service.py`、`frontend/src/Settings.tsx`、`frontend/src/preview/PreviewRail.tsx`。

主要物理指标：

| 文件 | 行数 | 观察 |
|---|---:|---|
| `backend/app/store.py` | 1463 | 单个 `Store` 类覆盖迁移、Project、Conversation、Run、Event、Compaction、Approval、Profile、Settings、Model catalog |
| `backend/app/main.py` | 873 | API schema、middleware、资源文件操作、系统打开、模型配置和所有路由集中在一处 |
| `backend/app/runtime.py` | 796 | DeepAgents 适配、工具权限、流式桥接、压缩和取消逻辑集中 |
| `frontend/src/App.tsx` | 611 | Shell 布局、Project/Chat 选择、Run 状态、模型选择、Settings、Preview 总装 |
| `frontend/src/Settings.tsx` | 560 | 模型、上下文、Web、权限、外观配置集中 |
| `frontend/src/preview/PreviewRail.tsx` | 504 | 资源树、编辑、Web 预览、图片缩放、外部打开集中 |

## 已确认问题

### A-1 中高：Run 生命周期所有权被拆在 `App.tsx` 与 `useRunLifecycle.ts` 两侧

- 位置：`frontend/src/App.tsx:122-138`、`frontend/src/App.tsx:348-366`、`frontend/src/App.tsx:465-476`、`frontend/src/useRunLifecycle.ts:170-210`、`frontend/src/useRunLifecycle.ts:231`
- 证据：`App.tsx` 负责从 `detail.runs` 推导 active Run、标记 `MARK_CONVERSATION_RUN`，但真正拥有 SSE stream、`watchedRunIdsRef`、`finishRun()` 和串接下一个 Run 的是 `useRunLifecycle`。`watchRun()` 只在 hook 内部可见，`selectConversation()` 只能标记 active，不能确保订阅。
- 实际影响：这不是纯拆分风格问题。第 1 轮已确认两个真实缺陷都落在这个边界上：重新打开/选中 active Chat 后不会重新订阅 SSE；`finishRun()` 先拆 stream 后刷新失败会留下 running 状态。根因都是 Run 状态和 Run 订阅的所有权不在一个模块里。
- 置信度：高。
- 建议：当前修复第 1 轮缺陷时顺手收束边界，不建议单独做大重构。最小方向是让 `useRunLifecycle` 暴露 `watchRun`/`ensureRunWatched` 或接管 `selectConversation` 后的 active Run 恢复；更彻底的方向是引入一个 `useConversationSelection`，把 detail 加载、active Run 检测和订阅恢复放在同一处。

### A-2 中：后端路由层穿透 `Store` 私有方法，Profile/secret 边界没有独立服务层

- 位置：`backend/app/main.py:900-904`、`backend/app/main.py:946-962`、`backend/app/main.py:968-996`、`backend/app/main.py:1003-1057`、`backend/app/store.py:1499`
- 证据：`main.py` 在 6 个模型配置路由中直接调用 `store._profile_or_raise()`。同一区段还直接组合 `Store`、`LocalEnvStore` 和 `fetch_openai_model_catalog()`，负责 API key 明文读取、保存、模型发现和 catalog 响应组装。
- 实际影响：第 2 轮的 `GET /model-profiles/{id}/api-key` 敏感读取和模型发现外联边界都集中在这段 route 代码里。因为 secret 读取策略没有独立服务层，路由层很容易把“普通 profile 查询”和“敏感 key 读取/外联”混在一起。
- 置信度：高。
- 建议：当前修复第 2 轮安全问题时，不需要拆整个 `main.py`，但应先把模型配置相关逻辑收进一个小的 `ModelProfileService` 或至少补 `Store.profile_or_raise()` 公共方法，并把 secret 读取、catalog discovery、response shape 统一到服务函数里。目标是让 route 只做 HTTP 输入输出和错误映射。

### A-3 中低：核心状态类型从 UI 组件文件反向导入，形成概念层倒挂

- 位置：`frontend/src/app-state.ts:1-4`、`frontend/src/Settings.tsx:34-37`
- 证据：`app-state.ts` 是全局 reducer 和状态模型，却从 `Settings.tsx` 导入 `ThemePreference`、`AccentPreference`。虽然这是 type-only import，运行时不会生成循环依赖，但概念上核心状态层依赖了具体 Settings 组件文件。
- 实际影响：当前没有发现构建或运行时错误；风险在于后续拆分 Settings、懒加载 Settings 或复用 app-state 时，会把 UI 组件文件拉进状态模型依赖边界，增加不必要的变更耦合。
- 置信度：中。
- 建议：记录待办。下次触碰主题/外观设置时，把 `ThemePreference`、`AccentPreference` 移到 `app-state.ts` 或新建 `appearance-types.ts`，由 `Settings` 反向消费共享类型。

## 已核查但不升级为问题

- `Settings.tsx` 和 `PreviewRail.tsx` 都偏大，但当前职责仍分别围绕“设置页”和“预览工作区”两个产品面；没有足够证据证明行数本身已经造成错误。后续如果继续增加设置分区或预览能力，再按 section/hook 拆分更合适。
- `backend/app/store.py` 已经明显超过舒适维护区间，但当前测试直接覆盖了 store 的跨表不变量。若立刻按表拆 repository，容易引入事务边界回归；更适合在第 4/10 轮确定 schema 新基准后再做有目标的拆分。
- 没发现明显的前后端循环依赖。前端存在少量 type-only 边界倒挂，已在 A-3 记录；后端导入方向基本是 `main -> service/store`、`service -> runtime/store`、`runtime/store -> models`。
- 未发现 `dangerouslySetInnerHTML`、`innerHTML`、`eval()` 这类死代码/危险残留；本项不列问题。

## 测试缺口

- 第 1 轮的 active Run 恢复缺陷目前缺少 App/hook 级回归测试；它也是 A-1 的最佳边界验证。
- 第 2 轮安全修复时需要覆盖模型配置服务边界：无令牌不能读取明文 key、模型发现不能被恶意 Host 链调用。
- 如果未来拆 `Store`，需要先冻结事务级回归：项目删除、会话删除、Run 队列、approval、compaction、profile 删除和 model catalog 级联。

## 处理建议

1. A-1 随第 1 轮缺陷修复一起处理，优先级最高。
2. A-2 随第 2 轮安全修复一起处理，保持小服务/公共方法级别，不展开全量后端重构。
3. A-3 记录为轻量待办，不阻塞当前轮次。
4. `Store`、`Settings`、`PreviewRail` 的文件大小先作为后续修改时的拆分线索，不单独发起重构。
