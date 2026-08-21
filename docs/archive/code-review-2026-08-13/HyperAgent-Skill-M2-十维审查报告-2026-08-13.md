# HyperAgent Skill M2 十维审查报告

> 审查日期：2026-08-13  
> 审查范围：仅覆盖 M2 Skill 的发现、安装、Run 加载、权限、审计与 Settings/Composer UI；不审查无关 Runtime 功能。  
> 基线：`55629d0 fix: show message timestamps and prune skill snapshots` 之后的工作区；本报告不包含、也未修改现有未提交 UI 文案和预览图标工作。  
> 结论：审查初始发现 6 项 P1、6 项 P2；P1-3 已完成同名作用域并列，P1-4 已完成 Windows reparse point 边界收拢，P1-5 已完成 Git 凭据脱敏，P1-6 已通过移除每 Run 目录复制处理。快照相关的 P1-1、P1-2 随 P1-6 一并失效。

## 审查方法与验证

- 对照 [代码审查十轮维度模板](../../HyperAgent-代码审查维度计划.md) 逐轮检查。
- 阅读实现与合同：`backend/app/skills.py`、`service.py`、`runtime.py`、`main.py`、相关测试、`SkillSettings.tsx`、`Composer.tsx`、`api.ts`、能力扩展指南。
- 使用 GitNexus 核对关键调用面：历史快照入口曾影响启动、执行/恢复及快照测试；当前 `install_git` 的调用面包括安装、重新安装和其测试。
- 定向故障注入和快照竞态结论保留为历史审查证据；每 Run 目录复制已移除，当前运行时直接挂载安装目录。
- 在 Windows 以 junction 指向项目外目录验证：修复前项目 `.hyperagent/skills` 可被扫描，现已补充 reparse point 防护和专用回归测试。
- 自动验证：
- `backend/.venv/Scripts/python.exe -m pytest -q`（工作目录 `backend`）：271 passed。
  - `npm test -- --run`（工作目录 `frontend`）：20 files、141 tests passed。
  - `npm run build`（工作目录 `frontend`）：通过；仅有既存的单包超过 500 kB Vite 警告。
- 从仓库根直接执行 pytest 会被三个无权限 `test-tmp*` 目录阻断收集；从 `backend` 的已配置 `testpaths = ["tests"]` 执行全量测试正常。这是测试入口环境问题，不影响上述 267 项结果。

## 已确认问题

### 后续处理记录（2026-08-13）

- P1-3 已按产品决策关闭：同名全局与项目 Skill 允许同时访问，不再将项目目录定义为对全局目录的物理覆盖。运行时向模型暴露 `global/<name>` 与 `project/<name>` 两个独立条目，Composer 生成相应的显式 `/skill` 前缀；未带作用域的名称仍默认项目来源。两个真实资源路径继续只读挂载。

### P1-1 快照创建失败会留下永久排队的 Run

**证据（历史实现）**

- `RuntimeService._prepare_start()` 先由 `store.begin_run()` 持久化用户消息和 `queued` Run，再调用 `skill_manager.snapshot_for_run()`。
- 若快照创建因磁盘、权限、目录校验或 I/O 失败，调用直接异常，没有回滚，也没有将该 Run 置为终态。
- 后续发送会加入这个仍为 `queued` 的 Run；其没有被启动任务接管。Runtime 重启时才会通过 `interrupt_incomplete_runs()` 统一中断。

**影响**

一次快照文件失败可造成用户本次请求丢失执行机会，且同一会话后续输入被错误合并到这个卡住的 Run。

**位置（历史实现）**

- `backend/app/service.py`：`_prepare_start()`，约 205-216 行。
- `backend/app/store.py`：`begin_run()`，约 918-940 行；`interrupt_incomplete_runs()`，约 1109 行。

**建议（后续版本管理，不属于 M2 当前实现）**

使启动流程失败原子化：优先在持久化 Run 前完成可恢复的快照准备，或在快照失败后将刚创建的 Run 标记为 `failed`、记录可读错误事件并继续调度下一队列项。补充故障注入回归测试。

### P1-2 快照创建与清理存在跨 Run 竞争

**证据（历史实现）**

- 快照生成使用 `runtime/skill-snapshots/.<run-id>.tmp`。
- `prune_run_snapshots()` 删除所有名称不在活跃 Run 集合中的子目录；临时目录必然不匹配真实 Run ID。
- 任一无关 Run 结束时 `_on_execute_done()` 调用清理，因此可以删除另一个 Run 正在写入的临时目录。

**影响（历史实现）**

可触发 P1-1 的快照创建失败，使请求卡在 `queued`。

**位置（历史实现）**

- `backend/app/skills.py`：`snapshot_for_run()`，约 265-297 行；`prune_run_snapshots()`，约 305-325 行。
- `backend/app/service.py`：`_on_execute_done()`，约 530-536 行。

