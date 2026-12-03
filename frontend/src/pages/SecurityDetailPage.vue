<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import type { Currency, DashboardPosition, PositionRefreshScope } from '../api/types'
import ActivePositionList from '../components/ActivePositionList.vue'
import SecurityDetailPanel from '../components/SecurityDetailPanel.vue'
import { useAccountsStore } from '../stores/accounts'
import { useAuthStore } from '../stores/auth'
import { useLedgerStore } from '../stores/ledger'
import { usePreferencesStore } from '../stores/preferences'
import { useQuotesStore } from '../stores/quotes'
import {
  mergePositionsWithWatchlist,
  projectWatchlistWithQuotes,
  useWatchlistStore,
} from '../stores/watchlist'
import { formatMoney, formatSignedPercent, priceDigits, trendClass } from '../utils/format'
import { refreshPosition } from '../utils/recalculate'
import { projectDashboardWithQuotes } from '../utils/valuation'
import { useViewport } from '../utils/viewport'
import { buildWorkspacePath } from '../utils/workspaceRoute'

const route = useRoute()
const router = useRouter()
const accountsStore = useAccountsStore()
const auth = useAuthStore()
const ledger = useLedgerStore()
const preferences = usePreferencesStore()
const quotesStore = useQuotesStore()
const watchlistStore = useWatchlistStore()
const { isMobile } = useViewport()

const routeMarket = computed(() => String(route.params.market ?? '').toUpperCase())
const routeSymbol = computed(() => String(route.params.symbol ?? '').toUpperCase())
const requestedAccountId = computed(() => {
  const paramId = typeof route.params.accountId === 'string' ? route.params.accountId.trim() : ''
  if (paramId) return paramId
  return typeof route.query.accountId === 'string' && route.query.accountId.trim()
    ? route.query.accountId.trim()
    : undefined
})
const requestedStrategyId = computed(() => (typeof route.query.strategyId === 'string' ? route.query.strategyId : undefined))
const currentAccountId = ref(requestedAccountId.value ?? accountsStore.activeAccountId ?? '')
const currency = computed<Currency>(() => (routeMarket.value === 'US' ? 'USD' : 'CNY'))

/** 当前账户的活动仓位快照（叠加实时行情与关注列表），供详情页左侧与顶部切换使用。 */
const activePositions = computed<DashboardPosition[]>(() => {
  const snapshot = ledger.dashboard
    ? projectDashboardWithQuotes(ledger.dashboard, quotesStore.quotesMap)
    : null
  if (!snapshot) return []
  if (currentAccountId.value) {
    if (snapshot.accountId !== currentAccountId.value) return []
  } else if (snapshot.currency && snapshot.currency !== currency.value) {
    return []
  }
  const accountWatchlist =
    !watchlistStore.accountId || watchlistStore.accountId === snapshot.accountId
      ? projectWatchlistWithQuotes(watchlistStore.items, quotesStore.quotesMap)
      : []
  const merged = mergePositionsWithWatchlist(snapshot.positions, accountWatchlist, true)
  return [...merged]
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
})

/** 移动端顶部横向切换条使用的仓位列表，遵循“显示关注”偏好。 */
const mobileSwitchPositions = computed<DashboardPosition[]>(() =>
  preferences.showWatchlist
    ? activePositions.value
    : activePositions.value.filter((position) => !position.isWatchlistOnly),
)

/** 当前正在查看的持仓唯一键，供左侧活动仓位列表高亮。 */
const currentPositionKey = computed<string | null>(() => {
  const matched = activePositions.value.find((pos) => isCurrentPosition(pos))
  return matched ? `${matched.securityId}|${matched.strategyId}` : null
})

/** 判断活动仓位条目是否为当前详情页正在查看的证券。 */
function isCurrentPosition(position: DashboardPosition): boolean {
  return (
    position.market?.toUpperCase() === routeMarket.value
    && position.symbol?.toUpperCase() === routeSymbol.value
  )
}

