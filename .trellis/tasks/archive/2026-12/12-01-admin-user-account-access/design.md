# 技术设计：管理员跨用户访问与全量读写操作

## 1. 架构总览与核心边界

核心设计原则：**身份认证（Actor）与数据归属主体（Subject / Effective User）解耦，且数据归属主体由无状态请求级参数 + 标签页 URL 驱动，不污染 Cookie 会话与跨标签页全局状态。**

```
浏览器标签页 1 (/dashboard)             -> 无 X-Acting-User-Id          -> effective_user = admin
浏览器标签页 2 (/u/<alice>/dashboard)   -> Header: X-Acting-User-Id=<A> -> effective_user = alice, actor = admin
浏览器标签页 3 (/u/<bob>/trades)        -> Header: X-Acting-User-Id=<B> -> effective_user = bob,   actor = admin
SSE 连接       (/quotes/stream?actingUserId=<A>)                        -> effective_user = alice
```

### 职责边界
| 层次 | 依赖 / 状态 | 绑定主体 |
|---|---|---|
| 会话认证 `/auth/me`, `/auth/logout` | `get_current_user` | 真实登录用户（`current_user`） |
| 管理员后台 `/admin/users*` | `require_admin` | 真实登录管理员（`current_user`） |
| 审计操作人 `request_actor` | `get_current_user` | 真实登录管理员邮箱（`current_user.email`） |
| 公共证券与行情缓存 `/securities*`, `/intraday`, `/chart` | `get_current_user` | 任意已登录用户（全局共享数据） |
| 全部账户级 & 用户级业务接口（含 `/notifications/wecom*`、`/quotes/stream`） | `get_effective_user` | 目标有效用户（默认为 `current_user`，管理员指定合法目标时切换为目标 `User`） |

---

## 2. 后端设计

### 2.1 有效主体解析依赖（`backend/app/api/deps.py`）
新增常量与依赖函数：
- `ACTING_USER_HEADER = "X-Acting-User-Id"`
- `ACTING_USER_QUERY_PARAM = "actingUserId"`
- `resolve_acting_user(session: Session, current_user: User, target_user_id: str | None) -> User`（纯校验函数，便于单测与复用于 HTTP / SSE）：
  1. `normalized = (target_user_id or "").strip()`；若为空或 `normalized == current_user.id`，直接返回 `current_user`。
  2. 若 `current_user.role != UserRole.ADMIN.value`，抛出 `ForbiddenError("仅管理员可访问其他用户的账户")`（HTTP `403`）。
  3. `target = session.get(User, normalized)`；若 `target is None`，抛出 `EntityNotFoundError("目标用户不存在", details={"user_id": normalized})`（HTTP `404`）。
  4. 若 `target.status == UserStatus.INVITED.value`（即不在 `{ACTIVE, DISABLED}` 集合内），抛出 `ValidationError("待激活用户尚未初始化账户，无法进入访问", details={"user_id": normalized, "status": target.status})`（HTTP `422`）。
  5. 返回 `target`。
- `get_effective_user(request: Request, current_user: User = Depends(get_current_user), session: Session = Depends(get_db)) -> User`：
  - 优先读取 `request.headers.get(ACTING_USER_HEADER)`；仅当请求头未传时回退读取 `request.query_params.get(ACTING_USER_QUERY_PARAM)`（主要服务浏览器原生 `EventSource` 无法自定义 Header 的 SSE 场景，且校验逻辑完全一致）。
  - 调用 `resolve_acting_user(session, current_user, raw_target_id)` 返回生效主体。

> **重要不变量**：`request_actor` 保持依赖 `get_current_user` 而非 `get_effective_user`，因此所有 `TradeLedgerService(session, actor=actor)`、`RecalculationService(session, actor=actor)`、`ProfitTargetService` 等写入产生的 `AuditEvent.actor` 自动记录真实管理员邮箱。

### 2.2 管理员单用户查询接口（`backend/app/api/v1/admin.py`）
新增路由：
- `GET /api/v1/admin/users/{user_id}`：
  - 依赖 `require_admin`、`get_db`。
  - 查询 `session.get(User, user_id)`；不存在抛 `EntityNotFoundError("用户不存在", details={"user_id": user_id})`（404）。
  - 返回 `user_data(user)`（与 `GET /api/v1/admin/users` 元素结构完全一致，前端复用 `AuthUser` 类型）。

