# HydroAgent Web 服务与统一访问 Key 总体设计

> 创建及修订日期：2026-10-26。状态：设计基线与当前实现对照文档（P6 已完成）。
>
> 本文是本轮多用户设计的统一评审版本，取代《HydroAgent-Web多用户总体设计-2026-10-25》的迭代草案。早期 Web 模式设计仍作为已有部署背景参考；涉及账号、Key、权限和交付顺序，以本文和[统一访问 Key 使用与客户端接入指南](HyperAgent-Web统一访问Key使用与客户端接入指南.md)为准。
>
> 源码核对基准：当前 `master`，Foundation SQLite schema 29。设计目标与已实现合同存在差异时，以源码、测试和接入指南中的当前合同为准。

### 实现对齐说明

当前 Web 服务已经提供账号、项目/会话归属、服务授权、统一访问 Key、Key scope/项目与 Agent 限制、撤销/过期校验、Agent Service 集成同步和账号级额度控制。统一访问 Key 的实际格式是 `ha.<key-id>.<random-secret>`；历史 `ha2` 值只作为兼容输入继续验证，新 Key 不再签发 `ha2`。客户端接入路径、请求体和可用 scope 以[统一访问 Key 使用与客户端接入指南](HyperAgent-Web统一访问Key使用与客户端接入指南.md)为准。

## 1. 产品定位与设计结论

HydroAgent Web 是由管理员配置、发布和运营的 Agent 服务。普通用户通过网页或程序使用获准能力，管理自己的业务数据；管理员管理模型、MCP、Agent、Skill、用户与平台策略。

一个用户有一个账号。网页使用账号密码登录，脚本、CLI、客户端和用户自己开发的应用使用该账号下的**服务访问 Key**调用同一个 Agent Service。系统不按“个人使用”和“应用使用”划分两种新 Key 产品，也不要求用户每开发一个客户端就注册应用。

统一的关系是：

```text
平台管理员
  └─ 授权账号：可用 Agent、API 使用资格、额度、执行上限
       ├─ 网页登录会话：交互式使用与个人设置
       ├─ 访问 Key A：例如“本机脚本”
       └─ 访问 Key B：例如“我的业务系统”
            └─ 同一个 Agent Service → 同一套业务/执行内核

项目、会话、Run、文件、任务和总额度归账号；Key 是调用凭据。
```

首期采用单服务实例、多账号、私有资源和开放自助注册。用户完成邮箱验证后可创建普通账号；注册不自动授予 API 使用资格、访问 Key、付费额度或未公开 Agent。管理员可调整账号授权、停用账号或删除账号。模型调用费用由平台提供并设账号额度。账号可从网页和 API 使用同一批已授权 Agent；模型能否选择由管理员决定，部分 Agent 可以固定模型。

首期不交付组织租户、共享项目、支付结算、用户自装能力、用户自带模型凭据、宿主 Shell 或多实例执行。统一访问 Key 属于首期设计，不再被另列为未来的“个人 Key 系统”。

## 2. 已确认原则与范围

| 编号 | 决策 | 直接影响 |
|---|---|---|
| D01 | 账号是普通用户的资源和总额度主体 | Key、登录会话、客户端名称不各自创建第二套个人空间 |
| D02 | 只有一套新增的服务访问 Key 模型 | 使用场景只是标签；统一创建、验证、限权、撤销和审计 |
| D03 | 管理员授权账号，账号可查看自己的有效权限并在许可内管理自己的 Key | 普通用户创建 Key 不等于授权应用接入或配置平台能力；权限可见不等于可自行提权 |
| D04 | 平台管理权限不放入普通服务 Key | 管理员账号的 Key 也不自动继承管理员控制台权限 |
| D05 | Web session 与访问 Key 是不同认证方式，汇入同一业务授权 | Cookie 用于网页与控制台；Key 用于客户端 API；凭据不互相替代 |
| D06 | 模型、MCP、Agent、Skill 的管理与发布只对管理员开放 | 用户只拿已发布能力的安全视图，项目拥有权不授予配置编辑权 |
| D07 | 普通客户端统一使用账号访问 Key | 客户端允许配合修改；旧 App Key 协议不作为长期兼容产品 |
| D08 | 不因统一 Key 而合并旧应用数据范围 | 保留旧 app_id 命名空间；归属转换必须显式确认，不能自动扩权 |
| D09 | 权限、文件、事件、后台任务与工具执行共同隔离 | 登录页和前端隐藏不足以证明多用户安全 |
| D10 | 单个 Web SQLite 与单个服务执行进程 | 无法通过增加 ASGI workers 直接扩容，容量通过有界调度和实测确定 |
| D11 | 桌面与 Web 使用独立数据根和启动入口 | 复用内核，桌面现有行为/凭据与 API 合同做回归保护 |
| D12 | 桌面端与本机 SWApp 属于本机单用户部署形态 | SWApp 可有独立界面、SolidWorks 插件桥接和工作区策略，但本机 Runtime 不启用 Web 多用户认证 |
| D13 | 服务器 Web 是单独配置和部署的多用户形态 | 复用共同业务/运行时代码，通过 Web profile 启用登录、授权、资源归属隔离，并使用独立数据根和项目根 |
| D14 | 本机 SWApp 只有在连接服务器 Web 时才进入服务器用户授权边界 | 服务器端必须识别具体账号并执行项目/模型/Agent 权限；本机单用户链路不因此改成多用户链路 |
| D15 | 定时任务是普通用户可使用的个人能力，不限管理员 | 用户只管理自己项目中的任务；后台触发必须按任务所属账号重新校验授权、模型范围、额度/并发与项目状态 |

“统一”指服务访问凭据的产品和实现模型统一。Web Cookie、模型 Provider Key、工具 MCP 凭据仍各有用途，不合并成一个万能密钥。

### 本机 SWApp 与服务器 Web 的部署边界

产品形态上，桌面端、本机 SWApp 和服务器 Web 面向不同运行场景；代码上不维护三份独立后端。桌面端与本机 SWApp 使用本机单用户运行模式，共用通用 Runtime 和本机 API。SWApp 额外组合 SolidWorks 专用页面、插件原生桥接、本机文档/任务工作区及其权限策略。本机 Runtime 仍按本机 OS 用户和本地数据目录运行，不需要 Web 账号、用户 owner 字段或多用户资源隔离。

服务器 Web 通过独立部署配置启用 Web 多用户模式，使用 Web 登录/客户端认证、账号授权和 owner-scoped 数据访问；服务器数据根、项目根、监听和启动入口与本机模式隔离。两种模式可以复用业务内核，但身份、存储边界、路由允许列表和部署参数不能混用，也不能让桌面或本机 SWApp 默认经过 Web 多用户认证链路。

若后续 SWApp 需要把会话或模型运行交给服务器 Web，本机 Runtime/客户端应作为明确的远程客户端接入服务器 API，由服务器按实际账号授权。该远程接入不改变本机 SW 桥接与文件访问仍在用户电脑运行的事实；也不能用共享服务身份绕过账号隔离。账号 Access Key 是程序调用凭据，不替代普通用户的网页登录；若面向交互式普通用户，应采用与 Web 账号一致的用户认证/授权方式。

这是一项架构与部署决策，不表示上述 SWApp 远程接入已经实现。实现时应分别验证桌面本机回归、本机 SWApp 与 SolidWorks 桥接，以及服务器 Web 的多账号隔离。

## 3. 当前实现及改造依据

| 已确认事实 | 源码/合同 | 需要解决的问题 |
|---|---|---|
| Web profile 可指定独立数据根、项目根与静态目录 | `backend/app/web_mode.py`、`main.py:108` | 补全账号与服务端资源归属，验证与桌面/Publisher 根不重叠 |
| Store、RuntimeService、环境与 IM 注册表为模块级实例 | `main.py:230` 附近 | 每次业务操作有明确账号/兼容范围和调用上下文 |
| 业务库 schema 29 没有 Web 用户所有权 | `store.py:234` 起 | 新增身份/授权关系，原始 Store 查询不能直接成为公开 API |
| 模型 Profile 全局共享，部分设置为 singleton | `store.py` | 平台配置与个人偏好分开，普通用户不可修改全局配置 |
| 当前写令牌是服务实例级，浏览器可获取 | `main.py:984`、`main.py:1615`、`frontend/src/api.ts:987` | Web 使用账号 session/CSRF，不暴露 Runtime request token |
| 旧 App Key 为 `ha1.<app_id>.<secret>`，只存摘要 | `main.py:641–666` | 作为历史凭据停止认证，不可能也不应恢复明文重签 |
| 旧应用有 app_id、状态、manage_integration 和 app 内会话归属 | `agent-service-integration.md`、`store.py` | 按兼容范围保留，不从用户角色自动推导集成权限 |
| `/health` 返回路径、数据库与通道统计 | `main.py:1596` | 公开接口只返回最小健康信息，诊断归管理面 |
| 全局 Run 与 IM 通知向订阅者广播 | `service.py:679`、`main.py:3236/3687` | 服务器按资源范围分发，不能依赖浏览器过滤 |
| Run 事件持久化并支持 sequence 回放 | `service.py:1490`、`main.py:3856` | 复用序号和恢复机制，所有输出增加安全投影和归属校验 |
| Key 加载到进程 os.environ，模型按 env 名读取 | `env_store.py`、`runtime.py:4256` | 平台凭据解析不能通过切换当前用户环境实现 |
| Controlled/Full Access 可映射到宿主 LocalShell | `models.py:55–141` | 新增执行策略，普通 Web/API 用户审批不能取得宿主 Shell |
| Agent 脚本子进程继承服务环境 | `runtime.py:2440` 附近 | 审核执行入口，子进程使用最小环境与资源限制 |
| checkpoint 与 Foundation 位于不同 SQLite | `runtime.py` | 跨库恢复、删除和一致性备份不能依赖单库事务 |
| conversation_history 目前挂载 runtime 级归档根 | `runtime.py:2599` | 将可读范围限制到当前会话，隐藏目录名不等于隔离 |
| MCP 有持久连接和配置缓存 | `runtime.py:3623` 起 | 连接复用键包含资源范围、配置与凭据版本 |
| 定时任务可绕过浏览器直接启动 Run | `main.py`、`schedules.py` | 以持久化委托恢复账号身份和有效资格 |
| Publisher 是另一服务面，有自己的目录/控制 token | `publishing.py`、`publisher_server.py` | 不可把其端口直接对公网转发，主动内容需隔离 |

