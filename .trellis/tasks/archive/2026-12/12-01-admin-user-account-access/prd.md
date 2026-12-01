# 管理员跨用户访问与全量读写操作

## 目标与用户价值

支持具备 `ADMIN` 角色的管理员在「用户管理」列表中一键打开其他已激活或已禁用用户的独立工作台标签页，通过 URL 承载目标用户上下文并支持同时打开多个标签页分别查看与操作不同用户的数据；管理员可在目标用户视角下执行与账户所有者等价的全部读写操作（看盘、账户与费率管理、交易买卖/编辑/作废、批次重算、止盈配置、策略表、自选关注、企业微信通知配置与测试等），同时严格保持普通用户之间的数据隔离与操作审计可追溯性。

## 已确认的代码库事实

### 1. 认证、角色与审计体系
- 用户模型包含角色 `ADMIN` / `USER` 与状态 `INVITED` / `ACTIVE` / `DISABLED`（`backend/app/models/auth.py:25-48`、`frontend/src/api/types.ts:3-16`）。
- 新受邀用户初始状态为 `INVITED` 且不创建默认资金账户；仅在首次验证码登录时切换为 `ACTIVE` 并初始化默认 CNY 账户与 `DEFAULT` 策略（`backend/app/services/auth.py:231-233, 343`）。
- 鉴权依赖由 `get_current_user`（解析 HttpOnly Cookie 会话）、`require_admin`（校验 `ADMIN` 角色）与 `request_actor`（返回 `current_user.email` 供 `AuditEvent.actor` 记录）构成（`backend/app/api/deps.py:43-65`、`backend/app/models/ledger.py:370-382`）。
- 管理员用户管理接口与页面位于 `backend/app/api/v1/admin.py:20-92` 与 `frontend/src/pages/AdminUsersPage.vue:1-250`；生产环境由 FastAPI 提供 SPA History 路由回退（`backend/app/main.py:65-85`）。

### 2. 数据隔离与资源分层
系统受保护业务接口按归属分为三层：
- **账户级资源**（由 `resolve_account` / `resolve_user_trade` / `resolve_user_lot` / `resolve_user_target` 按 `Account.user_id` 校验，越权返回 404，`backend/app/api/deps.py:73-121`）：
  - 账户更新 `PATCH /accounts/{account_id}`（`backend/app/api/v1/router.py:460-494`）
  - 总览 `/dashboard`、持仓 `/positions`、复盘汇总 `/analytics/summary`、周期 `/cycles`
  - 交易 `/trades`、`/trades/buy`、`/trades/sell/preview`、`/trades/sell`、`/trades/{id}`、`/trades/{id}/void`
  - 批次与重算 `/securities/{id}/lots`、`/securities/{id}/recalculate`、`/lots/{id}/matches`
  - 批次止盈目标 `/lots/{id}/targets`、`/targets/{id}`
  - 自选关注 `/watchlist`、`/watchlist/{security_id}`
  - 实时行情 `/quotes`、`/quotes/stream`（SSE 通过 `MarketDataHub.subscribe_client` 按 `user_id` + `account_id` 过滤标的，`backend/app/api/v1/router.py:1607-1706`、`backend/app/market_data/hub.py:617-668`）
- **用户级资源**（直接按 `user_id` 隔离，跨该用户多账户共享）：
  - 资金账户列表与新建 `GET /accounts`、`POST /accounts`（`backend/app/api/v1/router.py:414-458`）
  - 全局与个股止盈设置 `GET/PUT /profit-settings`、`GET/PUT /securities/{id}/profit-settings`（`backend/app/models/ledger.py:298-319`、`backend/app/api/v1/router.py:1512-1575`）
  - 个股买卖策略档位表 `/securities/{id}/strategy-rows*`（`backend/app/models/ledger.py:100-128`、`backend/app/api/v1/router.py:1751-1875`）
  - 企业微信通知推送配置与测试 `GET/PUT /notifications/wecom`、`POST /notifications/wecom/test`（`backend/app/api/v1/notifications.py:34-88`）
