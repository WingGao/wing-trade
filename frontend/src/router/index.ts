import { ElMessage } from 'element-plus'
import { createRouter, createWebHistory } from 'vue-router'
import AdminUsersPage from '../pages/AdminUsersPage.vue'
import AnalyticsPage from '../pages/AnalyticsPage.vue'
import DashboardPage from '../pages/DashboardPage.vue'
import LoginPage from '../pages/LoginPage.vue'
import SecurityDetailPage from '../pages/SecurityDetailPage.vue'
import TradesPage from '../pages/TradesPage.vue'
import { useAuthStore } from '../stores/auth'
import { stripActingPrefix } from '../utils/workspaceRoute'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/dashboard' },
    { path: '/login', component: LoginPage, meta: { public: true, title: '登录' } },
    { path: '/dashboard', component: DashboardPage, meta: { title: '总览' } },
    { path: '/security/:market/:symbol', component: SecurityDetailPage, meta: { title: '持仓详情' } },
    { path: '/trades', component: TradesPage, meta: { title: '交易流水' } },
    { path: '/analytics', component: AnalyticsPage, meta: { title: '复盘分析' } },
    { path: '/admin/users', component: AdminUsersPage, meta: { requiresAdmin: true, title: '用户管理' } },
    {
      path: '/u/:userId',
      redirect: (to) => `/u/${encodeURIComponent(String(to.params.userId ?? ''))}/dashboard`,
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
  ],
})

/** 全局路由守卫：校验登录态、管理员权限，并按 URL 同步当前标签页的代管用户上下文。 */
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
      return true
    } catch (error) {
      auth.clearActingUser()
      auth.setContextReady(true)
      ElMessage.error(error instanceof Error ? error.message : '无法进入目标用户账户')
      return '/admin/users'
    }
  }

  auth.clearActingUser()
  auth.setContextReady(true)
  return true
})

/** 路由切换完成后同步浏览器标签页标题，代管视角附带目标用户标识便于多标签区分。 */
router.afterEach((to) => {
  if (typeof document === 'undefined') return
  const auth = useAuthStore()
  const baseTitle = String(to.meta.title ?? '交易账本')
  if (auth.actingUser) {
    const label = auth.actingUser.displayName || auth.actingUser.email
    document.title = `[${label}] ${baseTitle} - 交易账本`
    return
  }
  document.title = `${baseTitle} - 交易账本`
})
