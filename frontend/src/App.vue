<template>
  <router-view v-if="isPublicRoute" />
  <div v-else-if="isMobile" class="m-shell">
    <header class="m-topbar">
      <div class="m-topbar-left">
        <span class="m-brand-mark">翼</span>
        <h1 class="m-topbar-title">{{ pageTitle }}</h1>
      </div>
      <div v-if="auth.user" class="m-topbar-user">
        <el-select
          v-if="accountsStore.accounts.length"
          :model-value="accountsStore.activeAccountId"
          size="small"
          class="m-account-switcher"
          placeholder="账户"
          @update:model-value="handleAccountChange"
        >
          <el-option
            v-for="account in accountsStore.accounts"
            :key="account.id"
            :label="`${account.name} (${account.currency})`"
            :value="account.id"
          />
        </el-select>
        <button
          v-if="accountsStore.activeAccount"
          type="button"
          class="m-add-account-btn"
          title="编辑当前账户与费率"
          @click="openEditAccount"
        >
          费
        </button>
        <button type="button" class="m-add-account-btn" title="新建账户" @click="openCreateAccount">+</button>
        <button
          type="button"
          class="m-grayscale-btn"
          :class="{ 'is-active': preferencesStore.grayscaleMode }"
          :aria-pressed="preferencesStore.grayscaleMode"
          :title="preferencesStore.grayscaleMode ? '切换回彩色模式' : '切换为黑白模式'"
          @click="preferencesStore.toggleGrayscaleMode"
        >
          黑白
        </button>
        <button type="button" class="m-logout-btn" :disabled="loggingOut" @click="handleLogout">
          {{ loggingOut ? '退出中' : '退出' }}
        </button>
      </div>
    </header>
    <div v-if="auth.actingUser" class="m-acting-banner" role="status">
      <div class="m-acting-info">
        <span class="m-acting-badge">代管</span>
        <span class="m-acting-name">{{ actingUserLabel }}</span>
        <span v-if="auth.actingUser.status === 'DISABLED'" class="m-acting-disabled">已禁用</span>
      </div>
      <button type="button" class="m-acting-exit" @click="exitActingMode">返回自己</button>
    </div>
    <main class="m-main"><router-view :key="auth.effectiveUserId" /></main>
    <nav class="m-tabbar" aria-label="移动端主导航">
      <router-link :to="workspacePath('/dashboard')" class="m-tab-item" :class="{ 'is-active': isNavActive('/dashboard') }">
        <span>总览</span>
        <span class="m-tab-sub">持仓</span>
      </router-link>
      <router-link :to="workspacePath('/trades')" class="m-tab-item" :class="{ 'is-active': isNavActive('/trades') }">
        <span>流水</span>
        <span class="m-tab-sub">记录</span>
      </router-link>
      <router-link :to="workspacePath('/analytics')" class="m-tab-item" :class="{ 'is-active': isNavActive('/analytics') }">
        <span>复盘</span>
        <span class="m-tab-sub">周期</span>
      </router-link>
    </nav>
  </div>
  <el-container v-else class="shell">
    <el-aside width="220px" class="sidebar">
      <div class="brand">
        <span class="brand-mark">翼</span>
        <div><strong>交易账本</strong><small>Portfolio Journal</small></div>
      </div>
      <el-menu :default-active="route.path" router class="nav" background-color="transparent" text-color="#a7b1c2" active-text-color="#fff">
        <el-menu-item :index="workspacePath('/dashboard')">总览 Dashboard</el-menu-item>
        <el-menu-item :index="workspacePath('/trades')">交易流水 Trades</el-menu-item>
        <el-menu-item :index="workspacePath('/analytics')">复盘分析 Analytics</el-menu-item>
        <el-menu-item v-if="auth.isAdmin" index="/admin/users">用户管理 Users</el-menu-item>
      </el-menu>
      <div class="sidebar-foot">账本优先 · 行情仅作参考</div>
    </el-aside>
    <el-container>
      <el-header class="topbar">
        <div>
          <span class="eyebrow">自托管投资工作台</span>
          <h1>{{ normalizedPath === '/dashboard' ? '总览' : '交易账本' }}</h1>
        </div>
        <div class="topbar-user" v-if="auth.user">
          <div class="topbar-account">
            <el-select
              v-if="accountsStore.accounts.length"
              :model-value="accountsStore.activeAccountId"
              size="small"
              style="width: 196px"
              placeholder="选择资金账户"
              @update:model-value="handleAccountChange"
            >
              <el-option
                v-for="account in accountsStore.accounts"
                :key="account.id"
                :label="`${account.name} (${account.currency})`"
                :value="account.id"
              />
            </el-select>
            <el-button
              v-if="accountsStore.activeAccount"
              size="small"
              plain
              title="编辑当前账户与费率"
              @click="openEditAccount"
            >
              费率设置
            </el-button>
            <el-button size="small" plain @click="openCreateAccount">+ 新建账户</el-button>
          </div>
          <el-button
            size="small"
            :type="preferencesStore.grayscaleMode ? 'info' : 'default'"
            :plain="!preferencesStore.grayscaleMode"
            :aria-pressed="preferencesStore.grayscaleMode"
            :title="preferencesStore.grayscaleMode ? '切换回彩色模式' : '切换为黑白模式'"
            @click="preferencesStore.toggleGrayscaleMode"
          >
            {{ preferencesStore.grayscaleMode ? '黑白中' : '黑白' }}
          </el-button>
          <div class="user-meta">
            <span class="user-email">{{ auth.user.displayName || auth.user.email }}</span>
            <el-tag :type="auth.isAdmin ? 'danger' : 'success'" size="small" effect="dark">
              {{ auth.isAdmin ? '管理员' : '普通用户' }}
            </el-tag>
          </div>
          <el-button size="small" plain :loading="loggingOut" @click="handleLogout">退出登录</el-button>
        </div>
      </el-header>
      <div v-if="auth.actingUser" class="acting-banner" role="status">
        <div class="acting-banner-left">
          <el-tag type="warning" effect="dark" size="small">管理员代管视角</el-tag>
          <span>
            正在查看并操作：<strong>{{ actingUserLabel }}</strong>（{{ auth.actingUser.email }}）
          </span>
          <el-tag v-if="auth.actingUser.status === 'DISABLED'" type="danger" size="small">已禁用</el-tag>
        </div>
        <el-button size="small" type="warning" plain @click="exitActingMode">返回我的账户</el-button>
      </div>
      <el-main class="main"><router-view :key="auth.effectiveUserId" /></el-main>
    </el-container>
  </el-container>
  <transition name="global-refresh-fade">
    <div
      v-if="isGlobalRefreshing"
      class="global-refresh-indicator"
      :class="{ 'is-mobile': isMobile }"
      role="status"
      aria-live="polite"
    >
      <span class="global-refresh-spinner" aria-hidden="true" />
      <span>数据刷新中</span>
    </div>
  </transition>
  <CreateAccountDialog v-if="auth.user" v-model="createAccountVisible" :default-currency="createDefaultCurrency" />
  <EditAccountDialog v-if="auth.user" v-model="editAccountVisible" :account="accountsStore.activeAccount" />
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { setUnauthorizedHandler } from './api/client'
import type { Currency, DashboardPosition } from './api/types'
import CreateAccountDialog from './components/CreateAccountDialog.vue'
import EditAccountDialog from './components/EditAccountDialog.vue'
import { useAccountsStore } from './stores/accounts'
import { useAuthStore } from './stores/auth'
import { useLedgerStore } from './stores/ledger'
import { usePreferencesStore } from './stores/preferences'
import { useQuotesStore } from './stores/quotes'
import { useWatchlistStore } from './stores/watchlist'
import { useViewport } from './utils/viewport'
import { buildWorkspacePath, stripActingPrefix } from './utils/workspaceRoute'