- **全局共享资源**（所有已登录用户共用）：
  - 证券基础资料 `/securities*`、行情缓存、分时与 K 线数据（`backend/app/api/v1/market.py:97-337`）。

### 3. 前端上下文与路由结构
- 现有受保护路由包含 `/dashboard`、`/security/:market/:symbol`、`/trades`、`/analytics`、`/admin/users`（`frontend/src/router/index.ts:10-42`）。
- 全部 HTTP API 调用经 `frontend/src/api/client.ts:13-117` 发出；实时行情 SSE 由 `frontend/src/stores/quotes.ts:30-120` 维护；全局活跃账户由 `frontend/src/stores/accounts.ts:15-93` 按用户 ID 隔离持久化在 `localStorage`。

## 需求规格

### R1. 用户管理入口与多标签页打开
- 在「用户管理」页面（`frontend/src/pages/AdminUsersPage.vue`）的操作列新增「进入账户」操作。
- 仅对**非当前管理员本人**且状态为 `ACTIVE` 或 `DISABLED` 的用户行展示「进入账户」；对管理员自身行及 `INVITED`（待激活）用户行不展示该入口。
- 点击「进入账户」后，在**新的浏览器标签页**打开目标用户工作台（URL 路径体现目标用户 ID，如 `/u/:userId/dashboard`），支持同时打开多个不同用户的标签页并行查看与操作。

### R2. URL 驱动的隔离上下文与导航保持
- 目标用户身份仅由当前标签页的 URL 路径 `/u/:userId/...` 承载，覆盖全部业务工作台子路由：
  - `/u/:userId/dashboard`（总览）
  - `/u/:userId/trades`（交易流水）
  - `/u/:userId/analytics`（复盘分析）
  - `/u/:userId/security/:market/:symbol`（持仓详情）
- 严禁将代管目标写入服务端登录会话（Cookie）或跨标签页共享的 `localStorage` 全局切换键，确保多标签页同时查看用户 A、用户 B 与管理员自身时完全隔离、互不串扰。
- 在代管标签页内切换总览/流水/复盘/持仓详情或切换该用户的不同资金账户时，URL 始终保留 `/u/:userId` 前缀；刷新页面后仍停留在目标用户视角。
- 管理员若手动访问 `/u/<自身ID>/...`，前端自动重定向至普通自身路由（如 `/dashboard`），不进入冗余代管态。
- 资金账户选择器的 `localStorage` 记忆键按「当前有效用户 ID」隔离，切换他人资金账户不会覆盖管理员自身或其他用户的选中记忆。

### R3. 后端统一有效主体解析与全量读写权限
- 新增后端有效用户上下文解析机制：业务接口支持通过显式请求头 `X-Acting-User-Id`（SSE 流接口 `/quotes/stream` 支持查询参数 `actingUserId`）指定目标用户 ID。
- 后端鉴权规则：
  1. 未传目标用户 ID 或目标用户 ID 等于当前登录用户 ID：按本人上下文处理，与现有行为完全一致。
  2. 普通用户（`role != ADMIN`）传入非本人目标用户 ID：一律拒绝并返回 `403`。
  3. 管理员传入不存在的目标用户 ID：返回 `404`。
  4. 管理员传入状态为 `INVITED` 的目标用户 ID：拒绝并返回 `422`（避免提前隐式创建默认账户及破坏撤销邀请语义）。
  5. 管理员传入状态为 `ACTIVE` 或 `DISABLED` 的目标用户 ID：切换有效业务主体为目标用户，允许执行**全部账户级与用户级读写操作**，包括：
     - 资金账户：列表查询、新建账户、编辑账户名称/券商/费率；
     - 交易与持仓：总览、持仓、周期、复盘汇总、买入、卖出预览、卖出、编辑交易、作废交易、批次查看、批次重算；
     - 止盈与策略：批次止盈目标增删改、全局与个股止盈设置读写、个股买卖策略档位表全部读写；
     - 自选与通知：关注列表增删改查、企业微信通知配置读写与测试消息发送；
     - 行情订阅：`/quotes` 与 `/quotes/stream`（SSE 按目标用户持仓/自选/账户推送行情）。
