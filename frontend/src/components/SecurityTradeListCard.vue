<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api/client'
import type { Currency, Trade } from '../api/types'
import {
  formatDateTime,
  formatMoney,
  formatQuantity,
  priceDigits,
  quantityUnit,
} from '../utils/format'
import { useViewport } from '../utils/viewport'
import EditTradeDialog from './EditTradeDialog.vue'

const PAGE_SIZE = 10

const props = withDefaults(defineProps<{
  securityId: string
  accountId?: string
  currency?: Currency | null
  isFund?: boolean
  securityLabel?: string
}>(), {
  accountId: '',
  currency: 'CNY',
  isFund: false,
  securityLabel: '',
})

const emit = defineEmits<{
  (e: 'mutated'): void
}>()

const { isMobile } = useViewport()

const expanded = ref(false)
const trades = ref<Trade[]>([])
const loading = ref(false)
const loadedScopeKey = ref('')
const loadError = ref('')
const sideFilter = ref<'' | 'BUY' | 'SELL'>('')
const currentPage = ref(1)
const editingTrade = ref<Trade | null>(null)
const editVisible = ref(false)

let alive = true
let requestGeneration = 0

const scopeKey = computed(() => `${props.accountId || ''}|${props.securityId || ''}`)
const digits = computed(() => priceDigits(props.isFund, 3))
const unitLabel = computed(() => quantityUnit(props.isFund))
const qtyTarget = computed(() => ({
  currency: props.currency,
  securityType: props.isFund ? 'FUND' : 'STOCK',
}))

/** 按方向筛选并保持成交时间倒序，同时间按交易编号倒序稳定排序。 */
const filteredTrades = computed<Trade[]>(() => {
  const list = sideFilter.value
    ? trades.value.filter((trade) => trade.side === sideFilter.value)
    : trades.value
  return [...list].sort(
    (a, b) => new Date(b.executedAt).getTime() - new Date(a.executedAt).getTime() || b.id.localeCompare(a.id),
  )
})

const totalCount = computed(() => filteredTrades.value.length)
const totalPages = computed(() => Math.max(1, Math.ceil(totalCount.value / PAGE_SIZE)))

/** 截取当前页（每页 10 条）的交易明细切片。 */
const pagedTrades = computed<Trade[]>(() => {
  const safePage = Math.min(Math.max(1, currentPage.value), totalPages.value)
  const start = (safePage - 1) * PAGE_SIZE
  return filteredTrades.value.slice(start, start + PAGE_SIZE)
})

const hasLoadedCurrentScope = computed(() => loadedScopeKey.value !== '' && loadedScopeKey.value === scopeKey.value)

/** 校验原始流水是否包含完整费用与版本字段，缺失时保持只读。 */
function canEdit(trade: Trade): boolean {
  return (
    trade.status === 'ACTIVE'
    && Number.isInteger(trade.revision)
    && ['commission', 'stampDuty', 'transferFee', 'otherFee'].every(
      (key) => typeof trade[key as keyof Trade] === 'string',
    )
  )
}

/** 读取当前账户与标的的交易流水，使用代次防护丢弃切换后的迟到响应。 */
async function loadTrades(): Promise<boolean> {
  if (!props.securityId || !props.accountId) {
    trades.value = []
    loadedScopeKey.value = ''
    loadError.value = ''
    return false
  }
  const currentGen = ++requestGeneration
  const targetScope = scopeKey.value
  loading.value = true
  loadError.value = ''
  try {
    const data = await api.trades(props.accountId, props.securityId)
    if (!alive || currentGen !== requestGeneration || targetScope !== scopeKey.value) return false
    trades.value = data
    loadedScopeKey.value = targetScope
    if (currentPage.value > totalPages.value) {
      currentPage.value = totalPages.value
    }
    return true
  } catch (cause) {
    if (alive && currentGen === requestGeneration && targetScope === scopeKey.value) {
      loadError.value = cause instanceof Error ? cause.message : '加载交易明细失败'
    }
    return false
  } finally {
    if (alive && currentGen === requestGeneration) {
      loading.value = false
    }
  }
}

/** 切换交易明细展开/收起状态；首次展开或数据已失效时按需加载。 */
function toggleExpanded(): void {
  expanded.value = !expanded.value
  if (expanded.value && !hasLoadedCurrentScope.value) {
    void loadTrades()
  }
}

/** 供父组件在买入、卖出或重算后联动刷新；收起时仅标记失效，待展开再加载。 */
async function reload(): Promise<void> {
  loadedScopeKey.value = ''
  if (expanded.value) {
    await loadTrades()
  }
}

/** 打开单笔交易的编辑弹窗。 */
function editTrade(trade: Trade): void {
  editingTrade.value = trade
  editVisible.value = true
}