**建议（后续版本管理，不属于 M2 当前实现）**

将创建和清理置于同一个快照根锁内，或将临时目录放到清理根外，并建立仅清理过期临时目录的策略。与 P1-1 一起修复并做并发测试。

### P1-3 项目同名 Skill 的覆盖没有约束资源访问（已按产品策略关闭）

**证据（历史实现）**

- `catalog()` 会把同名的全局 Skill 标为 `shadowed`，有效清单只保留项目版本。
- `snapshot_for_run()` 却复制所有 `ready` 的全局及项目 Skill。
- Runtime 同时挂载 `/skills/global/` 与 `/skills/project/`；Full access Shell 也暴露两者的宿主路径环境变量。

**影响（历史实现）**

模型或 Shell 可显式读取/运行 `/skills/global/<同名名称>/...`，绕开“项目版本覆盖全局版本”的产品约定。

**位置（历史实现）**

- `backend/app/skills.py`：`catalog()`，约 119-137 行；`snapshot_for_run()`，约 271-291 行。
- `backend/app/runtime.py`：快照挂载，约 1420-1433 行；Shell 环境变量，约 803-811 行。

**建议（后续版本管理，不属于 M2 当前实现）**

快照只复制未被覆盖的全局 Skill 与项目 Skill；增加端到端测试，断言被覆盖全局 Skill 的资源在文件工具和 Shell 环境中均不可访问。

### P1-4 Windows junction 可绕过 Skill 目录安全边界

**状态：已修复（2026-08-13）**

**证据**

- `project_root()` 直接使用 `<project>/.hyperagent/skills`。
- `_assert_tree_is_safe()` 仅检查 `Path.is_symlink()`。
- Windows 的 junction/reparse point 不等同于 symlink。实测将项目根下的 Skills 目录建为 junction 后，目录外的 Skill 被发现并复制进 Run 快照。

**影响**

项目级 Skill 可以越出项目根；读取、编辑、删除和快照都可能作用到项目外内容。

**位置**

- `backend/app/skills.py`：`project_root()`，约 116-117 行；`_assert_tree_is_safe()`，约 547-552 行。

**建议**

已拒绝 Skill 根、中间目录和后代中的 symbolic link / Windows reparse point，并校验解析后的根仍位于所属容器内。目录扫描改为不跟随重解析点；不安全作用域不会进入 Runtime 的文件挂载或 Shell 环境变量。Windows junction 回归测试覆盖项目根 junction、单个 Skill junction，以及删除不误触项目外目标。

### P1-5 带凭据的 Git URL 会持久化并暴露

**状态：已修复（2026-08-13）**

**证据**

- `install_git()` 原样保存 `url.strip()` 到安装来源。
- 该 URL 进入 Skill API、Settings 展示以及 Run `capability_snapshot.skills` 审计数据。
- `https://user:token@git.example/repo.git` 会把用户名/token 留在 `.hyperagent-installations.json` 与历史 Run 中。

**影响**

凭据可经本地 UI、API、备份文件和历史数据库记录泄露。

**位置**

- `backend/app/skills.py`：`install_git()`，约 198-249 行；`SkillSnapshot.audit_payload()`，约 82-104 行。
- `frontend/src/SkillSettings.tsx`：Git 来源展示，约 291-295 行。

**建议**

新安装会在执行 `git clone` 前拒绝 HTTP(S) URL userinfo，要求改用 SSH 或 Git Credential Manager。旧 provenance 在读取时自动去除 userinfo 并原子写回；数据库 schema v8 会在启动时清理历史 Run 的当前 capability snapshot 与审计 revision，并重新计算 revision hash。UI 和新 Run 审计只接收已脱敏地址。

### P1-6 按 Run 复制目录不构成严格的版本快照

**状态：已通过移除每 Run 目录复制关闭（2026-08-13）**

**证据**

- `snapshot_for_run()` 对当前 Skill 源目录逐个执行扫描、哈希和复制，但对安装、编辑或外部直接复制进目录没有版本锁或读写协调。
- 因而复制 `SKILL.md`、脚本、模板等多个文件的过程中，源目录可被修改；目标快照可能混合修改前后的文件。`os.replace()` 只能保证完整临时目录对 Run 原子可见，不能保证临时目录内部来自同一源版本。

**影响**

当前设计只能保证“快照完成后 Run 不再读取实时目录”，不能保证“Run 绑定到启动时某一个真实 Skill 版本”。在用户编辑、Git 重新安装或外部工具写入与 Run 启动并发时，审批恢复可能稳定地继续一个从未实际存在过的混合版本。

**位置**

- `backend/app/skills.py`：`snapshot_for_run()`，约 265-297 行；`_copy_skill_tree()`，约 555-558 行。
- `backend/app/service.py`：`_prepare_start()`，约 205-216 行。

