import { ElMessage } from 'element-plus'
import {
  createRouter,
  createWebHistory,
  type LocationQuery,
  type RouteLocationNormalized,
} from 'vue-router'
import type { Currency } from '../api/types'
import AdminUsersPage from '../pages/AdminUsersPage.vue'
import AnalyticsPage from '../pages/AnalyticsPage.vue'
import DashboardPage from '../pages/DashboardPage.vue'
import LoginPage from '../pages/LoginPage.vue'
import SecurityDetailPage from '../pages/SecurityDetailPage.vue'
import TradesPage from '../pages/TradesPage.vue'
import { useAccountsStore } from '../stores/accounts'
import { useAuthStore } from '../stores/auth'
import {
  buildWorkspacePath,
  formatDocumentTitle,
  isWorkspaceBusinessPath,
  stripActingPrefix,
  stripWorkspacePrefixes,
} from '../utils/workspaceRoute'

/** 从查询参数中提取兼容旧版的 accountId，并返回剔除该键后的其余查询参数。 */
function stripLegacyAccountQuery(query: LocationQuery): {
  hadLegacyAccountId: boolean
  legacyAccountId: string
  cleanedQuery: LocationQuery
} {
  const raw = query.accountId
  const hadLegacyAccountId = Object.prototype.hasOwnProperty.call(query, 'accountId')
  let legacyAccountId = ''
  if (typeof raw === 'string') {
    legacyAccountId = raw.trim()
  } else if (Array.isArray(raw)) {
    const first = raw.find((item): item is string => typeof item === 'string' && item.trim().length > 0)
    legacyAccountId = first?.trim() ?? ''
  }
  if (!hadLegacyAccountId) {
    return { hadLegacyAccountId: false, legacyAccountId: '', cleanedQuery: query }
  }
  const cleanedQuery: LocationQuery = { ...query }
  delete cleanedQuery.accountId
  return { hadLegacyAccountId: true, legacyAccountId, cleanedQuery }
}

/** 裸路径访问个股详情页时按证券市场推断期望账户币种，避免默认账户币种不匹配。 */
function inferSecurityCurrency(to: RouteLocationNormalized, businessPath: string): Currency | null {
  if (!businessPath.startsWith('/security/')) return null
  const market = typeof to.params.market === 'string' ? to.params.market.trim().toUpperCase() : ''
  if (!market) return null
  return market === 'US' ? 'USD' : 'CNY'
}