只读 AST 盘点 `main.py` 得到 170 个显式 HTTP 路由：GET 61、POST 70、PUT 16、PATCH 6、DELETE 17，逐项建议见配套 CSV。静态挂载、Publisher、框架 docs/OpenAPI、HEAD/OPTIONS、重定向与代理改写也属于入口边界，不能因不在此计数中而跳过。

前轮 GitNexus query 因 FTS 扩展缺失退化；context 可读，但索引有 `scope-extraction-unverified`，对关键符号 impact 返回 UNKNOWN/partial。实际开发前须重新核对影响范围，零条已解析调用不能证明低风险。本轮为文档整理，不修改业务符号。

## 4. 总体架构与统一授权

```mermaid
flowchart TB
  W[网页用户] --> WA[Web session 验证]
  ADM[平台管理员] --> AA[管理员 session 与角色校验]
  AA --> MG[平台管理与能力发布]
  C[脚本 / CLI / 自建客户端 / 业务系统] --> KA[统一访问 Key 验证]
  OLD[客户端更新后使用 ha Bearer Key] --> LC[账号授权与 Key scope]
  LC --> KA
  WA --> CT[调用上下文]
  KA --> CT
  BG[定时 / 经验证的 IM] --> GR[限定委托验证]
  GR --> CT
  MG --> CAT[版本化的授权与能力目录]
  CAT --> AU[资源与有效能力授权]
  CT --> AU
  AU --> DB[(账号 / Key / 归属 / 业务 / 审计)]
  AU --> Q[账号公平调度与额度准入]
  Q --> RT[RuntimeService / DeepAgents]
  RT --> TL[受控模型、工具与项目文件]
  RT --> CP[(checkpoint / 当前会话归档)]
  RT --> EV[持久事件与范围定向通知]
  EV --> W
  EV --> C
  DT[桌面入口与独立数据根] --> DR[桌面服务容器]
```

首期允许以上模块部署在同一个 Python 服务中，模块分离不要求微服务。Web app 与桌面 app 由显式运行模式选择，不能根据请求 Host、Origin 或 User-Agent 猜测身份模式。

公共 `InvocationContext` 至少包含：`account_id`（或迁移期的 legacy scope）、`auth_method`、`session_id/key_id/grant_id`、`resource_scope`、`credential_scopes`、`authorization_revision`、`source` 与 `request_id`。actor 和目标资源拥有者分别记录，用户提交的 user_id、owner、role 不成为授权依据。

每次操作依次判断：凭据有效 → 账号/兼容来源有效 → 操作 scope 足够 → 资源属于允许范围 → 能力仍获准 → 额度允许。认证通过只说明请求来自谁，不等于可以任意选择模型、编辑配置或读取资源。

### 4.1 权限的唯一计算方式

```text
有效服务权限 = 平台硬约束
             ∩ 账号的当前授权
             ∩ 当前资源/项目范围
             ∩ 本次凭据的 scope 与资源限制
             ∩ 已发布 Agent 的声明及有效版本
```

Web session 不额外收窄服务 scope 时，代表该用户获准的网页使用范围；访问 Key 可以进一步限制 Agent、项目与操作。网页和 Key 不产生不同的账号身份或不同的默认资源所有权。

迁移期旧 Key 的有效权限由“既有兼容范围及能力授权”参与同一计算器，不能自动替换为某个账号的完整权限。既有允许的内网 MCP 和工具直接执行可以作为显式、受平台审核的兼容授权；它们不来自 Key 名称中是否含“应用”。

平台管理操作通过管理 session + 管理员角色执行，不能把上述服务 scope 加一个通配符就升级为平台管理。未来如需管理自动化 API，应作为独立合同设计，当前访问 Key 不提供此能力。

## 5. 账号、登录与生命周期

### 5.1 账号模型

首期普通账号有不可变 account_id、规范化用户名、经验证的邮箱、显示名、密码摘要、状态、角色、API 使用资格及授权版本。角色只有 user/admin；管理员可以像普通用户一样使用自己的空间，也可以进入独立管理面。用户名和邮箱唯一性按规范化值检查；邮箱变更须验证新地址。

开放自助注册。申请者完成邮箱验证后创建普通账号，不需要管理员逐个审批；账号仅获得平台明确配置的注册默认能力和有界初始额度。默认不启用 API 使用资格，不自动签发访问 Key，不授予管理角色或未公开 Agent。注册与验证接口须有来源及账号维度限速、反自动化措施和泛化响应，避免账号枚举；不得记录验证令牌明文。管理员仍可邀请用户、修改授权、停用或删除账号。首次管理员由本机安装/CLI 初始化，一次性初始化入口在成功后失效，不提供固定默认密码；最后一个有效管理员不可通过普通操作停用/删除。

普通账号是新资源归属主体。首期不要求创建独立服务账号，不为每个客户端建立应用主体。确需无人值守、与个人离职分离的组织身份时，另行引入服务账号并定义归属转交；不能默默把普通管理员的个人账户作为长期系统身份。

### 5.2 密码与 session

- Argon2id 保存密码摘要。建议起点 64 MiB、3 次、并行度 1，部署压测后调整，目标校验约 250–500 ms；校验放入有界工作池。
- 密码建议 12–128 字符，支持密码管理器和粘贴，不 trim 或静默截断。登录按规范化用户名和可信来源 IP 限速，失败提示不暴露账号是否存在。
- 注册邮箱验证、邀请和密码重置使用强随机一次性令牌，仅存摘要，建议 24 小时有效。令牌一次消费使用事务 CAS，不进入查询日志、Referer 或浏览器持久缓存。邮箱未验证前账号不可登录或调用服务；过期未验证的注册记录可定期清理。
- session 使用至少 256 bit 随机 token，仅存摘要。生产 Cookie 为 `__Host-hydroagent_session; Secure; HttpOnly; SameSite=Lax; Path=/`，不设置 Domain。
- 初始无活动 30 分钟、绝对 8 小时过期；SSE 心跳不续期。登录、改密和权限提升后轮换 session，防止固定会话。
- 同源部署；Cookie 修改操作验证绑定 session 的 CSRF token 和精确 Origin。登录同样校验来源和提交类型；CORS 不向任意站点开放凭据。
- 公网管理员使用 MFA，采用经验证的 TOTP 或 OIDC；恢复码只存摘要且一次使用。改密、Key 签发/提权、MFA 重置等要求近期重新认证，建议窗口 5 分钟。
- 开放注册须启用邮箱验证、注册/登录/邮件发送限速和滥用监控；可按风险启用 CAPTCHA 或邀请码，不把 CAPTCHA 当作唯一防护。新账号初始额度与并发应有明确、较低且可配置的服务默认值。

OIDC 可后续加入，按 issuer + subject 绑定账户，不按相同 email 自动合并。生产不安全配置应启动失败；本地开发的非 Secure Cookie 使用独立名称与显式配置，不能由请求参数切换。

### 5.3 生命周期合同

