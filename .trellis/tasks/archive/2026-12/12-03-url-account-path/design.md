# URL 路径携带账户信息技术设计（Design）

## 1. 设计目标与边界

- **作用范围**：前端路由（Vue Router）、路径工具函数、账户状态 Store（Pinia）、顶栏与各工作台页面导航交互、浏览器标题同步及前端测试。
- **后端兼容**：[main.py](file:///media/wing/Bt/WingProjs/wing-trade/backend/app/main.py#L78) 已实现非 API 路径回退至 `index.html`，天然支持 `/a/:accountId/...` 与 `/u/:userId/a/:accountId/...` 的直接访问与刷新，无需后端改动。

## 2. 路径工具契约（`frontend/src/utils/workspaceRoute.ts`）

将现有仅处理 `/u/:userId` 的工具扩展为统一处理“代管前缀 + 账户前缀”的纯函数集合：

```typescript
/** 解析后的工作台路径结构。 */
export interface ParsedWorkspacePath {
  actingUserId: string | null
  accountId: string | null
  businessPath: string
}
```

核心函数契约：
1. `isWorkspaceBusinessPath(path: string): boolean`
   - 判断规范业务路径是否属于 `/dashboard`、`/trades`、`/analytics`、`/security/`。
2. `parseWorkspacePath(path: string): ParsedWorkspacePath`
   - 按顺序解析可选 `/u/:userId` 与可选 `/a/:accountId`，提取并 `decodeURIComponent`（容错解码），剩余部分为空时默认为 `/dashboard`。
   - 非工作台路径（如 `/admin/users`、`/login`）返回 `{ actingUserId: null, accountId: null, businessPath: path || '/' }`。
3. `stripActingPrefix(path: string): string`（保持向后兼容）
   - 仅剥离 `/u/:userId`，用于保留既有单测与语义兼容；新增 `stripWorkspacePrefixes(path: string): string` 同时剥离 `/u/:userId` 与 `/a/:accountId` 返回规范业务路径（用于导航高亮、页面标题与路由判定）。
4. `buildWorkspacePath(path: string, actingUserId?: string | null, accountId?: string | null): string`
   - 保持第 3 参数可选以兼容现有调用；先用 `stripWorkspacePrefixes(path)` 得到规范业务路径，非业务路径原样返回；业务路径按顺序拼接可选 `/u/${encodeURIComponent(userId)}` 与可选 `/a/${encodeURIComponent(accountId)}` 及业务路径。
5. `formatDocumentTitle(baseTitle: string, options?: { actingUserLabel?: string | null; accountName?: string | null; includeAccount?: boolean }): string`
   - 统一生成浏览器标签页标题，方便单元测试与多处复用：
     - 有 `actingUserLabel` 且有 `accountName`（`includeAccount` 为真）：`[${actingUserLabel} · ${accountName}] ${baseTitle} - 交易账本`
     - 仅有 `actingUserLabel`：`[${actingUserLabel}] ${baseTitle} - 交易账本`
     - 仅有 `accountName`（`includeAccount` 为真）：`[${accountName}] ${baseTitle} - 交易账本`
     - 其余：`${baseTitle} - 交易账本`

## 3. 路由表设计（`frontend/src/router/index.ts`）

采用显式声明保持路由匹配直观、类型安全与 `meta` 清晰：

1. 公共与管理路由：
   - `/` -> `redirect: '/dashboard'`
   - `/login` (`meta.public: true`)
   - `/admin/users` (`meta.requiresAdmin: true`)
2. 本人视角规范路由（含 `/a/:accountId`）：
   - `/a/:accountId` -> `redirect` 到 `/a/${encodeURIComponent(accountId)}/dashboard`
   - `/a/:accountId/dashboard` -> `DashboardPage`
   - `/a/:accountId/trades` -> `TradesPage`
   - `/a/:accountId/analytics` -> `AnalyticsPage`
   - `/a/:accountId/security/:market/:symbol` -> `SecurityDetailPage`
3. 本人视角兼容裸路由（由全局守卫补全 `/a/:accountId`）：
   - `/dashboard`、`DashboardPage`
   - `/trades`、`TradesPage`
   - `/analytics`、`AnalyticsPage`
   - `/security/:market/:symbol`、`SecurityDetailPage`
4. 管理员代管视角规范路由（含 `/u/:userId/a/:accountId`）：
   - `/u/:userId/a/:accountId` -> `redirect` 到 `/u/${userId}/a/${accountId}/dashboard`
   - `/u/:userId/a/:accountId/dashboard`
   - `/u/:userId/a/:accountId/trades`
   - `/u/:userId/a/:accountId/analytics`
   - `/u/:userId/a/:accountId/security/:market/:symbol`
5. 管理员代管视角兼容裸路由：
   - `/u/:userId` -> `redirect` 到 `/u/${userId}/dashboard`
   - `/u/:userId/dashboard`、`/u/:userId/trades`、`/u/:userId/analytics`、`/u/:userId/security/:market/:symbol`

## 4. 账户 Store 演进（`frontend/src/stores/accounts.ts`）

### 4.1 单飞并发保护（Single-Flight）
当前 `App.vue`、各页面及路由守卫都可能调用 `loadAccounts`。增加模块内 `inFlightPromise` 与 `inFlightUserId`：
- 当同一 `effectiveUserId` 且非强制刷新时，复用进行中的请求，避免重复发 `/accounts` 或竞态覆盖状态。

### 4.2 账户解析与持久化策略
- 新增 `resolveDefaultAccountId(preferredCurrency?: Currency): string`：
  1. 若传入 `preferredCurrency`（如裸路径进入 `/security/US/AAPL` 时的 `'USD'`）：
     - 若 `activeAccountId` 有效且币种匹配 -> 用它；
     - 否则若 `localStorage` 中记录的账户有效且币种匹配 -> 用它；
     - 否则取第一个币种匹配的账户；
     - 若该币种暂无账户，再回退到常规默认账户逻辑。
  2. 常规默认账户逻辑：
     - 若当前内存 `activeAccountId` 有效 -> 用它；
     - 否则若 `localStorage` 中记录的账户有效 -> 用它；
     - 否则取第一个 `CNY` 账户 -> 否则取第一个账户 -> 无账户返回 `''`。
- 扩展 `setActiveAccount(accountId: string, options?: { persist?: boolean }): boolean`：
  - 校验 `accountId` 存在于 `accounts.value` 中。
  - 默认 `persist = true`（用户显式切换账户、创建账户、裸路径回退选中时持久化到 `localStorage`）。
  - 路由守卫同步已带 `:accountId` 的 URL 时传 `{ persist: false }`，避免刷新旧标签页覆盖用户最近主动选择的默认账户。
- `loadAccounts(force = false, options?: { preferredAccountId?: string; preferredCurrency?: Currency; persistSelection?: boolean })`：
  - 加载账户列表后，若提供有效 `preferredAccountId` 则优先选中该账户，否则走 `resolveDefaultAccountId(preferredCurrency)`。

## 5. 全局路由守卫数据流（`router.beforeEach`）

执行顺序严格串行，消除页面首屏闪屏与竞态：

```
导航开始 (to)
  ├─ 1. auth.init() 登录态与管理员权限校验
  ├─ 2. 代管前缀 /u/:userId 解析与 auth.enterActingUser / clearActingUser
  ├─ 3. 若当前为管理员本人访问 /u/<self>/... -> replace 剥离 /u/<self>（保留 /a/:accountId 与 query/hash）
  ├─ 4. 判断 stripWorkspacePrefixes(to.path) 是否为工作台业务路径：
  │     ├─ 否（如 /login, /admin/users）-> 放行
  │     └─ 是 ->
  │           a. 提取 pathAccountId = params.accountId，legacyQueryAccountId = query.accountId
  │           b. 提取 expectedCurrency（仅当无显式 accountId 且是 /security/:market/:symbol 时推断）
  │           c. await accountsStore.loadAccounts(false, { preferredAccountId: pathAccountId || legacyQueryAccountId, preferredCurrency: expectedCurrency, persistSelection: false })
  │           d. 若 accounts.length === 0：
  │                - 若存在 pathAccountId 或 legacyQueryAccountId -> replace 清理为裸路径
  │                - 否则放行
  │           e. 若 accounts.length > 0：
  │                - 若 pathAccountId 有效：
  │                    * accountsStore.setActiveAccount(pathAccountId, { persist: false })
  │                    * 若 query 中残留冗余 accountId -> replace 去除 query.accountId
  │                    * 否则放行
  │                - 否则若 legacyQueryAccountId 有效：
  │                    * accountsStore.setActiveAccount(legacyQueryAccountId, { persist: false })
  │                    * replace 至 buildWorkspacePath(businessPath, actingUserId, legacyQueryAccountId) 并移除 query.accountId（保留其余 query 与 hash）
  │                - 否则（缺失或非法 accountId）：
  │                    * fallbackId = accountsStore.resolveDefaultAccountId(expectedCurrency)
  │                    * accountsStore.setActiveAccount(fallbackId, { persist: true })
  │                    * replace 至 buildWorkspacePath(businessPath, actingUserId, fallbackId) 并移除 query.accountId（保留其余 query 与 hash）
```

> **异常兜底**：如果 `accountsStore.loadAccounts()` 在守卫中因网络/服务端异常抛错（例如 500），捕获异常不阻塞导航导致白屏，直接放行并由页面自身展示错误提示。

## 6. 组件与页面联动细节

1. **[App.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/App.vue)**：
   - `normalizedPath` 改为使用 `stripWorkspacePrefixes(route.path)`。
   - `workspacePath(path)` 改为 `buildWorkspacePath(path, auth.actingUser?.id, accountsStore.activeAccountId)`。
   - 桌面端 `<el-menu :default-active="desktopMenuActive">`：当处于 `/security/...` 时仍可保持原逻辑或高亮总览，常规 `/dashboard`、`/trades`、`/analytics` 与 `workspacePath(...)` 精确一致。
   - `handleAccountChange(accountId)`：
     - 先 `accountsStore.setActiveAccount(accountId, { persist: true })`。
     - 若在 `/security/...`：复用现有拉取首个活动持仓逻辑，有持仓跳 `buildWorkspacePath('/security/${first.market}/${first.symbol}', auth.actingUser?.id, accountId)` + `{ strategyId: first.strategyId }`（不带 `accountId` query）；无持仓跳 `buildWorkspacePath('/dashboard', auth.actingUser?.id, accountId)`。
     - 若在其他工作台业务路径（`/dashboard`、`/trades`、`/analytics`）：`router.push({ path: buildWorkspacePath(normalizedPath.value, auth.actingUser?.id, accountId), query: route.query, hash: normalizedPath.value === '/dashboard' ? '' : route.hash })`。
     - 若在非工作台路径（`/admin/users`）：仅切换 Store，不跳转。
   - `<CreateAccountDialog @created="handleAccountCreated">`：创建成功后若当前在工作台业务路径，自动 `router.push` 到新账户路径（若在 `/security/...` 则回到新账户 `/dashboard`）。
   - 监听 `[() => route.fullPath, () => accountsStore.activeAccount?.name, () => auth.actingUser?.displayName, () => auth.actingUser?.email]` 调用共享 `syncDocumentTitle(route)`，保证重命名账户或账户异步加载后标签页标题即时更新。
   - `watch(effectiveUserId)`：账户加载已主要由路由守卫触发，保留 `quotesStore.connect()` 与切换用户时的 `resetWorkspaceStores()`，且 `loadAccounts(false)` 不强制清空刚刚由路由守卫加载的同用户账户。

2. **[DashboardPage.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/pages/DashboardPage.vue)**：
   - `openPosition`：跳转 `buildWorkspacePath('/security/${market}/${symbol}', auth.actingUser?.id, account)`，query 仅保留 `strategyId`（不再传 `accountId` query）。
   - `createAccountForCurrency`：创建成功后 `router.push` 到新账户 `/dashboard` 路径。

3. **[SecurityDetailPage.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/pages/SecurityDetailPage.vue)**：
   - `requestedAccountId`：优先读取 `route.params.accountId`（字符串非空），回退 `route.query.accountId`。
   - `switchPosition`：跳转 `buildWorkspacePath('/security/${position.market}/${position.symbol}', auth.actingUser?.id, targetAccountId)`，query 仅保留 `strategyId`。
   - `handlePanelAccountChange(nextAccountId)`：更新 `currentAccountId` 与活动仓位快照，并在 `nextAccountId !== requestedAccountId.value` 时同步更新 URL 路径至 `buildWorkspacePath('/security/${routeMarket.value}/${routeSymbol.value}', auth.actingUser?.id, nextAccountId)`（保留 `strategyId`）。
   - 需区分面板内“自动初始化选中账户”与“用户手动切换下拉框”：自动初始化已在路由守卫完成对齐，手动切换时调用 `router.push` 以支持浏览器后退。

4. **[SecurityDetailPanel.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/components/SecurityDetailPanel.vue)**：
   - 在非 embedded 模式下，当用户通过面板内下拉框切换 `accountId` 时通知父页面 `emit('account-change', nextAccountId)` 并持久化 `accountsStore.setActiveAccount(nextAccountId, { persist: true })`；加载面板时对齐外部 `props.accountId` 则避免重复 `push` 历史记录。

5. **[TradesPage.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/pages/TradesPage.vue)** & **[AnalyticsPage.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/pages/AnalyticsPage.vue)**：
   - 依赖 `accountsStore.activeAccountId`（已由 `router.beforeEach` 在挂载前同步），验证首次加载不重复/不发错账户请求。

## 7. 兼容性与回滚策略

- **向后兼容**：所有旧裸路径（`/dashboard`、`/trades`、`/analytics`、`/security/:m/:s`）与旧查询参数（`?accountId=...`）均自动 `replace` 规范化，旧书签和历史通知链接零破坏。
- **E2E 测试兼容**：核查现有 Playwright 用例，[trade_edit_refresh.spec.ts](file:///media/wing/Bt/WingProjs/wing-trade/frontend/e2e/trade_edit_refresh.spec.ts#L193) 对旧 `accountId=` query 的断言同步更新为路径断言；确认 [active_positions_last_sell.spec.ts](file:///media/wing/Bt/WingProjs/wing-trade/frontend/e2e/active_positions_last_sell.spec.ts) 和 [settled_trade_details.spec.ts](file:///media/wing/Bt/WingProjs/wing-trade/frontend/e2e/settled_trade_details.spec.ts) 全量通过。
- **回滚方式**：本次改动集中于前端路由与状态层，无数据库迁移、无后端接口变更，单次 `git revert` 即可完整回滚。