/** 根据当前路由、代管用户与活跃账户名称同步浏览器标签页标题。 */
export function syncDocumentTitle(to: RouteLocationNormalized): void {
  if (typeof document === 'undefined') return
  const auth = useAuthStore()
  const accountsStore = useAccountsStore()
  const businessPath = stripWorkspacePrefixes(to.path)
  const baseTitle = String(to.meta.title ?? '交易账本')
  const actingUserLabel = auth.actingUser
    ? (auth.actingUser.displayName || auth.actingUser.email)
    : null
  document.title = formatDocumentTitle(baseTitle, {
    actingUserLabel,
    accountName: accountsStore.activeAccount?.name ?? null,
    includeAccount: !to.meta.public && isWorkspaceBusinessPath(businessPath),
  })
}

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/dashboard' },
    { path: '/login', component: LoginPage, meta: { public: true, title: '登录' } },
    { path: '/dashboard', component: DashboardPage, meta: { title: '总览' } },
    { path: '/security/:market/:symbol', component: SecurityDetailPage, meta: { title: '持仓详情' } },
    { path: '/trades', component: TradesPage, meta: { title: '交易流水' } },
    { path: '/analytics', component: AnalyticsPage, meta: { title: '复盘分析' } },
    {
      path: '/a/:accountId',
      redirect: (to) => ({
        path: `/a/${encodeURIComponent(String(to.params.accountId ?? ''))}/dashboard`,
        query: to.query,
        hash: to.hash,
      }),
      meta: { title: '总览' },
    },
    { path: '/a/:accountId/dashboard', component: DashboardPage, meta: { title: '总览' } },
    { path: '/a/:accountId/security/:market/:symbol', component: SecurityDetailPage, meta: { title: '持仓详情' } },
    { path: '/a/:accountId/trades', component: TradesPage, meta: { title: '交易流水' } },
    { path: '/a/:accountId/analytics', component: AnalyticsPage, meta: { title: '复盘分析' } },
    { path: '/admin/users', component: AdminUsersPage, meta: { requiresAdmin: true, title: '用户管理' } },
    {
      path: '/u/:userId',
      redirect: (to) => ({
        path: `/u/${encodeURIComponent(String(to.params.userId ?? ''))}/dashboard`,
        query: to.query,
        hash: to.hash,
      }),
      meta: { requiresAdmin: true, actingUserRoute: true, title: '总览' },
    },
    {
      path: '/u/:userId/dashboard',
      component: DashboardPage,
      meta: { requiresAdmin: true, actingUserRoute: true, title: '总览' },
    },
    {
      path: '/u/:userId/security/:market/:symbol',
      component: SecurityDetailPage,
      meta: { requiresAdmin: true, actingUserRoute: true, title: '持仓详情' },
    },
    {
      path: '/u/:userId/trades',
      component: TradesPage,
      meta: { requiresAdmin: true, actingUserRoute: true, title: '交易流水' },
    },
    {
      path: '/u/:userId/analytics',
      component: AnalyticsPage,
      meta: { requiresAdmin: true, actingUserRoute: true, title: '复盘分析' },
    },
    {
      path: '/u/:userId/a/:accountId',
      redirect: (to) => ({
        path: `/u/${encodeURIComponent(String(to.params.userId ?? ''))}/a/${encodeURIComponent(String(to.params.accountId ?? ''))}/dashboard`,
        query: to.query,
        hash: to.hash,
      }),
      meta: { requiresAdmin: true, actingUserRoute: true, title: '总览' },
    },
    {
      path: '/u/:userId/a/:accountId/dashboard',
      component: DashboardPage,
      meta: { requiresAdmin: true, actingUserRoute: true, title: '总览' },
    },
    {
      path: '/u/:userId/a/:accountId/security/:market/:symbol',
      component: SecurityDetailPage,
      meta: { requiresAdmin: true, actingUserRoute: true, title: '持仓详情' },
    },
    {
      path: '/u/:userId/a/:accountId/trades',
      component: TradesPage,
      meta: { requiresAdmin: true, actingUserRoute: true, title: '交易流水' },
    },
    {
      path: '/u/:userId/a/:accountId/analytics',
      component: AnalyticsPage,
      meta: { requiresAdmin: true, actingUserRoute: true, title: '复盘分析' },
    },
  ],
})