/** 编辑保存成功后重新拉取明细并通知父组件刷新持仓批次。 */
async function handleEditSaved(): Promise<void> {
  emit('mutated')
  if (!(await loadTrades()) && alive) {
    ElMessage.warning('交易已保存，明细列表读取失败，请稍后重试')
  }
}

/** 确认撤销原因并作废交易，成功后同步刷新明细与父组件持仓批次。 */
async function voidTrade(trade: Trade): Promise<void> {
  let reason: string
  try {
    reason = (await ElMessageBox.prompt('请输入撤销原因', '撤销交易', { inputPlaceholder: '例如：录入价格错误' })).value
  } catch {
    return
  }
  try {
    await api.voidTrade(trade.id, reason)
    ElMessage.success('交易已撤销')
    emit('mutated')
    await loadTrades()
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '撤销失败')
  }
}

/** 移动端翻页控制，限制页码在有效范围内。 */
function goToPage(page: number): void {
  currentPage.value = Math.min(Math.max(1, page), totalPages.value)
}

watch(sideFilter, () => {
  currentPage.value = 1
})

watch(totalPages, (pages) => {
  if (currentPage.value > pages) {
    currentPage.value = pages
  }
})

watch(scopeKey, () => {
  requestGeneration += 1
  trades.value = []
  loadedScopeKey.value = ''
  loadError.value = ''
  currentPage.value = 1
  if (expanded.value && props.securityId && props.accountId) {
    void loadTrades()
  }
})

onBeforeUnmount(() => {
  alive = false
  requestGeneration += 1
})

defineExpose({ reload })
</script>