/** 从详情页活动仓位列表切换到目标个股，并保留当前账户路径、策略与代管用户范围。 */
function switchPosition(position: DashboardPosition): void {
  if (!position.market || !position.symbol || isCurrentPosition(position)) return
  const realStrategyId = position.strategyId?.startsWith('watchlist:') ? undefined : position.strategyId
  const targetAccountId = currentAccountId.value || ledger.dashboard?.accountId || accountsStore.activeAccountId || undefined
  void router.push({
    path: buildWorkspacePath(`/security/${position.market}/${position.symbol}`, auth.actingUser?.id, targetAccountId),
    query: realStrategyId ? { strategyId: realStrategyId } : {},
  })
}

/** 确保活动仓位快照与当前账户一致，未命中时静默拉取目标账户缓存快照。 */
function ensureActivePositions(targetAccountId = currentAccountId.value): void {
  if (!targetAccountId) return
  if (ledger.dashboard?.accountId === targetAccountId) return
  void ledger.loadDashboard({
    accountId: targetAccountId,
    includeClosed: preferences.includeClosed,
    mode: 'cache',
  })
}

/** 响应详情面板内账户切换，同步更新 URL 路径并加载活动仓位缓存。 */
function handlePanelAccountChange(nextAccountId: string): void {
  currentAccountId.value = nextAccountId
  ensureActivePositions(nextAccountId)
  if (!nextAccountId || !routeMarket.value || !routeSymbol.value) return
  const targetPath = buildWorkspacePath(
    `/security/${routeMarket.value}/${routeSymbol.value}`,
    auth.actingUser?.id,
    nextAccountId,
  )
  if (route.path !== targetPath) {
    void router.push({
      path: targetPath,
      query: requestedStrategyId.value ? { strategyId: requestedStrategyId.value } : {},
    })
  }
}

/** 详情面板发生记账或重算后，静默刷新活动仓位缓存快照。 */
function handlePanelMutated(): void {
  const target = currentAccountId.value || ledger.dashboard?.accountId
  if (!target) return
  ledger.invalidateDashboard()
  void ledger.loadDashboard({
    accountId: target,
    includeClosed: preferences.includeClosed,
    mode: 'auto',
  })
}

/** 响应左侧活动仓位列表中的单行待刷新操作。 */
async function handleListRecalculate(scope: PositionRefreshScope): Promise<void> {
  if (!scope.accountId) return
  await refreshPosition(scope, {
    isCurrent: () => scope.accountId === (currentAccountId.value || ledger.dashboard?.accountId),
    invalidate: () => {
      ledger.invalidateDashboard()
    },
    reload: async () => {
      const result = await ledger.loadDashboard({
        accountId: scope.accountId,
        includeClosed: preferences.includeClosed,
        mode: 'auto',
      })
      return Boolean(result)
    },
    settled: () => {},
  })
}

watch(
  () => requestedAccountId.value,
  (next) => {
    if (next) {
      currentAccountId.value = next
      ensureActivePositions(next)
    }
  },
  { immediate: true },
)

watch(
  () => preferences.includeClosed,
  (nextIncludeClosed) => {
    const target = currentAccountId.value || ledger.dashboard?.accountId
    if (!target) return
    ledger.invalidateDashboard()
    void ledger.loadDashboard({
      accountId: target,
      includeClosed: nextIncludeClosed,
      mode: 'auto',
    })
  },
)
</script>