| 操作 | session | 访问 Key | 任务与资源 |
|---|---|---|---|
| 普通登出 | 撤销当前 session 并关闭其流 | 保持有效 | 已接受任务继续，可后续登录查看 |
| 正常改密 | 撤销旧 session，重新认证/签发当前 session | 默认保持，界面提供同时撤销选项 | 不自动重复/取消任务 |
| 安全重置/疑似泄露处置 | 撤销全部 session | 默认一并撤销全部 Key，并撤销可继续执行的委托 | 按明确安全流程处理活动任务 |
| 撤销一把 Key | 不影响网页登录 | 仅该 Key 后续调用/订阅失败 | 不自动撤销已提交的外部副作用；可另行取消该 Key 发起的活动任务 |
| 关闭 API 使用资格 | 网页可继续使用已授予能力 | 所有 Key 后续 API 调用失败 | 不自动终止既有 Run；可单独执行停止操作，后台任务按其委托策略处理 |
| 管理员停用账号 | 全部失效 | 全部拒绝 | 排队取消、运行请求停止、任务/委托暂停、资源不可访问 |
| 重新启用账号/API 资格 | 需重新登录 | 未过期且未撤销的 Key 可按当前授权恢复；已撤销不复活 | 不自动重跑取消/中断任务，不自动启用暂停的后台委托 |
| 用户自行注销 | 近期重新认证并二次确认；全部 session 撤销 | 全部撤销 | 立即停用并停止新访问/任务；进入可重试的资源清理流程，保留必要无内容审计 |
| 管理员删除账号 | 管理员近期重新认证并确认；全部 session 撤销 | 全部撤销 | 与注销相同的停用和清理流程；管理员不得静默转移用户资源 |

停用/撤销通过内存事件传播，长连接检查兜底目标不超过 15 秒；请求开始及关键副作用前检查有效资格。已发出的模型/外部调用可能完成，不能承诺回滚已发生副作用。

用户注销是不可逆业务请求：必须重新认证并明确确认；确认后立即撤销身份凭据、Key 和委托，取消排队任务并请求停止运行任务，随后异步清理项目、附件、会话、checkpoint 及其他可删除个人数据。跨存储清理需可重试并记录阶段，完成后保留不含正文/秘密的最小审计 tombstone。备份按既定保留周期到期，不承诺从尚未过期的离线备份即时物理抹除；恢复时必须应用注销/删除增量记录，防止账号或 Key 复活。法律或安全保留例外须明确记录范围和期限。用户注销管理员账号时不得移除最后一个有效管理员；须先转交管理职责或由另一管理员处理。

对旧接入，创建/管理凭据的人与最终拥有账号不是同一个概念。在没有显式归属迁移前，某位管理员登出、停用或离职不得自动撤销所有由其创建的旧接入；显式迁入某个资源账号之后，账号停用影响该账号 Key 是应当记录的正常语义。

## 6. 一套服务访问 Key 的完整合同

### 6.1 授权与创建

管理员决定账号是否允许 API 使用、可调用 Agent、服务预算、并发和能力上限。用户可在个人空间查看当前账号授权及其来源、申请增加权限或额度；申请需经管理员批准后才生效。允许 API 后，账号可在“账户安全 → 访问 Key”创建多把 Key，填写名称/用途、有效期，并选择账号已获准范围的子集。用户可随时撤销自己的 Key；若要停用账号级 API 资格或移除管理员授予的账号权限，可提交变更申请，不能借撤销 Key 代替账号授权变更。

“本机脚本”“客户端”“业务系统”均是名称与备注，不能触发不同的身份、数据权限或审批模式。普通用户没有新应用注册流程，也不因创建 Key 获得安装 MCP、修改 Agent 或授权其他账号的能力。

Key 签发/限制放宽需近期 session 重新认证；Key 自身不能创建/轮换其他 Key，不能改变账号授权。管理员可以按平台策略代发、撤销或收紧 Key，但代发 Key 的资源与额度归目标账号，不归操作管理员。

### 6.2 凭据格式、传输与存储

目标统一接口采用 `Authorization: Bearer <access-key>`。Key 格式为 `ha.<key-id>.<random-secret>`；secret 至少 256 bit 随机。key-id 是公开查找标识，仍须通过摘要常量时间校验秘密，不能仅凭前缀或 ID 认证。已签发的 `ha2` Key 在过期或撤销前继续验证，所有新签发值只使用 `ha.`。

数据库只保存秘密的安全摘要、脱敏展示标识和元数据，不保存可读回的明文。创建/轮换仅一次返回原值，响应与界面不缓存、不记日志。响应丢失后无法读回，只能撤销/重新签发。平台应限制每账号有效 Key 数量，建议首轮上限 10，按实际需要调整。

元数据包括 owner_account_id、name、scopes、allowed_agent_ids、可选 project restrictions、not_before/expires_at、revoked_at、created_by、last_used_at、格式版本和可选兼容绑定。last_used_at 合并更新，避免每次调用额外制造热写。

建议新 Key 默认 90 天有效、管理员可设最长值；永久 Key 需平台显式允许。更改有效期或 scope 不改变资源所有权。轮换是“签发新值并明确旧值何时失效”，首期可采用立即切换；将来如需重叠窗口，必须显式配置并可审计。

Key 放在客户端本机安全存储或业务系统服务端，不写入公开前端代码、Git、URL、SSE query 或日志。普通网页主站继续用 session Cookie，不要求人把 Key 粘贴回主站登录。

### 6.3 scope 与资源范围

首期 scope 使用具体允许操作，例如 `catalog:read`、`sessions:read/create/update/delete`、`runs:create/read/cancel`，需要审批或附件时分别授予 `approvals:decide`、`attachments:read/write`。按路由定义所需 scope，不仅根据 GET/POST 猜测权限，不使用可匹配平台管理的通配符。

Key scope 只能收窄账号服务权限；Agent/模型可见集合、项目限制、凭据有效期与实时账号授权都需要求交。账号权限收紧立即作用于旧 Key，不能靠签发时快照永久保留旧权限。普通 Key 不含平台管理、定义发布、凭据读取、Key 自我签发等 scope。

默认 Key 的资源范围为本人账号的服务资源；用户可将某把 Key 限制为特定项目和 Agent。列表、计数、批量、附件引用和事件订阅都遵守同一限制；“同一账号”不意味着一把受限 Key 能读取账号的所有项目。

经 Key 创建的资源 owner 是账号，created_via_key_id 只用于来源审计。删除或轮换 Key 不删除资源，也不导致用户失去从网页或另一把合法 Key 访问自己资源的能力。两个 Key 若都限定到同一项目，允许共享该项目；需要分开数据时限制到不同项目，不靠 Key 名称猜测隔离。

### 6.4 Token 计费、订阅、余额与幂等

网页、全部访问 Key、子 Agent、HydroAgent Agent Service 和账号后台任务都按实际归属账号进入同一套计费账本。供应商 API Key 只用于平台调用模型，不作为计费账户，也不改变 HydroAgent 用户的费用归属。

平台维护统一的输入、输出 Token 单价，按每百万 Token 计价，不按模型分别配置，也不区分缓存 Token 价格。默认输入价为 ¥1、输出价为 ¥2；管理员可在独立的后台计费页面调整。每次用量分别记录输入 Token、输出 Token、对应单价和费用；内部用整数精度计算。普通用户在个人用量页面查看本人价格、Token 用量、费用、订阅余量、余额、欠费和历史账单。

月度订阅是每个自然月可用的费用额度，未用完的部分在月份切换后失效；它不是 Token 数上限。一次模型费用先使用当月订阅额度，超过部分再从长期余额扣除。余额不会按月清零。订阅额度为 0 表示当前没有月度订阅额度，不代表无限额度。若结算费用超出订阅和可用余额，差额记录为欠费；存在欠费时，后续 Run 不予准入，需先补足欠费或由管理员处理。不得以负余额隐藏欠费。

Run 启动前会按上下文与输出预估原子预留订阅额度、余额和并发槽；启动失败会释放预留，Run 结束后按实际输入/输出用量幂等结算。实际费用可能高于预估，超出可用资金的部分记入欠费。该预留用于防止并发请求同时花费同一笔余额，不能保证供应商侧的费用绝不超过预估。旧月 Token 限额不再参与准入；schema v18 升级会将其存量值清零。

账号级并发、费用和存储限制由所有调用入口共享。Key 可设更小的速率限制，但多 Key 不能绕过账号全局并发、费用或存储限制。限制某个来源后不要把其 usage 当成零或改记到管理员。

同一账号/操作/资源范围内的 Idempotency-Key 应支持跨 Key 轮换重试：先验证当前凭据有权读取结果，再返回已有资源；Key ID 不进入业务去重主键，不以扩大资源权限换取重试成功。不同请求体同键返回 409。不同历史兼容范围必须隔离同名幂等键。

### 6.5 认证与角色不能混用

管理面只接受管理员 session + 角色 + CSRF；Web 使用面接受用户 session；Agent Service 接受访问 Key。即使 Key 归管理员账号，也只能执行获准的服务操作，不能调用用户管理或模型/MCP/Agent/Skill 配置 API。

同一请求携带两个独立的 API Key 载体时明确拒绝，避免头部优先级导致身份混淆。无效 Key 不回退 Cookie 或匿名模式。使用长连接、Range、HEAD 和错误恢复时同样核验凭据和范围。

## 7. 普通用户、管理员与能力发布