- 认证与系统管理接口（`/auth/me`、`/auth/logout`、`/admin/users*`）始终绑定真实登录的管理员会话，不受代管上下文影响。
- 新增 `GET /api/v1/admin/users/{user_id}`（仅 `ADMIN` 可访问）供代管标签页初始化加载目标用户资料。

### R4. 操作提示、防误操作与审计可追溯
- 进入目标用户视角后，桌面端与移动端顶部均展示醒目的代管状态提示条，明确标示正在查看并操作的目标用户（显示名称/邮箱，若目标用户为 `DISABLED` 则附带「已禁用」标签），并提供「返回我的账户」快捷操作。
- 浏览器标签页标题（`document.title`）在代管态下附带目标用户标识，便于管理员在多标签页之间快速区分。
- 所有写入触发的审计事件（`AuditEvent.actor`）必须继续记录**真实执行操作的管理员邮箱**（而非目标用户邮箱），保证跨用户代操作具备真实审计链路。

## 非范围声明（Out of Scope）

- 不引入无认证的“伪造登录 Cookie / 切换真实会话”机制（不替代对方登录，也不踢出对方已有会话）。
- 不允许管理员进入或代操作 `INVITED`（未激活）用户，也不因代管访问自动激活 `INVITED` 或重新启用 `DISABLED` 用户。
- 不改变普通用户之间既有的严格隔离策略（普通用户越权直查他人资源 ID 仍返回 404，携带代管头返回 403）。
- 不新增独立于现有 `AuditEvent` 之外的新审计报表页面。

## 验收标准

- [ ] **入口与状态过滤**：管理员访问 `/admin/users` 时，`ACTIVE` 与 `DISABLED` 的其他用户行显示「进入账户」，`INVITED` 用户行与管理员自身行不显示；点击后在新标签页打开 `/u/:userId/dashboard`。
- [ ] **多标签页并行隔离**：管理员同时在两个标签页打开用户 A（`/u/<A>/dashboard`）与用户 B（`/u/<B>/dashboard`），并保留自身标签页（`/dashboard`），三个标签页各自的账户列表、总览持仓、SSE 行情、刷新后状态及切换页面均互不干扰。
- [ ] **全量读写覆盖**：管理员在目标用户（含 `ACTIVE` 与 `DISABLED`）视角下，可完整执行资金账户新建与费率编辑、买卖/编辑/作废交易、批次重算、批次止盈目标增删改、全局与个股止盈设置、策略档位表读写、自选关注增删改查、企业微信配置读写与测试推送，且所有变更真实落入目标用户名下、不污染管理员自身数据。
- [ ] **权限边界校验**：
  - 普通用户携带 `X-Acting-User-Id` 或 `actingUserId` 访问业务接口一律返回 `403`，访问 `/u/:userId/...` 前端自动拦截回 `/dashboard`；
  - 管理员携带 `INVITED` 用户 ID 返回 `422`，携带不存在用户 ID 返回 `404`；
  - `/auth/me` 与 `/admin/users*` 在代管态下仍以真实管理员身份响应。
- [ ] **视觉提示与审计**：代管标签页桌面端与移动端均显示目标用户醒目提示条与区分性网页标题；管理员代为写入的交易/重算等 `AuditEvent.actor` 记录真实管理员邮箱。
- [ ] **回归与质量门禁**：后端 `pytest` 全部通过（含新增管理员代管集成测试与既有 `test_auth_and_isolation.py`），前端 `npm run type-check` 与 `npm run build` 通过。