<template>
  <template v-if="!isMobile">
    <div :class="['detail-layout', { 'detail-layout--with-aside': activePositions.length > 0 }]">
      <aside v-if="activePositions.length" class="detail-pos-aside" aria-label="活动仓位快速切换">
        <ActivePositionList
          v-model:show-watchlist="preferences.showWatchlist"
          :positions="activePositions"
          :total-open-positions="ledger.dashboard?.summary.totalOpenPositions ?? activePositions.length"
          :currency="currency"
          :account-id="currentAccountId || ledger.dashboard?.accountId || ''"
          :loading="ledger.loading"
          :active-key="currentPositionKey"
          @select="switchPosition"
          @recalculate="handleListRecalculate"
        />
      </aside>
      <div class="detail-main">
        <SecurityDetailPanel
          :market="routeMarket"
          :symbol="routeSymbol"
          :account-id="requestedAccountId"
          :strategy-id="requestedStrategyId"
          @account-change="handlePanelAccountChange"
          @mutated="handlePanelMutated"
        />
      </div>
    </div>
  </template>

  <template v-else>
    <nav v-if="mobileSwitchPositions.length" class="m-pos-strip-wrap" aria-label="活动仓位快速切换">
      <div :class="['m-pos-strip', { 'm-pos-strip--two-rows': mobileSwitchPositions.length > 2 }]">
        <button
          v-for="pos in mobileSwitchPositions"
          :key="`${pos.securityId}|${pos.strategyId}`"
          type="button"
          :class="['m-pos-chip', { 'is-active': isCurrentPosition(pos) }]"
          @click="switchPosition(pos)"
        >
          <div class="m-pos-chip-top">
            <strong class="m-pos-chip-name">{{ pos.name || pos.symbol }}</strong>
            <span :class="['m-pos-chip-chg', 'num', trendClass(pos.quote?.changePct)]">{{ formatSignedPercent(pos.quote?.changePct) }}</span>
          </div>
          <div class="m-pos-chip-sub num">
            <span>{{ pos.symbol }}</span>
            <span>{{ pos.quote?.lastPrice ? formatMoney(pos.quote.lastPrice, pos.currency ?? currency, priceDigits(pos, 3)) : '—' }}</span>
          </div>
        </button>
      </div>
    </nav>

    <SecurityDetailPanel
      :market="routeMarket"
      :symbol="routeSymbol"
      :account-id="requestedAccountId"
      :strategy-id="requestedStrategyId"
      @account-change="handlePanelAccountChange"
      @mutated="handlePanelMutated"
    />
  </template>
</template>

<style scoped>
.detail-layout { display: block; }
.detail-layout--with-aside { display: flex; align-items: flex-start; gap: 20px; }
.detail-pos-aside {
  flex: 0 0 480px;
  width: 480px;
  position: sticky;
  top: 16px;
  max-height: calc(100vh - 120px);
  overflow-y: auto;
}
.detail-main { flex: 1; min-width: 0; }
@media (min-width: 769px) and (max-width: 1360px) {
  .detail-pos-aside {
    flex: 0 0 430px;
    width: 430px;
  }
}
@media (min-width: 769px) and (max-width: 1120px) {
  .detail-layout--with-aside {
    flex-direction: column;
  }
  .detail-pos-aside {
    position: static;
    width: 100%;
    flex: none;
    max-height: none;
  }
}
.m-pos-strip-wrap { position: sticky; top: 44px; z-index: 15; margin: -8px -8px 8px; padding: 6px 8px; background: #f2f4f8; border-bottom: 1px solid #e5e9f0; }
.m-pos-strip { display: flex; gap: 6px; overflow-x: auto; -webkit-overflow-scrolling: touch; scrollbar-width: none; }
.m-pos-strip--two-rows { display: grid; grid-auto-flow: column; grid-template-rows: repeat(2, auto); grid-auto-columns: minmax(112px, 138px); gap: 5px 6px; }
.m-pos-strip::-webkit-scrollbar { display: none; }
.m-pos-chip { flex: 0 0 auto; min-width: 112px; max-width: 148px; padding: 4px 7px; border: 1px solid #e2e8f0; border-radius: 7px; background: #fff; text-align: left; cursor: pointer; display: flex; flex-direction: column; gap: 2px; }
.m-pos-chip.is-active { border-color: #2563eb; background: #eff6ff; }
.m-pos-chip-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.m-pos-chip-name { font-size: 12px; color: #182230; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.m-pos-chip-chg { font-size: 11px; font-weight: 600; flex-shrink: 0; white-space: nowrap; }
.m-pos-chip-sub { display: flex; align-items: center; justify-content: space-between; gap: 6px; font-size: 10px; color: #7d899b; white-space: nowrap; }
</style>
