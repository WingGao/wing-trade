# 实施计划（Implement）

## 执行步骤清单

### Step 1：扩展路由路径与标题工具
- 修改 [frontend/src/utils/workspaceRoute.ts](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/utils/workspaceRoute.ts)：
  - 新增 `parseWorkspacePath`、`stripWorkspacePrefixes`、`formatDocumentTitle`；
  - 扩展 `buildWorkspacePath(path, actingUserId?, accountId?)` 同时支持 `/u/:userId` 与 `/a/:accountId` 组合；
  - 保持 `stripActingPrefix` 与 `isWorkspaceBusinessPath` 兼容。
- 扩展 [frontend/e2e/workspace_route.unit.spec.ts](file:///media/wing/Bt/WingProjs/wing-trade/frontend/e2e/workspace_route.unit.spec.ts)，补充路径解析、拼接、代管叠加及标题格式化单元测试。

### Step 2：升级账户 Store 支持 URL 优先解析与单飞防竞态
- 修改 [frontend/src/stores/accounts.ts](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/stores/accounts.ts)：
  - 为 `loadAccounts` 增加单飞去重（按 `effectiveUserId`）及可选参数 `{ preferredAccountId, preferredCurrency, persistSelection }`；
  - 新增 `resolveDefaultAccountId(preferredCurrency?)`；
  - 扩展 `setActiveAccount(accountId, { persist? })` 支持被动路由同步不覆写 `localStorage`。

### Step 3：扩展路由表、全局守卫与标签页标题同步
- 修改 [frontend/src/router/index.ts](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/router/index.ts)：
  - 注册 `/a/:accountId/...` 与 `/u/:userId/a/:accountId/...` 路由（含 `/a/:accountId` 与 `/u/:userId/a/:accountId` 重定向），保留旧裸路由作为自动规范化入口；
  - 在 `router.beforeEach` 中于用户上下文就绪后统一完成账户加载、路径 `:accountId` / 旧 query `accountId` 校验、裸路径按币种/默认回退及 `replace` 规范化；
  - 导出 `syncDocumentTitle(route)` 并在 `router.afterEach` 调用，实现工作台标签页标题附带当前账户名（及代管用户名）。

### Step 4：更新全局壳层与各业务页面导航联动
- 修改 [frontend/src/App.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/App.vue)：
  - `normalizedPath` 使用 `stripWorkspacePrefixes`；`workspacePath` 携带 `accountsStore.activeAccountId`；
  - `handleAccountChange` 同步更新 URL 路径（详情页跳转目标账户首个持仓或回总览均使用 `/a/:accountId/...`）；
  - 监听 `CreateAccountDialog` 的 `@created` 事件同步切换至新账户路径；
  - 监听账户名/代管用户/路由变化调用 `syncDocumentTitle`；
  - 协调 `watch(effectiveUserId)` 与路由守卫的 `loadAccounts` 调用避免无意义重载。
- 修改 [frontend/src/pages/DashboardPage.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/pages/DashboardPage.vue)：
  - `openPosition` 使用 `/a/:accountId/security/:market/:symbol`（移除 query 中 `accountId`）；
  - `createAccountForCurrency` 成功后同步导航至新账户路径。
- 修改 [frontend/src/pages/SecurityDetailPage.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/pages/SecurityDetailPage.vue) 与 [frontend/src/components/SecurityDetailPanel.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/components/SecurityDetailPanel.vue)：
  - 优先从 `route.params.accountId` 读取账户 ID；
  - `switchPosition` 使用 `/a/:accountId/security/...`；
  - 面板内切换同币种账户时同步更新 URL 路径。
- 检查 [frontend/src/pages/TradesPage.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/pages/TradesPage.vue) 与 [frontend/src/pages/AnalyticsPage.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/pages/AnalyticsPage.vue) 首次挂载加载顺序，确保不出现旧账户闪烁请求。

### Step 5：补充与更新测试并全量验证
- 更新 [frontend/e2e/trade_edit_refresh.spec.ts](file:///media/wing/Bt/WingProjs/wing-trade/frontend/e2e/trade_edit_refresh.spec.ts) 中的详情页 URL 断言。
- 新增 E2E 测试 `frontend/e2e/url_account_path.spec.ts`，覆盖：
  1. 裸路径 `/dashboard` 自动补全 `/a/:accountId/dashboard` 及 `#hash` 保留；
  2. 旧 `/security/SH/600519?accountId=...&strategyId=...` 自动迁移为 `/a/.../security/SH/600519?strategyId=...`；
  3. 双页面并发分别打开 `/a/acc-a/dashboard` 与 `/a/acc-b/dashboard`，各自刷新和切换总览/流水/复盘互不干扰；
  4. 顶栏切换账户更新 URL 并支持浏览器后退/前进；
  5. 非法 `accountId` 回退到默认有效账户并修正 URL；
  6. 管理员代管视角 `/u/:userId/a/:accountId/...` 及退出代管；
  7. 浏览器标签页标题附带当前账户名且重命名后同步更新。

## 验证命令

```bash
cd frontend && npm run type-check
cd frontend && npm run build
cd frontend && npx playwright test e2e/workspace_route.unit.spec.ts e2e/url_account_path.spec.ts e2e/trade_edit_refresh.spec.ts e2e/active_positions_last_sell.spec.ts e2e/settled_trade_details.spec.ts e2e/mobile_layout.spec.ts
```

## Review Gate & 回滚点

- 完成 Step 1–5 并执行全部验证命令后，运行 `trellis-check` 规范检查。
- 本次无后端/数据库变更，如需回滚可安全回退前端相关文件改动。