| 功能 | 普通用户 | 平台管理员 |
|---|---|---|
| 项目、对话、文件与附件 | 在服务允许范围管理自己的内容 | 管理平台规则；管理员角色不自动赋予他人内容读取权 |
| Run、取消与审批 | 操作自己的任务，审批限于平台允许能力 | 管理执行策略、容量与预算；不能用普通审批替代平台授权 |
| 个人偏好与账户安全 | 密码、session、主题、语言、布局；查看本人有效权限/额度及来源；API 获准后管理本人 Key；申请授权变更 | 管理账号创建/停用/删除、角色和全局默认项；审批授权申请 |
| 模型 | 使用指定模型；平台允许时从发布集合选择 | 配置 Provider、模型、Key、代理、探测、能力和发布 |
| Agent | 使用已发布且被授权的 Agent | 管理提示词、定义、版本、依赖、发布与授权 |
| Skill | 随 Agent 使用；可显示业务用途 | 安装、审核、编辑、版本化和关联 Agent |
| MCP | 使用 Agent 提供的业务工具 | 管理连接、URL、认证、可用工具、健康及出口授权 |
| 定时任务 | 创建、查看、编辑、启停、手动运行和删除自己的任务，受账号授权/配额约束 | 管理平台调度服务状态；不因管理员角色自动获得读取普通用户任务内容的权限 |
| 接入与访问 Key | 无需注册客户端；查看本人 API 资格与 Key 权限范围；在获准范围管理 Key，并可申请 API/范围/额度调整 | 控制 API 资格、账号能力、额度、Key 策略及兼容接入 |
| 特殊集成配置同步 | 默认无权限 | 可显式授予指定接入范围的额外能力；不能由用户自行申请为已授权 |

普通用户应能在个人空间查看本人可访问的资源清单，以及项目、对话、文件、任务等资源的归属和状态；列表、计数、搜索、分页和详情均严格限定到本人权限范围，不泄露其他账号对象是否存在。权限页应展示账号级有效 Agent/模型使用资格、API 开关、费用订阅额度、余额与并发限制及授权来源，并分别说明账号授权和 Key scope 的限制；Token 用量与费用在独立的个人用量页面查看。用户可看到每把 Key 的脱敏标识、状态、scope、Agent 与项目限制、到期时间。UI 展示不构成额外授权，服务端仍须对每次请求重新校验。

普通用户界面不展示桌面式模型、MCP、Agent、Skill 管理页。只读目录也不能返回原始 AGENT.md、Skill 脚本/指令、MCP 配置/拓扑、env 名或秘密。用户可见已发布能力的名称、用途、输入要求、可用状态与业务说明；只呈现对该账号有效的权限，不暴露平台内部策略细节或他人信息。

项目的所有权不授予该项目中可执行能力配置的管理权。用户上传 AGENT.md、Skill 或 MCP JSON 只是普通文件，不能触发安装、自动发现并加载为可信配置。后端每条配置路由校验管理员权限，不能只隐藏按钮。

平台能力采用草稿→验证→发布 revision。普通账号只使用获准的已发布版本；新 Run 冻结版本和非秘密配置，运行中的合法快照不因管理员编辑草稿而改变。紧急撤销能力/凭据是另一明确操作，旧快照不能绕过撤销。

## 8. 资源归属与数据模型

### 8.1 账号拥有资源，Key 限制访问

项目是主要业务根。新增账号项目归属关系，Conversation、Message、Run、Approval、Event、附件和 Schedule 沿已有外键继承归属，避免在每张子表重复 user_id 后漂移。

目标使用 `web_project_owners(project_id, owner_account_id)` 与现有业务表位于同一个 Web SQLite，便于 JOIN 和短事务。数据库中未映射项目对普通 Web 用户不可见；不能把 NULL 解释为全局共享。桌面独立数据根不创建虚构 Web 账号。

Scope 是资源边界，不是另一种 Key。新资源通常为账号空间中的项目；迁移期旧接入保留 legacy namespace，通过兼容映射核验，普通用户所有权表缺失不应使原合法 App Key 突然失效，也不应让普通用户看见旧应用内容。

```mermaid
erDiagram
  ACCOUNTS ||--o{ AUTH_SESSIONS : logs_in
  ACCOUNTS ||--o{ SERVICE_ACCESS_KEYS : owns
  ACCOUNTS ||--o{ WEB_PROJECT_OWNERS : owns
  PROJECTS ||--o| WEB_PROJECT_OWNERS : assigned
  PROJECTS ||--o{ CONVERSATIONS : contains
  CONVERSATIONS ||--o{ RUNS : executes
  RUNS ||--o{ EVENTS : emits
  RUNS ||--o{ APPROVALS : requires
  SERVICE_ACCESS_KEYS ||--o{ KEY_RESOURCE_GRANTS : restricted_to
```

### 8.2 建议的逻辑表

| 表/关系 | 关键字段/约束 | 责任 |
|---|---|---|
| `web_accounts` | id、login_key UNIQUE、display_name、password_hash、status、role、api_enabled、authz_revision | 账号身份与服务授权资格 |
| `auth_sessions` | id、account_id、token_hash UNIQUE、expires_at、revoked_at、last_interaction_at | 浏览器会话，支持按账号撤销 |
| `account_action_tokens` | token_hash、account_id、purpose、expires_at、consumed_at | 邀请、密码重置一次消费 |
| `service_access_keys` | id、owner_account_id、secret_hash、name、scopes、expires_at、revoked_at、format_version、created_by | 唯一访问 Key 模型；每把 Key 必须归属一个账号，不存放旧 App 凭据 |
| `key_resource_grants` | key_id、resource_scope/project_id、allowed_agents、限额 | Key 对账号权限的进一步收窄，缺省策略明确 |
| `account_service_grants` | account_id、agent/model 集合、策略 revision、额度 | 管理员授予的可用服务集合 |
| `web_project_owners` | project_id PK FK、owner_account_id NOT NULL、created_at | 新 Web 账号项目归属，索引支持账号列表 |
| `user_preferences` | account_id PK、version、preferences_json | 只存允许的个人项，不能放角色或策略上限 |
| `service_sessions` | session_id、resource_scope、namespace、external_key、conversation_id、project_id、agent_revision | 通用服务会话；UNIQUE(resource_scope, namespace, external_key) |
| `legacy_access_bindings` | legacy_app_id UNIQUE、key_id、resource_scope、integration_grant_ref、binding_state | 旧合同与统一验证的映射，保留旧归属和已有权限 |
| `run_execution_contexts` | run_id PK、account/scope、source、session/key/grant 引用、策略/model revision | 执行身份与来源审计，不存明文凭据 |
| `execution_grants` | owner account/scope、source_kind/id、actions、expires_at、revoked_at | 定时/IM 的限定委托 |
| `request_idempotency` | owner/scope、operation、key_digest、request_hash、result_ref、expires_at | 跨重试去重与结果可恢复 |
| `run_dispatch`、`quota_reservations` | run_id、owner/scope、state、amount、attempt | 持久调度与可恢复的额度预占 |
| `audit_events`、`cleanup_jobs` | actor、owner/scope、target、result、phase/status | 审计与跨存储清理 |

这些是逻辑边界，不是直接可执行的 migration。首期表实现可以更紧凑，但不能省略授权和一致性约束。访问凭据只建立一张新增主表，不新建 personal_api_keys/app_api_keys 两套验证源。

安全 schema 采用单独的 `web_schema_migrations` 版本与校验和，不复用 Foundation 的 PRAGMA user_version。Web 启动持有实例锁后先执行业务迁移，再执行安全增量迁移；桌面不运行 Web 身份迁移。

Principal 如果在内部使用，只是账号或明确 legacy scope 的引用类型，不建立第二张与账号/旧应用同时决定启停的状态权威。恢复、撤销缓存和审计依据真实记录，不能依赖镜像状态猜测资格。

## 9. API 合同与作用域仓储

### 9.1 三个入口，一套业务授权

| 入口 | 认证 | 允许行为 |
|---|---|---|
| `/api/web/v1/*` | 用户 session，修改操作 CSRF | 已授权服务使用、本人业务数据、偏好与本人 Key 管理 |
| `/api/admin/v1/*` | 管理员 session + 角色 + CSRF | 用户/额度/能力配置、发布、兼容接入与凭据治理 |
| `/agent/v1/*` | 统一访问 Key，兼容旧载体 | 按 scope 调用 Agent、管理获准会话/Run，特殊集成需额外 grant |

新 Web 路由采用显式 allow-list，不将 main.py 全部桌面路由导入后再靠 middleware 猜测。旧桌面路径在 Web app 不注册为绕过别名。docs/OpenAPI 生产默认关闭或受管理权限保护；SPA fallback 不吞掉未知 API 路径。

新账号 Key 管理建议为 `/api/web/v1/me/access-keys` 的列表/创建/撤销；只返回本人脱敏元数据，创建时一次性返回明文。管理员的账号 API 授权与 Key 操作在管理路径中单独审计。