<template>
  <el-card
    v-if="!isMobile"
    class="panel trade-detail-card"
    :class="{ 'trade-card-collapsed': !expanded }"
    data-testid="security-trade-list-card"
  >
    <template #header>
      <div class="panel-title trade-heading">
        <span>
          交易明细
          <span v-if="hasLoadedCurrentScope" class="muted">共 {{ totalCount }} 条</span>
          <span v-else class="muted">默认收起 · 展开查看</span>
        </span>
        <div class="toolbar">
          <el-select
            v-if="expanded"
            v-model="sideFilter"
            clearable
            size="small"
            placeholder="全部方向"
            style="width: 112px"
          >
            <el-option label="买入" value="BUY" />
            <el-option label="卖出" value="SELL" />
          </el-select>
          <el-button
            size="small"
            plain
            :aria-expanded="expanded"
            data-testid="security-trade-list-toggle"
            @click="toggleExpanded"
          >
            {{ expanded ? '收起 ▴' : '展开 ▾' }}
          </el-button>
        </div>
      </div>
    </template>

    <template v-if="expanded">
      <el-alert v-if="loadError" :title="loadError" type="error" :closable="false" class="status-alert" />
      <div v-loading="loading">
        <el-table
          :data="pagedTrades"
          row-key="id"
          stripe
          empty-text="暂无交易明细"
          class="security-trades-table"
        >
          <el-table-column label="成交时间" min-width="165">
            <template #default="{ row }">
              <span class="num">{{ formatDateTime(row.executedAt) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="方向" width="80">
            <template #default="{ row }">
              <el-tag :type="row.side === 'BUY' ? 'danger' : 'success'" size="small">
                {{ row.side === 'BUY' ? '买入' : '卖出' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column :label="isFund ? '份额' : '数量'" min-width="110">
            <template #default="{ row }">
              <span class="num">{{ formatQuantity(row.qty, qtyTarget) }} {{ unitLabel }}</span>
            </template>
          </el-table-column>
          <el-table-column :label="isFund ? '成交净值' : '成交价'" min-width="115">
            <template #default="{ row }">
              <span class="num">{{ formatMoney(row.price, row.currency ?? currency, digits) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="成交金额" min-width="125">
            <template #default="{ row }">
              <span class="num">{{ formatMoney(row.grossAmount, row.currency ?? currency) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="费用" min-width="100">
            <template #default="{ row }">
              <span class="num">{{ formatMoney(row.feesTotal, row.currency ?? currency) }}</span>
            </template>
          </el-table-column>
          <el-table-column label="备注" min-width="130">
            <template #default="{ row }">
              <span v-if="row.memo" class="trade-memo" :title="row.memo">{{ row.memo }}</span>
              <span v-else class="muted">—</span>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="110" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" size="small" :disabled="!canEdit(row)" @click="editTrade(row)">编辑</el-button>
              <el-button link type="danger" size="small" :disabled="row.status !== 'ACTIVE'" @click="voidTrade(row)">撤销</el-button>
            </template>
          </el-table-column>
        </el-table>

        <div v-if="totalCount > 0" class="trade-pagination">
          <el-pagination
            v-model:current-page="currentPage"
            :page-size="PAGE_SIZE"
            :total="totalCount"
            layout="total, prev, pager, next"
            background
            size="small"
          />
        </div>
      </div>
    </template>
  </el-card>

  <section v-else class="m-section" data-testid="security-trade-list-card">
    <button
      type="button"
      class="m-section-head m-collapse-head"
      :aria-expanded="expanded"
      data-testid="security-trade-list-toggle"
      @click="toggleExpanded"
    >
      <span>
        交易明细
        <span v-if="hasLoadedCurrentScope" class="m-section-sub">{{ totalCount }} 条</span>
      </span>
      <span class="m-section-sub">{{ expanded ? '收起 ▴' : '展开 ▾' }}</span>
    </button>

    <template v-if="expanded">
      <div class="m-trade-toolbar">
        <el-select v-model="sideFilter" clearable size="small" placeholder="全部方向" style="width: 100px">
          <el-option label="买入" value="BUY" />
          <el-option label="卖出" value="SELL" />
        </el-select>
        <span class="m-section-sub num">第 {{ currentPage }}/{{ totalPages }} 页 · 每页 {{ PAGE_SIZE }} 条</span>
      </div>

      <div v-if="loadError" class="m-compact-note is-warning">{{ loadError }}</div>

      <div v-loading="loading">
        <div v-if="pagedTrades.length" class="m-trade-list">
          <article v-for="row in pagedTrades" :key="row.id" class="m-trade-item">
            <div class="m-trade-top">
              <div class="m-trade-left">
                <el-tag :type="row.side === 'BUY' ? 'danger' : 'success'" size="small">
                  {{ row.side === 'BUY' ? '买入' : '卖出' }}
                </el-tag>
                <span class="m-trade-time num">{{ formatDateTime(row.executedAt) }}</span>
              </div>
              <div class="m-trade-ops">
                <el-button link type="primary" size="small" :disabled="!canEdit(row)" @click="editTrade(row)">编辑</el-button>
                <el-button link type="danger" size="small" :disabled="row.status !== 'ACTIVE'" @click="voidTrade(row)">撤销</el-button>
              </div>
            </div>
            <div class="m-trade-mid">
              <strong class="m-trade-nums num">
                {{ formatQuantity(row.qty, qtyTarget) }} {{ unitLabel }} × {{ formatMoney(row.price, row.currency ?? currency, digits) }}
              </strong>
              <span class="m-trade-amount num">{{ formatMoney(row.grossAmount, row.currency ?? currency) }}</span>
            </div>
            <div class="m-trade-foot">
              <span class="m-trade-fee num">费用 {{ formatMoney(row.feesTotal, row.currency ?? currency) }}</span>
              <span v-if="row.memo" class="m-trade-memo" :title="row.memo">{{ row.memo }}</span>
            </div>
          </article>
        </div>
        <div v-else class="m-empty">暂无交易明细</div>

        <div v-if="totalCount > PAGE_SIZE" class="m-pagination">
          <el-button size="small" plain :disabled="currentPage <= 1" @click="goToPage(currentPage - 1)">上一页</el-button>
          <span class="m-pagination-info num">{{ currentPage }} / {{ totalPages }}</span>
          <el-button size="small" plain :disabled="currentPage >= totalPages" @click="goToPage(currentPage + 1)">下一页</el-button>
        </div>
      </div>
    </template>
  </section>

  <EditTradeDialog
    v-model="editVisible"
    :trade="editingTrade"
    :security-label="securityLabel"
    @saved="handleEditSaved"
  />
</template>

<style scoped>
.trade-heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.trade-card-collapsed :deep(.el-card__header) {
  border-bottom: 0;
}
.trade-card-collapsed :deep(.el-card__body) {
  display: none;
  padding: 0;
}
.trade-memo {
  display: inline-block;
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: bottom;
}
.trade-pagination {
  display: flex;
  justify-content: flex-end;
  margin-top: 14px;
}
.m-collapse-head {
  width: 100%;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
}
.m-trade-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 10px;
  border-bottom: 1px solid #edf0f5;
}
.m-trade-list {
  display: flex;
  flex-direction: column;
}
.m-trade-item {
  padding: 8px 10px;
  border-bottom: 1px solid #edf0f5;
}
.m-trade-item:last-child {
  border-bottom: 0;
}
.m-trade-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-bottom: 4px;
}
.m-trade-left {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.m-trade-time {
  font-size: 11px;
  color: #64748b;
  white-space: nowrap;
}
.m-trade-ops {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}
.m-trade-mid {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  color: #182230;
}
.m-trade-nums {
  min-width: 0;
  overflow-wrap: anywhere;
}
.m-trade-amount {
  font-weight: 600;
  flex-shrink: 0;
}
.m-trade-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-top: 3px;
  font-size: 11px;
  color: #7d899b;
}
.m-trade-fee {
  flex-shrink: 0;
}
.m-trade-memo {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.m-pagination {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-top: 1px solid #edf0f5;
}
.m-pagination-info {
  font-size: 12px;
  color: #64748b;
}
</style>