/** 在用户上下文就绪后解析并规范化工作台路由中的 /a/:accountId 路径前缀。 */
async function syncWorkspaceAccountRoute(to: RouteLocationNormalized) {
  const businessPath = stripWorkspacePrefixes(to.path)
  if (!isWorkspaceBusinessPath(businessPath)) {
    return true
  }

  const auth = useAuthStore()
  const accountsStore = useAccountsStore()
  const actingUserId = auth.actingUser?.id ?? null
  const pathAccountId = typeof to.params.accountId === 'string' ? to.params.accountId.trim() : ''
  const { hadLegacyAccountId, legacyAccountId, cleanedQuery } = stripLegacyAccountQuery(to.query)
  const requestedAccountId = pathAccountId || legacyAccountId
  const preferredCurrency = requestedAccountId ? null : inferSecurityCurrency(to, businessPath)

  try {
    await accountsStore.loadAccounts(false, {
      preferredAccountId: requestedAccountId || null,
      preferredCurrency,
      persistSelection: false,
    })
  } catch {
    return true
  }

  if (accountsStore.accounts.length === 0) {
    if (pathAccountId || hadLegacyAccountId) {
      return {
        path: buildWorkspacePath(businessPath, actingUserId, null),
        query: cleanedQuery,
        hash: to.hash,
        replace: true,
      }
    }
    return true
  }

  if (pathAccountId && accountsStore.hasAccount(pathAccountId)) {
    accountsStore.setActiveAccount(pathAccountId, { persist: false })
    if (hadLegacyAccountId) {
      return {
        path: to.path,
        query: cleanedQuery,
        hash: to.hash,
        replace: true,
      }
    }
    return true
  }

  if (!pathAccountId && legacyAccountId && accountsStore.hasAccount(legacyAccountId)) {
    accountsStore.setActiveAccount(legacyAccountId, { persist: false })
    return {
      path: buildWorkspacePath(businessPath, actingUserId, legacyAccountId),
      query: cleanedQuery,
      hash: to.hash,
      replace: true,
    }
  }

  if (
    preferredCurrency
    && !accountsStore.accounts.some((item) => item.currency === preferredCurrency)
  ) {
    if (pathAccountId || hadLegacyAccountId) {
      return {
        path: buildWorkspacePath(businessPath, actingUserId, null),
        query: cleanedQuery,
        hash: to.hash,
        replace: true,
      }
    }
    return true
  }

  const fallbackId = accountsStore.resolveDefaultAccountId(preferredCurrency)
  if (!fallbackId) {
    return true
  }
  accountsStore.setActiveAccount(fallbackId, { persist: true })
  return {
    path: buildWorkspacePath(businessPath, actingUserId, fallbackId),
    query: cleanedQuery,
    hash: to.hash,
    replace: true,
  }
}

/** 全局路由守卫：校验登录态、管理员权限，并按 URL 同步代管用户与资金账户上下文。 */
router.beforeEach(async (to) => {
  const auth = useAuthStore()
  if (!auth.initialized) {
    auth.setContextReady(false)
    await auth.init()
  }
  if (to.meta.public) {
    auth.clearActingUser()
    auth.setContextReady(true)
    if (auth.isAuthenticated && to.path === '/login') {
      return '/dashboard'
    }
    return true
  }
  if (!auth.isAuthenticated) {
    auth.clearActingUser()
    auth.setContextReady(true)
    return { path: '/login', query: { redirect: to.fullPath } }
  }
  if (to.meta.requiresAdmin && !auth.isAdmin) {
    auth.clearActingUser()
    auth.setContextReady(true)
    return '/dashboard'
  }

  const targetUserId = typeof to.params.userId === 'string' ? to.params.userId.trim() : ''
  if (targetUserId) {
    if (!auth.isAdmin) {
      auth.clearActingUser()
      auth.setContextReady(true)
      return '/dashboard'
    }
    if (targetUserId === auth.user?.id) {
      auth.clearActingUser()
      auth.setContextReady(true)
      return {
        path: stripActingPrefix(to.path),
        query: to.query,
        hash: to.hash,
        replace: true,
      }
    }
    if (auth.actingUser?.id !== targetUserId) {
      auth.setContextReady(false)
    }
    try {
      await auth.enterActingUser(targetUserId)
      auth.setContextReady(true)
      return await syncWorkspaceAccountRoute(to)
    } catch (error) {
      auth.clearActingUser()
      auth.setContextReady(true)
      ElMessage.error(error instanceof Error ? error.message : '无法进入目标用户账户')
      return '/admin/users'
    }
  }

  auth.clearActingUser()
  auth.setContextReady(true)
  return await syncWorkspaceAccountRoute(to)
})

/** 路由切换完成后同步浏览器标签页标题，附带代管用户与当前账户标识便于多标签区分。 */
router.afterEach((to) => {
  syncDocumentTitle(to)
})