Agent Service 的会话/消息/Run 通用路由支持统一 Key 上下文。新增目录/身份、Run SSE/取消/审批等缺失能力须明确 DTO、scope 与契约测试；不能因为当前 Web 端点已存在就隐式向 Key 放开全部桌面 API。

### 9.2 资源查找与错误语义

使用 `AuthorizationService`、`ScopedRepository` 与 `ProjectFilesystem`。router 不直接取得可无范围读取所有资源的 Store；Service 接受已授权资源引用和执行上下文，副作用前重新验证关键约束。

- 详情、列表、搜索、计数、分页、排序和自动补全在查询层先限定 owner/scope/Key restrictions，再聚合或分页。
- run/approval/attachment 归属沿数据库外键查回项目，客户端提交 project_id 只能用于一致性验证，不能替代反查。
- 批量集合先完整授权、同事务提交；混入无权对象整体失败，不部分写入后泄露内容。
- Schedule 的 project/conversation、附件/消息、模型目录引用需要父子一致性检查，数据库外键不足的关系在事务中验证。
- 无效凭据 401；有效身份但 scope/管理权限不足 403；不可见资源统一 404。错误不含其他用户信息、磁盘路径或原始栈。
- ContextVar 可传追踪信息，不能作为唯一授权来源，缺少上下文绝不回退本机管理员。

### 9.3 输出安全

普通 DTO 不返回 canonical_path、api_key_env、Key 长度、代理认证、内部 Provider/MCP 拓扑。原始 model_dump 不能自动成为 Web/Key API 合同，逐字段允许列表公开。

Approval 的 raw interrupt 留在服务器用于 resume，对外只给类型化安全摘要；Artifact locator 转成已授权对象引用。新 API 的事件与 JSON 回放采用同一安全投影。旧客户端响应形状通过兼容适配维持，实际敏感字段不得因“兼容”继续绕过授权；如必须破坏响应，需单独合同变更，不暗中切换。

个人偏好有字段允许列表、大小上限和 version 校验；不能在 preferences JSON 中夹带 role、Key scopes、执行策略或平台配置。

### 9.4 会话 namespace 与网页可见性

新账号的服务会话属于其本人项目，网页可在该项目看到对应对话；API session_id 是同一 Conversation 的服务别名，不另复制一套聊天数据。Key 创建或撤销不会决定资源归属。

namespace 为服务端认可的非认证隔离维度；新账号默认 `default`，必要时可显式分区。external_key 在 `(owner/scope, namespace)` 内唯一，**不按 key_id 唯一**，以便轮换 Key 后恢复同一会话。不同 Key 若范围重叠，可以访问同一已授权会话；需要互不访问时限制项目。namespace/前缀不是权限，列表与详情仍按资源范围判断。

旧接入继续按 `(legacy_app_id, external_key)` 去重，通过兼容绑定映射到独立 namespace。不能把几个旧应用映射到同一账号后按 external_key 合并会话，也不能因为 owner 相同使原旧 Key 访问其他应用或账号的全部会话。

## 10. 旧 App Key 退场

### 10.1 普通客户端迁移到账号 Key

普通客户端通过账号页创建访问 Key，以 `Authorization: Bearer` 调用 `/api/web/v1/*`。不再创建独立 App 身份，也不再接受 `X-HydroAgent-App-Key` 或 `ha1.<app_id>.<secret>`。

Web profile 对 `/agent/v1/*` 与 `/admin/agent-service-apps/*` 返回 404。客户端改用账号 Key 的 Web API；Key 只代表所属账号，并受账号授权、scope、项目/Agent 范围和账号额度约束。Key 名称仅是用途备注，不创建额外身份或数据空间。

旧 App Key 和 app 记录保留在 Runtime 数据库中供历史数据处置，不再签发或认证；旧会话与项目不会自动并入某个用户账号。如需保留历史内容，必须显式确认归属并迁入账号资源目录。

曾签发的 `ha2` 账号 Key 属于同一账号 Key 模型的旧字符串格式，在到期或撤销前继续有效；不可恢复的明文不做格式重写，用户可新建 `ha.` Key 后撤销旧值。

### 10.2 历史资源归属

旧 App 项目、会话和配置不根据创建管理员自动归给其个人账号，也不为每个旧接入创建用户账号。历史内容在明确归属前继续隔离，普通账号不能看到。

管理员可经显式映射把旧 scope 托管到指定资源账号，并保留该 Key 的原项目/namespace 限制与额度分组。映射不等于向该 Key 开放账号全部数据，也不默认把原应用内容展示给托管人的个人网页；内容访问授权需要另行确认。若无法确定合适长期拥有者，可保持兼容绑定，直到服务账号/归属转交方案完成。

映射前先核对停用、配额、已有任务和内容可见性变化。映射后账号停用按已确认规则影响该 scope；映射前仅管理人的停用不改变旧接入。旧应用状态、Key 轮换、主体停服与取消已接受 Run 是不同操作，不能用一个复合布尔值代替。

### 10.3 Agent 与 MCP 配置边界

`/agent/v1/integration` 和 `manage_integration` 属于旧应用接入合同，Web profile 下线。客户端使用账号 Key 只能调用账号获准的项目、已发布 Agent 与模型；模型、MCP、Agent、Skill 的配置继续由管理员设置页维护，不从 Key scope 推导配置管理权。

## 11. 执行、凭据与网络边界

### 11.1 同一执行策略，不从入口推导特权

定义公共 `ServiceExecutionPolicy`：工具允许集合、项目可读写根、网络目的地、模型集合、并行/时限/资源上限与 revision。网页和 Key 使用账号相同的服务授权；Key 额外收窄，特殊集成 grant 明确限定资源和能力。

不要将 DENY 策略直接传给当前桌面 normalize_permission_policy 后认为仍然 DENY，现有归一化可能回到 Controlled/LocalShell。Web/服务策略需在工具实际执行处强制约束，工具隐藏、模型声明和用户审批都不是唯一安全边界。

主 Agent、专家/通用子 Agent、MCP、内置脚本、附件提取、手动压缩与摘要模型共同受上限。用户或客户端批准一次操作不能扩大能力集合，API 也不能以“没有浏览器审批”默认为全权自动执行。

### 11.2 执行等级

| 等级 | 能力 | 必须具备的边界 |
|---|---|---|
| E1 首期受限服务 | 模型、受控 Web/API、项目限定文件工具、经验证的附件处理 | 禁止用户 Shell/脚本/自装 stdio MCP；路径/网络检查、低权限处理与资源限额 |
| E2 后续代码能力 | Shell、用户脚本、可扩展 MCP/复杂自动化 | 独立沙箱与进程/挂载/网络/资源隔离，临时最小凭据、完整回收 |

cwd、virtual_mode 和用户审批不能替代操作系统沙箱。E2 的 Linux 执行环境须非 root、无 Docker socket/host PID/network、只挂载当前项目、无数据库和父级项目根、只读系统，限制 CPU/内存/PID/磁盘/时限，并验证 capabilities/seccomp 等策略。高对抗级别可另评估 microVM；Windows 开发环境不得自动退回宿主 Shell 作为兼容方案。

### 11.3 凭据与缓存

访问 Key 是客户端调用 HydroAgent 的入站凭据。模型 Provider Key、MCP bearer 是 HydroAgent 调用后端的出站凭据，仍由管理员或获授权集成维护；入站 Key 从不作为模型 Key/MCP bearer 转发。

引入 CredentialResolver，按可信 ExecutionContext、用途和 credential_ref 解析本次调用凭据。首期可读现有平台环境/受保护 LocalEnvStore；禁止根据当前账号改写整个 os.environ。子进程包括内置脚本/媒体工具使用环境变量允许列表，不继承全部平台 Key。

未来用户自带 Provider Key 如另行交付，使用按账号加密存储、成熟 AEAD 与独立密钥管理；这是出站凭据扩展，不属于本轮访问 Key 的统一。失效时不能悄悄回退到平台付费凭据。

有状态模型/MCP 会话、工具发现、附件提取缓存包含资源 scope、project/thread、配置 revision 与出站凭据版本；不能只按 MCP server_id 或模型名跨账号复用。网页和多个 Key 在授权重叠时可复用账号范围的安全缓存，但受限 Key 读取缓存结果前仍须授权。Key/能力/连接撤销要清理相应入口缓存与连接。

checkpoint thread ID 由服务器生成并绑定 Conversation。`conversation_history` 虚拟目录仍限定当前 scope + thread 的 checkpoint 归档集合，不用于遍历其他会话。人工交互 Run 另有 `list_conversations` 与 `read_conversation` 两个只读内置工具，按来源项目和会话 ID 读取 Foundation 中已完成的用户/助手消息，不读取其他会话的 checkpoint。Web 读取范围在账号拥有的项目内再与服务访问 Key 的项目范围相交，并在每次工具调用时重新验证。Key 发起的 Run 使用账号、Key 和授权项目范围隔离的 checkpoint；历史工具不会扩大当前 Run 的文件、工具或 checkpoint 权限。删除、备份、压缩与导出仍需覆盖归档和 checkpoint。