**后续版本管理（不属于 M2 当前实现）**

不要继续将每 Run 全量目录复制作为长期基线。将安装/编辑导入为不可变的、内容哈希标识的 Skill 版本；Run 只保存一个很小的版本清单并引用这些版本。外部复制目录在导入时需检测前后指纹一致，变化则重试或拒绝。该结构同时消除重复 I/O，并让“审批恢复使用同一版本”的承诺成立。

### P2-1 空 Skill Run 缺少约定的审计字段

**状态：已于 2026-08-13 解决**

**证据**

- 历史实现以空快照目录代表“无 Skill”。
- 当前 Run 在创建前写入 `skill_sources.v1` 审计载荷，包含空 `skills` 数组与 `catalog_hash`，不再创建空目录快照。

**影响**

审计无法区分“本 Run 确认没有 Skill”与“早期版本或未完整写入的记录”。

**位置**

- `backend/app/service.py`：约 212-216 行。
- `docs/HyperAgent-能力扩展研发指南.md`：约 180 行。

**当前处理**

始终写入 `skills` 审计载荷，包括空数组和 `catalog_hash`；该项已随实时目录加载改造完成。

### P2-2 Full access Shell 无法物理保证 Skill 目录不可变

**证据**

- Deep Agents 文件工具对 `/skills/**` 有显式只读规则，且挂载后端拒绝 write/edit。
- Full access Shell 使用宿主机 `subprocess.run(..., shell=True)`，并获得已安装 Skill 目录的环境变量；Shell 可删除或覆盖这些文件。

**影响**

这是 Full access 的已接受边界：文件工具对 Skill 路由只读，但宿主 Shell 没有物理隔离，允许 Skill 自身修正或污染安装目录。

**位置**

- `backend/app/runtime.py`：权限规则约 510-543 行，Shell 执行约 741-811 行，提示词约 500-506 行。
- `docs/HyperAgent-能力扩展研发指南.md`：约 173-176 行。

**当前处理/边界**

已在能力扩展指南中记录该边界；若未来需要强隔离，应引入沙箱/容器执行后端，不把权限与 Skill 绑定。

### P2-3 Git 根目录 Skill 会包含 `.git` 元数据

**状态：已于 2026-08-13 解决**

**证据**

- 未提供 `subdirectory` 时，安装源就是 clone 的仓库根。
- `_copy_skill_tree()` 完整 `copytree()`，没有排除 `.git`。

**影响**

Git 历史、对象和钩子可能被计入资源数量、哈希和 Run 快照，造成无意义膨胀并可能触发 20 MiB / 1000 文件限制。

**位置**

- `backend/app/skills.py`：`_safe_subdirectory()`，约 561-574 行；`_copy_skill_tree()`，约 555-558 行。

**建议**

安装阶段忽略 VCS 元数据（至少 `.git`），并为“仓库根即 Skill”补充测试；该项已完成。

**处理结果**

- Skill 内容扫描、资源计数、内容哈希与复制统一忽略名称恰为 `.git` 的文件或目录。
- Git 仓库根目录安装可根据 `SKILL.md` 的名称落入正式 Skill 目录；回归测试确认普通资源保留，安装结果不包含 `.git` 元数据。

### P2-4 Settings 快速切换项目时目录请求可能回写旧状态

**状态：已于 2026-08-13 解决**

**证据**

- `SkillSettings.loadCatalog()` 没有 AbortController 或请求版本校验。
- 请求 A 在切换到项目 B 后才完成时，仍会调用 `setCatalog()` 与 `setError()`。
- `Composer` 的 Skill 目录请求已通过版本号避免这个问题。

**影响**

设置页可能短暂或持续显示上一个项目的 Skills、错误状态或选择项。

**处理结果**

- `SkillSettings` 使用与 Composer 一致的请求版本号：只有最新目录请求可以写入目录、错误与 loading 状态。
- 项目切换会先清空旧目录、选择项与编辑内容；回归测试覆盖“项目 A 的响应晚于项目 B”。

**位置**

- `frontend/src/SkillSettings.tsx`：约 89-102 行。
- `frontend/src/Composer.tsx`：约 65-88 行（可复用模式）。

**建议**

已加入请求版本保护，并增加延迟响应的切换项目测试；无需额外引入 AbortController。

### P2-5 并发安装、重新安装、删除可能丢失 provenance

**状态：已于 2026-08-13 解决**

**证据**

- 安装来源是读完整 JSON、修改内存字典、整体写回的无锁流程。
- 同名覆盖安装使用固定 `.<name>.backup` 路径。

**影响**

两个页面或并发本地 API 调用可覆盖彼此的安装来源，也可能互相干扰目录替换/备份。

**处理结果**