### 2.3 业务路由替换清单
- `backend/app/api/v1/router.py`：
  - 将全部归属型接口的 `current_user: User = Depends(get_current_user)` 替换为 `effective_user: User = Depends(get_effective_user)`，并将函数体内对应的 `current_user.id` 替换为 `effective_user.id`：
    - `/accounts` (`GET`, `POST`)、`/accounts/{account_id}` (`PATCH`)
    - `/watchlist` (`GET`, `POST`)、`/watchlist/{security_id}` (`PATCH`, `DELETE`)
    - `/trades` (`GET`)、`/trades/buy`、`sell/preview`、`/trades/sell`、`/trades/{trade_id}` (`PATCH`)、`/trades/{trade_id}/void`
    - `/positions`、`/securities/{security_id}/lots`、`/lots/{lot_id}/matches`、`/cycles`
    - `/lots/{lot_id}/targets` (`GET`, `POST`)、`/targets/{target_id}` (`PATCH`, `DELETE`)
    - `/analytics/summary`
    - `/profit-settings` (`GET`, `PUT`)、`/securities/{security_id}/profit-settings` (`GET`, `PUT`)
    - `/securities/{security_id}/recalculate`
    - `/quotes`、`/quotes/stream`（传给 `resolve_account` 和 `quote_hub.subscribe_client` 的均使用 `effective_user.id`）
    - `/dashboard`
    - `/securities/{security_id}/strategy-rows*`（全部 6 个路由）
  - 保留 `/securities` (`GET`, `POST`)、`/securities/{security_id}/proxy` (`PATCH`) 使用 `_current_user: User = Depends(get_current_user)`。
- `backend/app/api/v1/notifications.py`：
  - `get_wecom_notification_config`、`save_wecom_notification_config`、`test_wecom_notification` 均切换为 `effective_user: User = Depends(get_effective_user)`，使管理员可读取、修改并测试发送目标用户的企业微信 Webhook 配置（测试消息中的 `user_label` 使用目标用户名称/邮箱）。

### 2.4 后端数据模型与兼容性
- **零数据库 Schema 变更**：无需 Alembic 迁移，不改动本地 `ledger.db` 任何表结构与存量数据。
- **向后兼容**：不携带 `X-Acting-User-Id` / `actingUserId` 时，所有既有客户端、测试脚本与普通用户行为 100% 不变。

---

## 3. 前端设计

### 3.1 路由与路径工具
1. **新增路径辅助模块 `frontend/src/utils/workspaceRoute.ts`**：
   - `buildWorkspacePath(path: string, actingUserId?: string | null): string`：当 `actingUserId` 非空且 `path` 属于工作台业务路径（`/dashboard`、`/trades`、`/analytics`、`/security/...`）时返回 `/u/${encodeURIComponent(actingUserId)}${path}`；否则原样返回。
   - `stripActingPrefix(path: string): string`：剥离 `/u/:userId` 前缀，返回规范子路径（供高亮导航、标题计算、`startsWith('/security/')` 判定复用）。
2. **路由表扩展 `frontend/src/router/index.ts`**：
   - 新增代管工作台子路由组：
     - `{ path: '/u/:userId', redirect: (to) => \`/u/${to.params.userId}/dashboard\`, meta: { requiresAdmin: true } }`
     - `{ path: '/u/:userId/dashboard', component: DashboardPage, meta: { requiresAdmin: true, actingUserRoute: true, title: '总览' } }`
     - `{ path: '/u/:userId/security/:market/:symbol', component: SecurityDetailPage, meta: { requiresAdmin: true, actingUserRoute: true, title: '持仓详情' } }`
     - `{ path: '/u/:userId/trades', component: TradesPage, meta: { requiresAdmin: true, actingUserRoute: true, title: '交易流水' } }`
     - `{ path: '/u/:userId/analytics', component: AnalyticsPage, meta: { requiresAdmin: true, actingUserRoute: true, title: '复盘分析' } }`
   - 增强 `router.beforeEach` 全局守卫：
     - 解析 `const targetUserId = typeof to.params.userId === 'string' ? to.params.userId.trim() : ''`。
     - 若存在 `targetUserId`：
       1. 非管理员 -> 清空代管态并返回 `/dashboard`。
       2. `targetUserId === auth.user?.id` -> 清空代管态并重定向至去掉 `/u/:userId` 前缀的同等路径（保留 `query` 与 `hash`）。
       3. 调用 `await auth.enterActingUser(targetUserId)`（加载 `GET /api/v1/admin/users/{userId}`，校验 `status === 'ACTIVE' || status === 'DISABLED'`）；失败或为 `INVITED` 时提示错误信息并重定向 `/admin/users`。
     - 若不存在 `targetUserId`：调用 `auth.clearActingUser()`。
   - 新增 `router.afterEach` 更新 `document.title`：
     - 代管态：`${pageTitle} · ${targetLabel}（管理员视角） - 交易账本`
     - 普通态：`${pageTitle} - 交易账本`

### 3.2 API 客户端与 SSE 透传
- **`frontend/src/api/client.ts`**：
  - 维护标签页内存级 `let actingUserId: string | null = null`，暴露 `setActingUserId(userId: string | null)` 与 `getActingUserId(): string | null`。
  - 在 `request<T>(path, init)` 中：若 `actingUserId` 存在且 `!path.startsWith('/auth/') && !path.startsWith('/admin/')`，自动附加请求头 `'X-Acting-User-Id': actingUserId`。
  - 新增 `api.adminUser(userId: string)` -> `GET /admin/users/${userId}`。