### 11.4 网络出口

公开网页工具验证 DNS、实际连接 IP 和每次重定向，拒绝私网、loopback、link-local、metadata 等地址，限制协议、超时与响应体。Provider/受信任 MCP 使用管理员批准的精确域名/端口/地址范围；经集成 grant 批准的内网目标按其范围执行。

禁止用全局 allow_private_network 放开全部工具，也不能在重定向后把 Authorization 发到未批准目标。沙箱默认禁止任意出口，经受控网关调用。URL 变更、DNS 变化、代理和配置发现都不能绕过目的地策略。

## 12. 文件、附件、预览与发布

Web 项目只能由服务器创建在受控项目根，客户端提交名称/逻辑路径，不能提交任意主机路径。目标目录建议 `WEB_PROJECT_ROOT/<account-id>/<project-id>`；兼容旧目录可暂保留经核验的原路径，不能为了统一命名强行移动所有数据。

状态、数据库、凭据、staging、blobs、checkpoint、私有预览和备份放在独立受保护根，不能被主站 StaticFiles 挂载。Web、桌面、Publisher、备份与项目根做最终解析路径重叠检查，覆盖 symlink/junction。

ProjectFilesystem 统一用于树、搜索、读写、快照、下载、打包、附件与工具。拒绝绝对/UNC/设备路径、驱动器、..、NUL、编码绕过、Windows ADS、symlink/reparse point；操作时复查，Linux 采用 dirfd/openat/no-follow 等缩小 TOCTOU，Windows 做等价句柄验证。递归删除不跟随链接。

平台 .env/配置与状态不进入项目根，敏感文件规则不能只作用于目录树。任意文本中的秘密无法保证全靠模式识别，因此以权限和存放边界为主。

创建/上传采用 staging、配额预占、验证、受控提交与可恢复 cleanup job；DB 与文件系统不原子，孤儿回收只处理服务器持久登记的对象，不能扫描并删除未知路径。附件流式限大小，核对实际类型、允许名单、扫描状态，压缩/媒体处理限制展开大小/比例/层数、CPU、时限和输出。扫描未完成或扫描器不可用时，不宣称文件已安全。

去重只在允许的同一账号/兼容 scope 内，下载、HEAD、Range、ETag/304 均先授权。引用附件或从项目截图必须验证父子项目一致性；quota 包含临时文件、提取物、checkpoint 与发布副本。

HTML/SVG/主动 PDF、Markdown raw HTML 等不在主站登录 origin 直接运行。首期可下载或纯文本查看；完整预览采用独立站点、限定 revision 的快照、一次性短时启动票据与短时预览授权，不带主站 Cookie，不在长期 URL/日志传秘密。iframe 最小 sandbox/CSP，按需启用脚本，默认禁止任意网络、top navigation/弹窗/表单；子资源也受快照范围控制。

Publisher 的控制 token/端口和原始根不公开。首期关闭新增公开发布，后续分享明确 private/受限/public 语义、用户确认、撤销与缓存限制。既有本地发布合同独立验证，不因多用户改造直接放通到公网。

删除流程为阻断访问→处理活动 Run→清理业务和 checkpoint/归档→清理文件/预览/发布/缓存→保留必要审计。物理清理可异步重试，SQL 删除成功不代表跨存储清理完成。

## 13. 事件、审批与客户端状态

Run SSE 保留稳定事件名、sequence 与 Last-Event-ID，业务事件先持久化。ServiceEventProjector 对实时流、event-log、详情和审批响应使用同一安全规则，历史事件也投影；原始 interrupt、内部路径、配置和秘密不回传。序号可有间隙，不能为投影伪造新业务顺序。

通知总线按 owner/scope 分发，不向所有连接广播后在前端过滤。Key 订阅还受其项目/Agent/scope 限制，同一账号有权限收窄时不能只按 account_id 群发。IM、后台启动通知也要从服务端资源推导目标 audience。

长连接绑定建立它的 session/key/grant，持续检查过期/撤销，兜底目标 15 秒。API 流通过带认证 Header 的 fetch/合适客户端建立，不把 Key 塞进 EventSource URL；网页同源 EventSource 使用 session。账号停用与 Key 撤销关闭相关连接，断线不是取消 Run。

提示通知队列有界，溢出可关闭或发送不含私密数据的 resync 提示；客户端重新拉自己的快照。Run 事件持久回放不允许丢未落库数据；慢消费者使用独立游标、分页/带宽和连接限制。

审批按资源授权和当前有效策略执行 CAS。重复相同决策幂等，相反决策 409；审批恢复与取消/停用的事务顺序决定能否执行。Key 要有 approvals:decide 才能批准，不能因客户端没有审批 UI 自动批准；可先保留待审批并通过网页处理，随后重新申请执行槽。

前端 AuthProvider 以 account_id + session_generation 管理状态。登出/失效/换人时关闭 SSE、取消 fetch、清业务缓存/草稿/上传/预览与旧 Runtime token；旧异步结果核对 generation 后才允许写入。跨标签页同步登出/换人，localStorage 只存非敏感偏好或明确按账号分区的数据；不使用全局 Service Worker 缓存私人响应。

登录态业务响应使用 private/no-store，带 hash 静态资产可以公开缓存。相同浏览器 A→B 切换时，A 的历史响应、预览、草稿和附件不能进入 B 的界面。

## 14. 调度、额度、幂等与恢复

请求短事务保存 message、Run、ExecutionContext、调度账本、额度预占与审计，再返回 accepted/queued。网络、模型与媒体处理不在 SQLite 写事务中。公开 RunStatus 沿用 queued/resolving/running/waiting_approval/resuming/succeeded/failed/cancelled/interrupted；调度内部状态单列，不破坏既有事件合同。

公平调度以账号为主，不以 Key 数量为主；网页、脚本、业务系统一起计入账号并发。可按交互/后台来源设权重，但不能靠伪造来源或新建 Key 绕过总限额。旧接入未映射时按现有兼容 scope 单独计量，显式迁移后再配置它在账号总量内的子限额，避免上线突然截断原吞吐。

首轮压测可采用 50 注册账号、10 在线、4 并行 Run 的模型，下列数字为待验证初值：

| 资源 | 初值 | 约束 |
|---|---|---|
| 活动 Run | 每账号 1、服务 4、每会话 1 | 子 Agent/Provider 真实并发另计，不能一个槽无限展开 |
| 排队输入 | 每账号 20、全局 200 | 达限返回 429/Retry-After，不先无限持久化大输入 |
| 后台任务 | 全局最多占 1 个执行槽 | 为交互保留容量，配置应可调整 |
| 子模型调用 | 每 Run 最多 2 并行 | 还受 Provider 总量与账号预算控制 |
| 媒体提取 | 初始独立并发 2 | 不占满认证/事件/普通请求池 |
| 事件连接 | 每账号全局通知 3、Run 流合计 6 | 全部 Key 与网页共同计数，可设单 Key 更小限制 |
| Run/审批时限 | 初始 15 分钟/24 小时 | 平台可按 Agent 缩短；到期可恢复地终止 |

手动压缩、摘要、转写/视频和审批恢复都走公共准入，不能保留直达 Provider/_launch_run 的旁路。待审批释放模型槽、保留会话链，恢复时重新申请容量。当前连续补充消息合并排队 Run 的语义通过测试保留，不在改造中暗改。

Token 数、费用、工具调用、存储与时长分开计量。Web 账本分别记录输入/输出 Token 数、各自单价和费用；Run 预留时保存单价快照，结算使用持久化的模型用量事件。费用使用整数单位计算，预估费用用于并发预留，Provider 侧硬额度仍需配置，服务估算无法保证外部绝不超支。

Idempotency-Key 与请求体摘要/结果引用同事务保存，建议至少 24 小时。作用域按账号/资源范围和操作，不按 Key ID；返回旧结果前仍用当前权限校验。审批/取消/终态幂等。外部写工具使用业务幂等或 outbox/回执；结果不确定时不盲目重放，整个 Run 不承诺 exactly-once。

首期用 DATA_DIR 的 OS 锁保证一个服务进程和 Scheduler。当前进程内锁、任务/订阅及启动时 interrupt_incomplete_runs 不支持仅加 uvicorn workers 扩容。SQLite 使用 WAL、foreign_keys、busy_timeout、短事务和本地磁盘，观测 WAL 增长、busy 与写入吞吐。

崩溃后可重新验证并继续已接受未启动任务；执行中标 interrupted，避免重复外部副作用；待审批仅在 checkpoint 完整且仍授权时恢复等待。Foundation/checkpoint 不一致要对账，失败安全中断并保留诊断。启动先锁和恢复再接任务，优雅停止先停止准入再处理活动 Run。

多实例阶段需一起设计 PostgreSQL、可靠队列/lease/fencing、共享事件、对象存储与独立 Worker，单换数据库不能解决重复执行和进程状态问题。

## 15. 定时任务、IM 与产品界面

### 15.1 后台委托