- `SkillManager` 为每个 Scope 根目录维护进程内可重入锁；本地/Git 安装、重新安装、保存和删除均在该锁内完成。
- 不同 Scope 根目录仍可并行；同一个全局或项目 Scope 的写操作按顺序完成。
- 回归测试覆盖同名本地 Skill 的并发替换，确认第二个写操作不会进入首个操作的临界区，且最终目录无遗留备份。

**位置**

- `backend/app/skills.py`：`_install_directory()`，约 337-374 行；`_load_provenance()` / `_write_provenance()`，约 462-486 行。

**建议**

已在每个 global/project Skill 根按根目录加可重入互斥锁，将目录替换与 provenance 更新放进同一临界区，并补充并发替换测试。

### P2-6 初步方案文档仍称 Skill Registry 待实施

**状态：已于 2026-08-13 解决**

**证据**

- 当前 M2 指南已经记录实际实现和验收边界。
- 初步方案仍写“Skill Registry、MCP Gateway、能力按需加载待实施”。

**影响**

后续开发者以旧文档启动工作时会误判完成度。

**位置**

- `docs/个人版Agent-初步目标与方案.md`：第 3 行。

**建议**

更新为“Skill M2 已实现”，并保留 Capability Registry、MCP Gateway 与版本化 Skill 运行时的未完成边界。

**处理结果**

- 初步方案的状态、阶段 1/2 和路线注释已同步：Skill M2 基础体系已经落地，后续阶段才是更广义的 Capability Registry、MCP Gateway 与版本化运行时。
- Settings 文案和 `SkillManager` 模块说明改为“目录按需加载 + Run 记录启动时清单和内容哈希”，不再宣称每 Run 复制不可变目录快照。

## 十轮覆盖汇总

| 轮次 | 维度 | 结论 |
|---|---|---|
| 1 | 核心正确性与生命周期 | P1-6 已通过取消每 Run 目录复制关闭；历史快照创建/清理导致的 P1-1、P1-2 随之不再适用，后续版本管理将在独立生命周期设计中处理。 |
| 2 | 安全、权限与信任边界 | P1-3、P1-4、P1-5 已修复；Full access 的已接受边界为 P2-2。 |
| 3 | 架构边界与代码物理质量 | SkillManager 负责目录发现、安装来源和运行时挂载；版本化 Skill 生命周期明确留待后续。 |
| 4 | API、领域模型与数据契约 | `skill_sources.v1` 为有 Skill/无 Skill 均提供稳定审计语义。 |
| 5 | 并发、可靠性与资源生命周期 | P2-5 已修复；P1-1、P1-2 随移除每 Run 目录复制不再适用。 |
| 6 | 性能与容量 | P2-3 已修复：Git 根目录安装忽略 `.git`。 |
| 7 | 测试、可观测性与质量门禁 | Skill 核心路径、Windows junction、Git 根目录、并发替换和前端 stale response 均有回归覆盖。 |
| 8 | 文档与实现对齐 | P2-2 为已接受边界；P2-6 已修复。 |
| 9 | 前端与桌面体验质量 | P2-4 已修复；Skill loaded Run 事件已正确进入时间线。 |
| 10 | 新基准、兼容策略与清理收尾 | P2-3、P2-4、P2-5、P2-6 已处理；版本化 Skill 运行时仍留待后续，不引入未发布版本兼容层。 |

## 已确认的正向结论

- 目录发现、外部复制发现、本地/Git 安装、编辑、删除、Git 重新安装和来源链接形成了基本闭环。
- Deep Agents 原生 `SkillsMiddleware` 被用于渐进式发现与 `SKILL.md` 加载，没有在 HyperAgent 重造解析器。
- 全局与项目 Skill 在运行时同时挂载并保留作用域标记；兼容 `/skill <name>` 输入时由项目作用域优先解析。
- 文件工具权限顺序正确：`/skills/**` 规则在通用路径规则前；Chat only 可读 Skill、不可读写项目文件，也不可执行。
- Run 启动时记录当前 Skill 清单、作用域和内容哈希；运行时直接访问安装目录，不再创建每 Run Skill 目录快照。
- Skill mutation API 仍受既有 loopback/write-token 保护。
- `skill.loaded` 被持久化，前端 RunTimeline 会显示实际加载的 Skill。

## 风险分流建议

### 进入 M3 前必须修复


### 可与 M3 并行或在 M3 前后处理

- （P2-1、P2-3 至 P2-6 已在本轮审查中处理。）

### 已接受的 M2 取舍，需继续记录

- Git 安装使用 `git clone --depth 1`，仍会先获取整个仓库，再在本地校验子目录；此前已明确暂不实现子目录远程浏览/部分拉取优化。
- Full access Shell 使用宿主环境以支持用户已安装 CLI；因此不能作为隔离执行环境，见 P2-2。