- **`frontend/src/stores/quotes.ts`**：
  - `buildStreamUrl()` 读取 `getActingUserId()`，非空时在 `/api/v1/quotes/stream` 查询串附带 `actingUserId`。
  - 新增 `connectedActingUserId` 状态对比，在 `reconnectForContext()` / `connect()` 时若上下文切换则关闭旧 SSE、清空旧报价（避免串味）并重连新用户行情流。

### 3.3 状态管理隔离
- **`frontend/src/stores/auth.ts`**：
  - 新增 `actingUser: Ref<AuthUser | null>`、`isActingAs`、`effectiveUserId`（`actingUser?.id ?? user?.id ?? ''`）。
  - `enterActingUser(userId: string)`：带标签页内简单缓存（相同 `userId` 不重复请求，但首次进入或强制刷新时校验），校验状态为 `ACTIVE`/`DISABLED` 后同时更新 `actingUser` 与 `setActingUserId(userId)`。
  - `clearActingUser()`：置空 `actingUser` 并调用 `setActingUserId(null)`。
  - `logout()` / `clearAuth()` 同步调用 `clearActingUser()`。
- **`frontend/src/stores/accounts.ts`**：
  - 将 `storageKey()` 与 `loadAccounts()` 中的 `auth.user?.id` 全部替换为 `auth.effectiveUserId`。
  - 当 `effectiveUserId` 切换时先重置 `accounts` 与 `activeAccountId`，再加载新主体账户列表，防止短时间误发旧账户 ID 请求。
- **`frontend/src/App.vue`**：
  - 将监听源由 `auth.user?.id` 改为 `auth.effectiveUserId`；变化时重置 `accountsStore`、`ledgerStore`、`watchlistStore`、`quotesStore` 并重新拉取当前有效用户的账户与行情流。
  - 桌面端与移动端导航均通过 `buildWorkspacePath` 生成链接，并使用 `stripActingPrefix(route.path)` 判定高亮和页面标题。
  - 当 `auth.isActingAs` 为真时，在主内容区上方（桌面端顶栏下方 / 移动端顶栏下方）展示醒目的代管横幅（目标用户名、邮箱、若为 `DISABLED` 附带「已禁用」标签、以及「返回我的账户」按钮）。
- **页面内部跳转适配**：
  - `frontend/src/pages/DashboardPage.vue`、`frontend/src/pages/SecurityDetailPage.vue`、`frontend/src/App.vue` 中所有跳转到 `/security/...` 或 `/dashboard` 的 `router.push` 统一改用 `buildWorkspacePath(...)`。
- **用户管理页入口（`frontend/src/pages/AdminUsersPage.vue`）**：
  - 操作列宽度调整为 `230`，对 `row.id !== auth.user?.id && (row.status === 'ACTIVE' || row.status === 'DISABLED')` 渲染 `<a :href="userWorkspaceHref(row.id)" target="_blank" rel="noopener noreferrer" class="enter-account-link">进入账户</a>`（原生新标签页链接，天然兼容左键、中键及无弹窗拦截）。
  - 更新顶部说明文案，准确表述“普通用户之间账本与配置完全隔离；管理员可进入已激活或已禁用用户的账户代为查看与管理”。

---

## 4. 关键权衡与风险控制

1. **为什么选 URL 路径 `/u/:userId/...` 而非 `?asUser=...` 或 Cookie 会话？**
   - 相比 Cookie 会话：Cookie 跨标签页共享，无法满足“同时打开多个用户标签页”的核心诉求。
   - 相比 Query 参数 `?asUser=...`：页面内 `SecurityDetailPage` / `DashboardPage` 频繁操作 `route.query`（`accountId`、`strategyId`、`trade=new`），Query 方式极易在某次 `router.replace({ query: ... })` 中丢失目标用户参数；路径前缀 `/u/:userId/...` 语义清晰、与查询参数完全正交，且配合 `buildWorkspacePath` 更难出错。
2. **为什么 SSE 使用 Query 参数 `actingUserId` 而普通 REST API 使用 Header `X-Acting-User-Id`？**
   - 浏览器原生 `EventSource` API 不支持自定义 HTTP Header，因此在 `/quotes/stream` 中允许 Query 回退，且前后端共用同一个 `resolve_acting_user` 鉴权函数，安全边界完全一致。
3. **同标签页切换用户时的瞬态竞态防护**
   - 管理员在代管页点击「返回我的账户」或「用户管理」时，`router.beforeEach` 在组件渲染前同步更新 `setActingUserId(...)`，并在 `App.vue` 监听 `auth.effectiveUserId` 立即 `reset()` 账户/账本/自选/行情 Store；各业务页面的 `watch(() => accountsStore.activeAccountId)` 只在新账户 ID 加载完成后发起请求，不会把用户 A 的 `accountId` 错发到管理员上下文中（即使偶发并发，后端 `resolve_account` 也会按有效用户严格校验）。
4. **回滚策略**
   - 本次改动不涉及数据库 Schema 迁移与存量数据修改；如需回滚，直接回退前后端代码即可完全恢复原状，无任何数据残留。