定时任务保存账号、目标项目/会话、来源与限定 grant，不保存浏览器 session 或用户访问 Key。网页登出/轮换 Key 不无故使任务失效；账号停用、委托撤销、项目归档或能力撤销则暂停。再次启用账号不自动花费额度补跑历史任务。

触发幂等按 schedule_id + scheduled_for；IANA 时区、DST/catch-up、上次仍运行和错过执行沿用并扩展测试。调度触发重新校验账号、grant、资源、模型和预算，经统一准入，不构造隐式管理员上下文。

普通用户可以在 Web 工作台使用定时任务；这是普通账号能力，不属于管理员配置页。其可见、创建、修改、立即运行和删除范围均限定在本人拥有的项目与会话。定时触发必须恢复持久化的任务所属账号委托，并复用普通 Web Run 的服务授权、Agent/模型授权、项目权限、订阅费用额度、余额/欠费与并发检查；不能调用桌面单用户入口作为 Web 用户的执行身份。该后台准入链路通过测试前，不应仅通过显示菜单把 Web 定时任务视为已完成。

IM 首期新接入默认关闭，完成专项后启用。验证签名/时间窗/重放，以 channel + external identity 建立一次性挑战绑定。私聊映射到已确认账号，群聊不默认获得某成员的个人项目权限；群共享空间需要独立产品/授权设计。

审批卡片同时校验签名、绑定代次、实际审批人、资源与 pending 状态；持有 approval_id 或群成员身份不等于可批准。投递使用 outbox，发送前复查 endpoint、scope、账号/grant 状态，撤销后不投递排队私密内容。全局通道/收件人目录归管理员，普通用户只能看自己的绑定和回执；生产不注册 Fake IM。

### 15.2 用户工作台

普通导航建议为项目/对话、已发布 Agent、我的任务、个人设置；仅一个 Agent 时可直接进入对话。设置包括账户安全与访问 Key、语言/主题/布局、平台允许的默认选项。模型固定时不展示可编辑模型设置；MCP/Skill 通常用业务能力说明代替管理页面。

工作台提供“我的权限与资源”视图：列出本人项目及业务资源、可用 Agent/模型能力、API 使用资格、账号级额度/并发限制及其授权来源，并标明受限或待审批项。用户可提交 API 开通、能力范围或额度变更申请，查看申请状态与处理结果；批准前不改变有效权限。视图和申请接口只读写当前账号的数据，不能接受客户端提交的 account_id 作为目标身份。

Key 页面统一称“访问 Key”：展示名称、脱敏标识、状态、创建/到期/最后使用、Agent/scope/项目有效范围，提供获准范围内创建、轮换、撤销与请求示例；不让用户先选择个人/应用类型。不可自行改变账号授权，权限申请入口与 Key 自助管理分开。额外授权和兼容绑定只在管理面有必要时展示。创建页说明多个 Key 共用账号额度、撤销不删除资源。

管理员控制台独立导航：用户与授权/配额、模型与凭据、Agent 发布、Skill 资源、MCP 连接、访问 Key 治理、旧接入与特殊集成、审计/运维。新客户端无需普通用户在“旧接入”中注册。

排队显示原因与取消；费用准入失败时说明是欠费、月订阅额度耗尽且余额不足，或并发达到上限；会话过期处理当前账号草稿，换账号不带入。审批显示真实业务目标和安全摘要，禁用能力不显示可越权的批准按钮。网页与 API 错误都给出稳定机器码与可行动说明。

所有 UI 复用全局字号、control height、radius、语义颜色和 Lucide 图标。实施后按 AGENTS.md 在真实浏览器检查聊天、侧栏、设置、Skills/MCP 管理、预览及移动端计算样式，以及键盘/读屏路径。

## 16. 部署、审计、备份与删除

保持 Linux systemd 单服务交付，HTTPS 同源反向代理；仅信任配置代理的 Forwarded/X-Forwarded-*，可信 Host/public origin 固定配置。session/Key、授权表、目录边界或实例锁初始化失败时拒绝启动。

公开只暴露主入口和经验证的预览站点；Runtime/Publisher 控制口、DB、metrics 不直接公网开放。SSE 关闭代理缓冲，设置心跳/超时/连接限额。公开 liveness 只返回最小信息，readiness 与路径/通道/队列诊断受管理权限保护。主站配置 CSP、frame-ancestors、nosniff、Referrer-Policy、HTTPS/HSTS。

审计记录登录、session/Key 签发撤销、账号/角色/API 资格、能力/模型/Key 配置发布、集成 grant、预算、审批、导出/删除和归属迁移。字段为 actor、account/scope、credential_id、动作、目标、结果、策略 revision 和 request_id，不包含密码/明文 Key/聊天正文/完整工具参数。

安全关键成功变更与审计同事务，审计失败拒绝变更；失败尝试日志有界。数据库审计不能抵抗服务器管理员篡改，更高要求外送独立只追加系统。指标覆盖授权拒绝、Key 失效、DB busy/WAL、队列年龄、容量/用量、SSE/重连、提取超时、存储和清理失败，标签不放秘密或无限用户标识。

备份包括 Foundation、安全表与 Key 摘要、checkpoint、归档、项目/附件/提取物、预览/发布元数据、平台配置和出站凭据恢复密钥。首期维护窗口暂停写入/执行，以 SQLite backup API 备份各库并快照文件，生成同一 manifest/校验和。单库在线 backup 不自动保证跨库/文件一致性。

恢复在隔离目录验证 owner/Key grant/文件/凭据/任务一致性，默认不启用 Scheduler/IM 投递，避免副本向真实收件人重复发信。恢复出的旧 session 全部撤销；Key 撤销记录存在“备份后撤销丢失”风险，需与独立撤销记录/增量日志对账，无法对账时恢复环境不开放 API，先明确重签/停用处理，不能让已泄露 Key 复活。

RPO ≤ 24 小时、RTO ≤ 2 小时可作待演练目标，不是已验证 SLA。备份加密、保留/访问控制和 Key 恢复方案明示配置。用户注销或管理员删除均先停用再清理，Key 全部撤销；跨存储 cleanup 可重试，备份按保留期到期，不承诺立即逐条抹除历史备份。恢复必须重放备份后的删除记录，避免已注销账号恢复可用。审计保留无正文 tombstone，导出文件短期授权下载并自动清理。

## 17. 迁移与桌面兼容

### 17.1 迁移顺序

1. 只读盘点 DB/schema、全部路由、项目/附件/checkpoint/归档、旧 App Key 状态与会话/配置/额度、定时任务/IM/Publisher，识别路径越界和不一致关系。
2. 暂停入口/调度/投递、取得一致备份与旧发行版本，进入维护模式并取得实例锁。
3. 建立管理员和指定历史个人数据接收账号，形成逐项目/旧接入归属清单；不分配给第一个登录者，不按创建管理员猜测旧应用拥有者。
4. 增量创建账号/session/统一 Key/归属/审计等表；旧 Key 用 compatibility binding 指向唯一凭据权威，保持 revoked/deleted、hash、app_id 与会话 ID。
5. 旧 scope/namespace、integration grant、既有模型/MCP 出口和自动执行合同逐项映射。未明确拥有者的旧接入按原授权继续隔离验证；不建立虚构个人账号，不扩大权限或强制换 Key。
6. 新个人项目建立 owner；根外历史路径隔离或显式迁移，文件移动采用持久阶段记录、staging/校验和，可中断续作，不能复制任意主机路径。
7. 新用户不能继承旧 Full Access 为宿主权限；对旧接入已验证能力做显式兼容，不能以安全收紧为名暗中关闭其合法合同。旧个人定时/IM 委托暂停，拥有者确认后启用。
8. 对账全部资源唯一归属、Key 有效 scope、应用间隔离、会话唯一键、文件/checkpoint、审计和额度。旧 Key 不可读取新账号全部资源，普通用户不可读取未分配对象。
9. 完成账号 A/B、多 Key、两个旧接入与桌面回归，验证撤销、原集成同步/自动工具、迁移重跑、备份恢复后再开放。

迁移可重跑而不重复创建资源或复活撤销凭据。多份存储不能靠单次 SQL 事务整体回滚；每阶段有恢复点和对账结果。尚无新写入时可恢复备份+旧程序；已有新写入应前向修复或经显式数据保全方案回退，不能直接回滚丢数据。旧 Web 版本缺少多用户边界，恢复后不得直接继续公网暴露。

### 17.2 桌面保护

桌面仍使用本机身份、写令牌、本机模型/环境与独立数据根，不切换到新 Runtime SDK 主路径，不要求桌面用户登录 Web。app factory/ServiceContainer 小步提取，保留原路由输入输出和行为测试；缺少 Web/Key 上下文时不自动以桌面身份处理远程请求。

当前系统的模型设置、原生文件夹、Tauri 预览/更新、聊天/审批/取消/SSE 与既有数据升级均做回归。Linux 路径与权限/服务行为在 x86_64/aarch64 发行环境验证，不能用 Windows 测试替代。