const auth = useAuthStore()
const accountsStore = useAccountsStore()
const ledgerStore = useLedgerStore()
const preferencesStore = usePreferencesStore()
const quotesStore = useQuotesStore()
const watchlistStore = useWatchlistStore()
const route = useRoute()
const router = useRouter()
const { isMobile } = useViewport()
const loggingOut = ref(false)
const createAccountVisible = ref(false)
const editAccountVisible = ref(false)
const createDefaultCurrency = ref<Currency>('USD')
let accountSwitchSequence = 0

const isPublicRoute = computed(() => Boolean(route.meta.public))
/** 剥离代管前缀后的规范业务路径。 */
const normalizedPath = computed(() => stripActingPrefix(route.path))
/** 计算当前页面标题，供移动端极简顶栏展示。 */
const pageTitle = computed(() => (normalizedPath.value === '/dashboard' ? '总览' : String(route.meta.title ?? '交易账本')))
/** 当前正在代管的目标用户展示名。 */
const actingUserLabel = computed(() => auth.actingUser?.displayName || auth.actingUser?.email || '')
/** 判断全局账务或关注列表快照是否正在刷新，用于展示非阻塞刷新提示。 */
const isGlobalRefreshing = computed(() => Boolean(auth.user) && !isPublicRoute.value && (ledgerStore.loading || watchlistStore.loading))