## 18. 实施顺序与质量门禁

| 阶段 | 交付 | 退出条件 |
|---|---|---|
| P0 设计与盘点 | 本文、170 路由清单、Key/资源合同、迁移映射方案、容量模型 | 不存在两套新 Key/双状态权威/未分类入口，账号与旧 scope 关系明确 |
| P1 入口与兼容骨架 | app factory、Web/管理/服务路由 allow-list、统一 Context | Web 与桌面合同回归；未完成新认证时仅本地验证 |
| P2 账号与资源隔离 | 登录/CSRF/MFA 基础、账号授权、ScopedRepository、owner 迁移、DTO | A/B、两个旧接入、列表/批量/下载/SSE 归属测试通过 |
| P3 统一访问 Key | 一张 Key 主表、账号 API 资格、本人/管理 Key 操作、scope、撤销、共同额度 | 一个账号多 Key 可用；跨 Key 重试、范围收窄、旧入口拒绝、禁止管理提权全部通过 |
| P4 执行与可靠运行 | ServiceExecutionPolicy、出站凭据、文件/网络限制、调度/额度、定向事件 | 网页与 Key 同上限；子 Agent/后台无旁路，故障与恢复用例通过 |
| P5 产品闭环 | 用户/管理员界面、Key 使用示例、迁移/恢复工具与双模式回归 | 真实浏览器从建账号到网页/API 完成同一 Agent 任务闭环 |
| G1 受控内测 | P1–P5 全部产物和报告 | 统一 Key 属于本轮闭环；客户端改用账号 Bearer Key，基础隔离与恢复演练通过 |
| P6 专项与正式交付 | 新定时/IM/隔离预览专项、生产 MFA/HTTPS、容量/监控、运维手册 | 每项独立验收后启用，不捆绑未完成能力；公网门禁全部通过 |
| 后续扩展 | OIDC、服务账号、协作、用户出站凭据、E2 沙箱、多实例 | 单独 ADR、权限/迁移与端到端测试，不作为首期隐含依赖 |

先以 P0–P5 的闭环保证质量，不用增加 Key 类型或重写执行框架来代替边界治理。工期在测试基线和原接口影响评估后估算；容量/交付日期不从代码行数承诺。

### 18.1 模块建议

`bootstrap/ServiceContainer` 装配显式模式；`web/auth` 管 session/账户；公共 `access_keys` 管账号服务 Key；`authorization/scoped_repository` 管资源/scope/grant；`execution_context/service_execution_policy` 管执行边界；`credential_resolver` 管出站凭据；`dispatcher/quotas` 管准入；`event_projector/event_router` 管输出与分发；各入口 router/DTO 只做其合同适配。

模块路径实施前按现有依赖调整，不必一次全仓重构。按 AGENTS.md，修改任一函数/类/方法前做 GitNexus upstream impact、报告高风险与 d=1 调用者；修改后做 detect_changes 范围核验，提交前完成仓库要求。

### 18.2 必须通过的验证矩阵

测试至少包含普通账号 A/B、管理员、A 的两个范围不同 Key、B Key、管理员服务 Key、旧 App Key 路由拒绝、未映射项目、撤销/过期 Key。

| 类别 | 必测场景 | 判定 |
|---|---|---|
| 登录/session | 邀请一次消费、限流、CSRF、固定会话、过期/撤销、MFA、最后管理员保护 | 无身份/角色绕过，密码校验池有界 |
| Key 统一 | 同账号多个用途 Key、命名变化、创建/轮换/撤销/过期、API disabled | 不按用途分类型；一处状态权威；Key 不自行签发/提权 |
| 管理隔离 | 普通/管理员服务 Key 直调管理 API，用户调 project-scope 模型/MCP/Agent/Skill 配置 | 全部拒绝；只允许安全已发布目录 |
| 资源范围 | A/B 互访，同账号受限 Key 访问其他项目，列表/计数/批量/附件/HEAD/Range/下载/SSE | 无越权内容/元数据；非法批量无部分写入 |
| 网页/API 一致 | 同账号两个入口访问相同项目/会话，多 Key 并发、总预算、Key 删除后网页读内容 | 同归属/总额度；Key 删除不删业务数据；不得绕过总并发 |
| 幂等/namespace | 跨 Key 轮换重试，同键异 body | 去重正确，结果仍须当前授权 |
| 旧入口 | 旧 ha1/header、`/agent/v1` 和应用管理路径 | 全部 fail-closed；历史记录不认证、不自动转移归属 |
| 特殊 grant | 普通 Key 调模型/MCP/Agent 配置接口 | 拒绝配置管理；仅管理员管理平台能力 |
| 执行路径 | Controlled 归一化、子 Agent/脚本/MCP、手动压缩/提取、审批取消竞态 | 无宿主执行/权限旁路；全部经过执行与额度准入 |
| 文件/网络 | 路径编码/UNC/ADS/symlink/junction/竞态，history/thread 猜测，SSRF/DNS/重定向 | 不读写其他资源、不泄露出站秘密，精确出口生效 |
| 主动内容/上传 | HTML/SVG/PDF/Markdown、票据重放、慢提取/压缩炸弹/扫描故障 | 主站身份隔离；staging/输出有界；未扫描不当作安全 |
| 事件/浏览器 | 旧事件投影、raw interrupt、通知范围、慢流/重连、撤销、A→B 异步回填 | 无跨范围/跨身份串流；序号回放与 resync 可恢复 |
| 故障/清理 | 各提交点崩溃、checkpoint/业务不一致、未知外部副作用、删除失败重试 | 不盲目重放；对账与清理有结果，不留下可访问孤儿 |
| 后台来源 | 定时 DST/catch-up/停用，IM 签名/重放/审批人与绑定代次 | 委托明确且可撤销，无隐式管理员权限 |
| 迁移/恢复 | 真实旧库混合数据、归属未确认、重跑、旧 Key 撤销、备份后撤销 | 不合并资源/扩权/复活 Key；不能对账时不开外部 API |
| 桌面/UI | 本地模型/Key/原生功能/聊天/SSE/更新、各页计算样式、移动/键盘/读屏 | 桌面合同与 token 基线无回归，权限入口正确 |

初始性能目标：约定负载下普通列表/详情服务端 P95 ≤ 300 ms，事件落库到客户端 P95 ≤ 1 秒，撤销流兜底 ≤ 15 秒，24 小时运行无无界队列/内存/临时文件增长。外部 Provider 首响应单独测量，这些目标尚未压测，不应作为当前 SLA。

后端测试使用 `backend\.venv\Scripts\python.exe -m pytest backend\tests ...`。UI 修改通过相关测试、前端构建与真实浏览器计算样式核验；所有修改做 git diff --check。正式开放前由未参与实现的评审者复核身份/Key/资源、执行/文件、迁移/恢复三类边界，并进行失败演练。

## 19. 当前默认项、剩余决策与资料

已由本轮讨论明确的方向：开放自助注册并验证邮箱；用户可自行注销，管理员可停用或删除账号；普通用户能查看自己的权限、资源和 Key 有效范围，可申请权限变更但不能自行提权；普通用户仅管理自身数据和获准凭据；新账号默认不自动获得 API 资格或访问 Key；平台能力由管理员提供；账号可通过网页/API 使用同一服务；客户端使用账号访问 Key，不单独注册应用，旧 App Key 接口下线。

仍需在开发冻结时确定的实施参数：注册默认开放的 Agent、初始月订阅额度/余额与并发，后续订阅包和赠送策略，是否按风险启用 CAPTCHA/邀请码、Key 最长有效期/数量、API 资格开通流程、首发模型范围、公开部署/MFA 方案、历史数据接收者、旧接入托管归属及具体子限额、附件允许类型/扫描依赖、删除宽限/清理时限/备份保留期和实际容量。文中给出建议初值，未将这些当作用户已批准的运营承诺。

首期平台不直接维护组织/租户/独立服务账号。若旧业务需要与个人生命周期完全分离，保留受控 legacy binding 后再设计服务账号，而不是临时让多个管理员共用密码。

配套资料：

- [逐路由建议处置清单](design/web-multi-user-route-inventory-2026-10-25.csv)：记录当前 170 条源路由与统一 Key 目标处置，不代表目标已实现。
- [已有 Web 模式设计背景](HydroAgent-Web模式与多用户改造详细设计.md)：启动/部署背景；身份与 Key 以本文为准。
- [现有 Agent 集成协议](agent-service-integration.md)：旧客户端当前合同，实施前保持原行为回归。
- [现有 Web Linux 部署](HydroAgent-Web-Linux部署与兼容性.md)、[RunEvent 合同](RunEvent-当前合同.md)。

实施校验参考：[OWASP Authorization](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html)、[Session Management](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html)、[CSRF](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)、[Password Storage](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)、[SSRF](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html)、[SQLite WAL](https://www.sqlite.org/wal.html)、[SQLite backup](https://www.sqlite.org/backup.html)。这些是原则性参考，不表示本轮已完成依赖版本专项验证。