/** 构造在当前代管上下文下保留 /u/:userId 前缀的业务导航路径。 */
function workspacePath(path: string): string {
  return buildWorkspacePath(path, auth.actingUser?.id)
}

/** 判断底部导航项是否处于当前激活路由。 */
function isNavActive(path: string): boolean {
  if (path === '/dashboard') return normalizedPath.value === '/dashboard' || normalizedPath.value.startsWith('/security/')
  return normalizedPath.value === path
}

/** 从管理员代管视角一键返回管理员自己的总览页。 */
async function exitActingMode(): Promise<void> {
  await router.push('/dashboard')
}

/** 按当前涨幅降序挑出目标账户的第一个有效活动持仓，与详情页活动仓位列表排序一致。 */
function pickFirstActivePosition(positions: DashboardPosition[]): DashboardPosition | null {
  const sorted = [...positions]
    .filter((position) => Boolean(position.market && position.symbol))
    .sort((left, right) => {
      const leftVal = Number(left.quote?.changePct)
      const rightVal = Number(right.quote?.changePct)
      const leftValid = Number.isFinite(leftVal)
      const rightValid = Number.isFinite(rightVal)
      if (!leftValid && !rightValid) return 0
      if (!leftValid) return 1
      if (!rightValid) return -1
      return rightVal - leftVal
    })
  return sorted[0] ?? null
}

/** 切换全局资金账户；若当前停留在个股详情页，则跳转到目标账户的第一个持仓详情（无持仓时回到总览）。 */
async function handleAccountChange(accountId: string): Promise<void> {
  accountsStore.setActiveAccount(accountId)
  if (!normalizedPath.value.startsWith('/security/')) return
  const requestId = ++accountSwitchSequence
  const snapshot = await ledgerStore.loadDashboard({
    accountId,
    includeClosed: preferencesStore.includeClosed,
    mode: 'cache',
  })
  if (requestId !== accountSwitchSequence || !normalizedPath.value.startsWith('/security/')) return
  const first = snapshot ? pickFirstActivePosition(snapshot.positions) : null
  if (first?.market && first?.symbol) {
    await router.push({
      path: workspacePath(`/security/${first.market}/${first.symbol}`),
      query: {
        accountId,
        strategyId: first.strategyId,
      },
    })
    return
  }
  await router.push(workspacePath('/dashboard'))
}

/** 打开新建资金账户弹窗，若当前尚无美元账户则默认推荐 USD。 */
function openCreateAccount(): void {
  const hasUsd = accountsStore.accounts.some((item) => item.currency === 'USD')
  createDefaultCurrency.value = hasUsd ? 'CNY' : 'USD'
  createAccountVisible.value = true
}

/** 打开当前活跃资金账户的编辑与费率设置弹窗。 */
function openEditAccount(): void {
  if (!accountsStore.activeAccount) return
  editAccountVisible.value = true
}

/** 清空当前工作台用户级前端缓存与 SSE 连接。 */
function resetWorkspaceStores(): void {
  quotesStore.reset()
  accountsStore.reset()
  ledgerStore.reset()
  watchlistStore.clear()
}

/** 处理主动退出登录并返回登录页。 */
async function handleLogout(): Promise<void> {
  loggingOut.value = true
  try {
    await auth.logout()
    resetWorkspaceStores()
    await router.replace('/login')
  } finally {
    loggingOut.value = false
  }
}

watch(
  () => (auth.contextReady ? auth.effectiveUserId : ''),
  (effectiveUserId, previousEffectiveUserId) => {
    if (effectiveUserId) {
      if (previousEffectiveUserId && previousEffectiveUserId !== effectiveUserId) {
        resetWorkspaceStores()
      }
      void accountsStore.loadAccounts(true)
      quotesStore.connect()
    } else if (!auth.user) {
      resetWorkspaceStores()
    }
  },
  { immediate: true },
)

onMounted(() => {
  setUnauthorizedHandler(() => {
    auth.clearAuth()
    resetWorkspaceStores()
    if (router.currentRoute.value.path !== '/login') {
      void router.replace({ path: '/login', query: { redirect: router.currentRoute.value.fullPath } })
    }
  })
})

onBeforeUnmount(() => {
  quotesStore.disconnect()
  setUnauthorizedHandler(null)
})
</script>

<style scoped>
.topbar-account { display: flex; align-items: center; gap: 8px; }
.m-account-switcher { width: 110px; }
.m-add-account-btn { border: 1px solid #d0d7e2; background: #fff; color: #182230; border-radius: 4px; width: 24px; height: 24px; line-height: 20px; font-size: 14px; font-weight: 700; cursor: pointer; padding: 0; }
.m-grayscale-btn { height: 26px; padding: 0 7px; border: 1px solid #334155; border-radius: 6px; background: transparent; color: #e2e8f0; font-size: 11px; cursor: pointer; white-space: nowrap; }
.m-grayscale-btn.is-active { background: #e2e8f0; color: #111827; border-color: #e2e8f0; font-weight: 600; }
.acting-banner { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 8px 20px; background: #fff7e6; border-bottom: 1px solid #ffd591; color: #874d00; font-size: 13px; }
.acting-banner-left { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.m-acting-banner { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 6px 10px; background: #fff7e6; border-bottom: 1px solid #ffd591; color: #874d00; font-size: 12px; max-width: 100%; box-sizing: border-box; }
.m-acting-info { display: flex; align-items: center; gap: 6px; min-width: 0; flex: 1; }
.m-acting-badge { flex-shrink: 0; padding: 1px 5px; border-radius: 4px; background: #d46b08; color: #fff; font-size: 11px; font-weight: 600; }
.m-acting-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 600; }
.m-acting-disabled { flex-shrink: 0; padding: 1px 4px; border-radius: 4px; background: #fff1f0; border: 1px solid #ffa39e; color: #cf1322; font-size: 10px; }
.m-acting-exit { flex-shrink: 0; border: 1px solid #d46b08; background: #fff; color: #ad4e00; border-radius: 4px; padding: 2px 8px; font-size: 11px; cursor: pointer; white-space: nowrap; }
.global-refresh-indicator { position: fixed; top: 8px; left: 50%; transform: translateX(-50%); z-index: 2000; display: inline-flex; align-items: center; gap: 6px; padding: 5px 12px; border-radius: 999px; border: 1px solid #bfdbfe; background: rgba(255, 255, 255, 0.94); box-shadow: 0 4px 14px rgba(15, 23, 42, 0.1); backdrop-filter: blur(6px); color: #1d4ed8; font-size: 12px; font-weight: 600; line-height: 1.2; pointer-events: none; user-select: none; white-space: nowrap; }
.global-refresh-indicator.is-mobile { top: 50px; padding: 4px 10px; font-size: 11px; }
.global-refresh-spinner { width: 12px; height: 12px; border-radius: 50%; border: 2px solid #bfdbfe; border-top-color: #2563eb; animation: global-refresh-spin 0.75s linear infinite; flex-shrink: 0; }
@keyframes global-refresh-spin { to { transform: rotate(360deg); } }
.global-refresh-fade-enter-active, .global-refresh-fade-leave-active { transition: opacity 0.18s ease, transform 0.18s ease; }
.global-refresh-fade-enter-from, .global-refresh-fade-leave-to { opacity: 0; transform: translate(-50%, -6px); }
</style>
