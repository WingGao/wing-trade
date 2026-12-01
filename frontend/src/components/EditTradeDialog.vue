<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api/client'
import type { Lot, Trade, TradeUpdate, TradeUpdateRead } from '../api/types'
import { useLedgerStore } from '../stores/ledger'
import { formatDateTime, formatMoney, formatQuantity, isFundSecurity, priceDigits, quantityUnit } from '../utils/format'
import {
  formatQtyScaled,
  isLotAfterSellTime,
  normalizeQtyString,
  parseQtyScaled,
  resolveSellLotPrice,
  toTimestampMs,
  type ManualLotSelection,
} from '../utils/manualSellMatch'
import { requireTimezoneIso, toBeijingIsoString } from '../utils/time'
import { useViewport } from '../utils/viewport'

const props = defineProps<{ trade: Trade | null; securityLabel: string }>()
const emit = defineEmits<{ saved: [result: TradeUpdateRead] }>()
const visible = defineModel<boolean>({ default: false })
const ledger = useLedgerStore()
const { isMobile } = useViewport()
const saving = ref(false)
const error = ref('')
const form = reactive({ executedAt: '', qty: '', price: '', commission: '', stampDuty: '', transferFee: '', otherFee: '', memo: '', reason: '' })

const candidateLots = ref<Lot[]>([])
const loadingLots = ref(false)
const lotsLoadError = ref('')
const matchSelections = ref<Record<string, ManualLotSelection>>({})
const initialMatchSignature = ref('')
let lotLoadGeneration = 0
let alive = true

const isSellTrade = computed(() => props.trade?.side === 'SELL')
const isFund = computed(() => isFundSecurity(props.trade ?? {}))
const isUS = computed(() => props.trade?.currency === 'USD')
const allowDecimalQty = computed(() => isFund.value || isUS.value)
const unitLabel = computed(() => quantityUnit(isFund.value))
const displayPriceDigits = computed(() => priceDigits(isFund.value, 3))
const dialogWidth = computed(() => (isMobile.value ? '94vw' : isSellTrade.value ? '740px' : '560px'))

/** 将服务端交易时间统一转换为带 +08:00 的北京时间并保留微秒精度。 */
function formTimestamp(value: string): string {
  return toBeijingIsoString(value)
}

/** 按买入时间倒序（同时间按 ID 倒序）整理可关联的历史买入批次。 */
const orderedLots = computed<Lot[]>(() =>
  [...candidateLots.value].sort((a, b) => {
    const timeDiff = toTimestampMs(b.executedAt) - toTimestampMs(a.executedAt)
    if (timeDiff !== 0) return timeDiff
    return b.id.localeCompare(a.id)
  }),
)

/** 解析当前输入框中的卖出时间，无效时回退原交易时间用于未来批次提示。 */
const effectiveSellIso = computed(() => {
  try {
    return requireTimezoneIso(form.executedAt)
  } catch {
    return props.trade?.executedAt ?? ''
  }
})

/** 判断某买入批次是否晚于当前填写的卖出成交时间。 */
function isFutureLot(lot: Lot): boolean {
  return isLotAfterSellTime(lot.executedAt, effectiveSellIso.value)
}

/** 返回批次短编号用于界面展示。 */
function shortLotId(lotId: string): string {
  return lotId.slice(0, 8)
}

/** 计算给定勾选表规范化后的稳定签名，用于判断是否修改了关联批次。 */
function serializeMatchSelections(selections: Record<string, ManualLotSelection>): string {
  const entries: Array<[string, string]> = []
  for (const [lotId, draft] of Object.entries(selections)) {
    if (!draft?.checked) continue
    const scaled = parseQtyScaled(draft.qty)
    if (scaled === null || scaled <= 0n) {
      entries.push([lotId, `raw:${(draft.qty ?? '').trim()}`])
    } else {
      entries.push([lotId, formatQtyScaled(scaled)])
    }
  }
  entries.sort((a, b) => a[0].localeCompare(b[0]))
  return JSON.stringify(entries)
}

/** 根据交易当前已保存的 matches 重置勾选草稿表。 */
function resetMatchSelectionsFromTrade(trade: Trade | null): void {
  const next: Record<string, ManualLotSelection> = {}
  for (const item of trade?.matches ?? []) {
    next[item.lotId] = {
      checked: true,
      qty: normalizeQtyString(item.matchedQty),
    }
  }
  matchSelections.value = next
  initialMatchSignature.value = serializeMatchSelections(next)
}

/** 判断用户是否实际修改了卖出关联的买入批次。 */
const matchesModified = computed(() => serializeMatchSelections(matchSelections.value) !== initialMatchSignature.value)

/** 实时汇总当前勾选的买入批次数量与目标卖出数量的差额。 */
const matchSummary = computed(() => {
  let selectedCount = 0
  let allocatedScaled = 0n
  for (const lot of orderedLots.value) {
    const draft = matchSelections.value[lot.id]
    if (!draft?.checked) continue
    selectedCount += 1
    const scaled = parseQtyScaled(draft.qty)
    if (scaled !== null && scaled > 0n) allocatedScaled += scaled
  }
  const targetScaled = parseQtyScaled(form.qty)
  const diffScaled = targetScaled !== null && targetScaled > 0n ? targetScaled - allocatedScaled : null
  return {
    selectedCount,
    allocatedScaled,
    allocatedQty: formatQtyScaled(allocatedScaled),
    targetScaled,
    targetQty: targetScaled !== null && targetScaled > 0n ? formatQtyScaled(targetScaled) : '',
    diffScaled,
    absDiffQty: diffScaled !== null ? formatQtyScaled(diffScaled < 0n ? -diffScaled : diffScaled) : '',
    isExactMatch: diffScaled !== null && diffScaled === 0n && selectedCount > 0,
  }
})

/** 返回某批次当前是否被勾选。 */
function isLotChecked(lotId: string): boolean {
  return Boolean(matchSelections.value[lotId]?.checked)
}

/** 返回某批次当前输入的关联数量文本。 */
function getLotInputQty(lotId: string): string {
  return matchSelections.value[lotId]?.qty ?? ''
}

/** 切换某买入批次的勾选状态，首次勾选按差额或可用量智能预填。 */
function toggleLot(lot: Lot, checked: boolean): void {
  const prev = matchSelections.value[lot.id]
  if (!checked) {
    matchSelections.value = {
      ...matchSelections.value,
      [lot.id]: { checked: false, qty: prev?.qty ?? '' },
    }
    return
  }
  let defaultQty = (prev?.qty ?? '').trim()
  if (!defaultQty) {
    const maxScaled = parseQtyScaled(lot.originalQty) ?? 0n
    const remScaled = parseQtyScaled(lot.remainingQty) ?? 0n
    const diff = matchSummary.value.diffScaled
    if (diff !== null && diff > 0n && maxScaled > 0n) {
      defaultQty = formatQtyScaled(diff < maxScaled ? diff : maxScaled)
    } else if (remScaled > 0n) {
      defaultQty = formatQtyScaled(remScaled)
    } else {
      defaultQty = normalizeQtyString(lot.originalQty)
    }
  }
  matchSelections.value = {
    ...matchSelections.value,
    [lot.id]: { checked: true, qty: defaultQty },
  }
}

/** 更新某买入批次的关联数量并同步勾选状态。 */
function updateLotQty(lot: Lot, rawQty: string): void {
  matchSelections.value = {
    ...matchSelections.value,
    [lot.id]: {
      checked: rawQty.trim().length > 0,
      qty: rawQty,
    },
  }
}

/** 将当前已分配的合法批次总数量同步回填到成交数量输入框。 */
function syncAllocatedToQty(): void {
  if (matchSummary.value.allocatedScaled <= 0n) return
  form.qty = matchSummary.value.allocatedQty
}

/** 拉取当前卖出交易所属账户、标的和策略下的全部买入批次（含已结清）。 */
async function loadCandidateLots(trade: Trade): Promise<void> {
  const generation = ++lotLoadGeneration
  loadingLots.value = true
  lotsLoadError.value = ''
  try {
    const response = await api.lots(trade.securityId, true, trade.accountId, trade.strategyId)
    if (!alive || generation !== lotLoadGeneration || props.trade?.id !== trade.id) return
    candidateLots.value = response.lots
  } catch (cause) {
    if (!alive || generation !== lotLoadGeneration) return
    candidateLots.value = []
    lotsLoadError.value = cause instanceof Error ? cause.message : '加载买入批次失败'
  } finally {
    if (alive && generation === lotLoadGeneration) loadingLots.value = false
  }
}

/** 完整预填服务端原始字符串，不使用整数数量或三位价格展示格式。 */
function fillForm() {
  const trade = props.trade
  if (!trade) return
  Object.assign(form, {
    executedAt: formTimestamp(trade.executedAt),
    qty: trade.qty,
    price: trade.price,
    commission: trade.commission,
    stampDuty: trade.stampDuty,
    transferFee: trade.transferFee,
    otherFee: trade.otherFee,
    memo: trade.memo ?? '',
    reason: '',
  })
  error.value = ''
  candidateLots.value = []
  lotsLoadError.value = ''
  resetMatchSelectionsFromTrade(trade)
  if (trade.side === 'SELL') {
    void loadCandidateLots(trade)
  }
}

/** 检查普通十进制文本的符号与正值约束，提交时仍保持字符串精度。 */
function validDecimal(value: string, positive: boolean): boolean {
  const decimal = value.trim()
  return /^\+?(?:\d+(?:\.\d*)?|\.\d+)$/.test(decimal) && (!positive || /[1-9]/.test(decimal))
}

/** 校验编辑后的卖出关联买入批次并构造提交载荷。 */
function buildValidatedEditMatches(
  sellQtyRaw: string,
  sellExecutedAtIso: string,
): { ok: true; matches: Array<{ lotId: string; matchedQty: string }> } | { ok: false; message: string } {
  const targetScaled = parseQtyScaled(sellQtyRaw)
  if (targetScaled === null || targetScaled <= 0n) {
    return { ok: false, message: '请输入有效的卖出数量' }
  }
  const matches: Array<{ lotId: string; matchedQty: string }> = []
  let totalScaled = 0n
  for (const lot of orderedLots.value) {
    const draft = matchSelections.value[lot.id]
    if (!draft?.checked) continue
    if (isLotAfterSellTime(lot.executedAt, sellExecutedAtIso)) {
      return { ok: false, message: `批次 ${shortLotId(lot.id)} 的买入时间晚于卖出时间，不可关联` }
    }
    const qtyScaled = parseQtyScaled(draft.qty)
    if (qtyScaled === null || qtyScaled <= 0n) {
      return { ok: false, message: `请为批次 ${shortLotId(lot.id)} 输入大于 0 的关联数量` }
    }
    if (!allowDecimalQty.value && qtyScaled % 10_000n !== 0n) {
      return { ok: false, message: `批次 ${shortLotId(lot.id)} 的关联数量必须为整数` }
    }
    const maxScaled = parseQtyScaled(lot.originalQty) ?? 0n
    if (qtyScaled > maxScaled) {
      return {
        ok: false,
        message: `批次 ${shortLotId(lot.id)} 关联数量超过原始买入量（${normalizeQtyString(lot.originalQty)}）`,
      }
    }
    totalScaled += qtyScaled
    matches.push({ lotId: lot.id, matchedQty: formatQtyScaled(qtyScaled) })
  }
  if (matches.length === 0) {
    return { ok: false, message: '请至少勾选一个关联买入批次' }
  }
  if (totalScaled !== targetScaled) {
    return {
      ok: false,
      message: `已关联数量（${formatQtyScaled(totalScaled)}）与成交数量（${formatQtyScaled(targetScaled)}）不一致`,
    }
  }
  return { ok: true, matches }
}

/** 仅提交实际变更字段和打开时的版本，保存失败保留全部输入。 */
async function submit() {
  const trade = props.trade
  if (!trade || saving.value) return
  error.value = ''
  if (!validDecimal(form.qty, true) || !validDecimal(form.price, true)) { error.value = '成交数量和价格必须为正数'; return }
  const feeKeys = ['commission', 'stampDuty', 'transferFee', 'otherFee'] as const
  if (feeKeys.some((key) => !validDecimal(form[key], false))) { error.value = '各项费用必须为非负数'; return }
  let normalizedExecutedAt = ''
  try {
    normalizedExecutedAt = requireTimezoneIso(form.executedAt)
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : '请输入带时区的有效成交时间'
    return
  }
  const payload: TradeUpdate = { revision: trade.revision }
  const exactKeys = ['executedAt', 'qty', 'price', ...feeKeys] as const
  for (const key of exactKeys) {
    const original = key === 'executedAt' ? formTimestamp(trade.executedAt) : trade[key]
    const current = key === 'executedAt' ? normalizedExecutedAt : form[key].trim()
    if (current !== original) payload[key] = current
  }
  if (form.memo !== (trade.memo ?? '')) payload.memo = form.memo || null
  if (form.reason.trim()) payload.reason = form.reason.trim()

  if (trade.side === 'SELL' && matchesModified.value) {
    const validated = buildValidatedEditMatches(form.qty.trim(), normalizedExecutedAt)
    if (!validated.ok) {
      error.value = validated.message
      return
    }
    payload.matches = validated.matches
  }

  saving.value = true
  try {
    const result = await api.updateTrade(trade.id, payload)
    ledger.invalidateDashboard()
    if (!alive || props.trade?.id !== trade.id) return
    visible.value = false
    ElMessage.success(result.trade.revision === trade.revision ? '交易没有实际修改' : '交易已保存，对应持仓需要刷新')
    emit('saved', result)
  } catch (cause) {
    if (alive) error.value = cause instanceof Error ? cause.message : '保存交易失败'
  } finally { saving.value = false }
}

watch(() => [visible.value, props.trade], () => { if (visible.value) fillForm() })
onBeforeUnmount(() => { alive = false })
</script>

<template>
  <el-dialog v-model="visible" title="编辑交易流水" :width="dialogWidth" top="5vh" class="edit-trade-dialog" :close-on-click-modal="!saving" :close-on-press-escape="!saving" :show-close="!saving">
    <el-alert v-if="error" :title="error" type="error" :closable="false" class="status-alert" />
    <p class="muted">{{ securityLabel }} · {{ trade?.side === 'BUY' ? '买入' : '卖出' }}<br>账户 {{ trade?.accountId }} · 策略 {{ trade?.strategyId }}（归属和买卖方向不可修改）</p>
    <el-form :label-position="isMobile ? 'top' : 'right'" :label-width="isMobile ? undefined : '110px'" :disabled="saving" @submit.prevent="submit">
      <el-form-item label="成交时间"><el-input v-model="form.executedAt" aria-label="成交时间" placeholder="例如 2026-11-18T09:30:00+08:00" /><span class="muted">保留时区；+08:00 为北京时间，Z 为 UTC。</span></el-form-item>
      <el-form-item label="成交数量"><el-input v-model="form.qty" aria-label="成交数量" /></el-form-item>
      <el-form-item label="成交价格"><el-input v-model="form.price" aria-label="成交价格" /></el-form-item>
      <el-form-item label="佣金"><el-input v-model="form.commission" aria-label="佣金" /></el-form-item>
      <el-form-item label="印花税"><el-input v-model="form.stampDuty" aria-label="印花税" /></el-form-item>
      <el-form-item label="过户费"><el-input v-model="form.transferFee" aria-label="过户费" /></el-form-item>
      <el-form-item label="其他费用"><el-input v-model="form.otherFee" aria-label="其他费用" /></el-form-item>
      <el-form-item label="备注"><el-input v-model="form.memo" type="textarea" aria-label="备注" /></el-form-item>
      <el-form-item label="更正原因"><el-input v-model="form.reason" aria-label="更正原因" placeholder="选填，将记录在审计中" /></el-form-item>
    </el-form>

    <section v-if="isSellTrade" class="edit-matches-section">
      <div class="edit-matches-header">
        <div>
          <strong class="edit-matches-title">关联买入批次</strong>
          <span v-if="matchesModified" class="edit-matches-badge">已修改</span>
        </div>
        <div class="edit-matches-actions">
          <el-button
            v-if="matchSummary.allocatedScaled > 0n && !matchSummary.isExactMatch"
            link
            type="primary"
            size="small"
            :disabled="saving"
            @click="syncAllocatedToQty"
          >
            同步到成交数量
          </el-button>
          <el-button
            v-if="matchesModified"
            link
            size="small"
            :disabled="saving"
            @click="resetMatchSelectionsFromTrade(trade)"
          >
            恢复原关联
          </el-button>
        </div>
      </div>

      <div class="edit-matches-stats num">
        <span>已选 <strong>{{ matchSummary.selectedCount }}</strong> 批</span>
        <span>已分配 <strong>{{ matchSummary.allocatedQty }}</strong> {{ unitLabel }}</span>
        <span v-if="matchSummary.targetQty">
          目标 <strong>{{ matchSummary.targetQty }}</strong>
          <em v-if="matchSummary.isExactMatch" class="match-ok">（已匹配）</em>
          <em v-else-if="matchSummary.diffScaled !== null && matchSummary.diffScaled > 0n" class="match-warn">（还差 {{ matchSummary.absDiffQty }}）</em>
          <em v-else-if="matchSummary.diffScaled !== null && matchSummary.diffScaled < 0n" class="match-err">（超出 {{ matchSummary.absDiffQty }}）</em>
        </span>
      </div>

      <el-alert v-if="lotsLoadError" :title="lotsLoadError" type="warning" :closable="false" class="status-alert" />
      <el-skeleton v-else-if="loadingLots" :rows="3" animated />
      <p v-else-if="orderedLots.length === 0" class="muted">当前标的暂无可关联的买入批次。</p>

      <el-table v-else-if="!isMobile" :data="orderedLots" row-key="id" size="small" max-height="260" class="edit-matches-table">
        <el-table-column label="选" width="44" align="center">
          <template #default="{ row }">
            <el-checkbox
              :model-value="isLotChecked(row.id)"
              :disabled="saving || isFutureLot(row)"
              @change="(val: unknown) => toggleLot(row, Boolean(val))"
            />
          </template>
        </el-table-column>
        <el-table-column label="买入时间" min-width="150">
          <template #default="{ row }">
            <div class="num">{{ formatDateTime(row.executedAt) }}</div>
            <div class="lot-sub">
              <span>批次 {{ shortLotId(row.id) }}</span>
              <span :class="['lot-status', row.status === 'OPEN' ? 'is-open' : 'is-closed']">
                {{ row.status === 'OPEN' ? '持有中' : '已结清' }}
              </span>
              <span v-if="isFutureLot(row)" class="match-err">晚于卖出时间</span>
            </div>
          </template>
        </el-table-column>
        <el-table-column :label="isFund ? '买入净值' : '买入价'" min-width="96" align="right">
          <template #default="{ row }">
            <span class="num">{{ formatMoney(resolveSellLotPrice(row), trade?.currency, displayPriceDigits) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="剩余 / 原始" min-width="120" align="right">
          <template #default="{ row }">
            <span class="num">{{ formatQuantity(row.remainingQty, isFund) }} / {{ formatQuantity(row.originalQty, isFund) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="关联数量" width="136">
          <template #default="{ row }">
            <el-input
              size="small"
              :inputmode="allowDecimalQty ? 'decimal' : 'numeric'"
              :model-value="getLotInputQty(row.id)"
              :disabled="saving || isFutureLot(row)"
              :placeholder="`≤ ${normalizeQtyString(row.originalQty)}`"
              @update:model-value="(val: unknown) => updateLotQty(row, String(val))"
            />
          </template>
        </el-table-column>
      </el-table>

      <div v-else class="edit-matches-mobile">
        <article v-for="row in orderedLots" :key="row.id" :class="['m-lot-card', { 'is-checked': isLotChecked(row.id) }]">
          <div class="m-lot-top">
            <el-checkbox
              :model-value="isLotChecked(row.id)"
              :disabled="saving || isFutureLot(row)"
              @change="(val: unknown) => toggleLot(row, Boolean(val))"
            >
              <strong class="num">{{ formatMoney(resolveSellLotPrice(row), trade?.currency, displayPriceDigits) }}</strong>
            </el-checkbox>
            <span class="lot-sub num">{{ formatDateTime(row.executedAt) }}</span>
          </div>
          <div class="m-lot-meta lot-sub">
            <span>剩余 {{ formatQuantity(row.remainingQty, isFund) }} / 原始 {{ formatQuantity(row.originalQty, isFund) }} {{ unitLabel }}</span>
            <span :class="['lot-status', row.status === 'OPEN' ? 'is-open' : 'is-closed']">
              {{ row.status === 'OPEN' ? '持有中' : '已结清' }}
            </span>
            <span v-if="isFutureLot(row)" class="match-err">晚于卖出时间</span>
          </div>
          <el-input
            size="small"
            :inputmode="allowDecimalQty ? 'decimal' : 'numeric'"
            :model-value="getLotInputQty(row.id)"
            :disabled="saving || isFutureLot(row)"
            :placeholder="`关联数量（最多 ${normalizeQtyString(row.originalQty)}）`"
            @update:model-value="(val: unknown) => updateLotQty(row, String(val))"
          />
        </article>
      </div>
      <p class="muted edit-matches-hint">保存修改后请点击「重新计算」刷新各买入批次剩余量与收益；若修改了成交数量但未改关联批次，重算时将按最低优先自动重配。</p>
    </section>

    <p class="muted">保存后持仓与收益需要手动刷新；已有显式止盈目标请在重新计算后核对。</p>
    <template #footer><el-button :disabled="saving" @click="visible = false">取消</el-button><el-button type="primary" :loading="saving" @click="submit">保存修改</el-button></template>
  </el-dialog>
</template>

<style>
.edit-trade-dialog { max-height: 90vh; display: flex; flex-direction: column; }
.edit-trade-dialog .el-dialog__body { min-height: 0; overflow-y: auto; }
.edit-trade-dialog .el-dialog__header, .edit-trade-dialog .el-dialog__footer { flex-shrink: 0; }
.edit-matches-section { margin: 12px 0; padding: 12px; border: 1px solid var(--el-border-color-lighter); border-radius: 8px; background: var(--el-fill-color-blank); }
.edit-matches-header { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 8px; }
.edit-matches-title { font-size: 13px; color: var(--el-text-color-primary); }
.edit-matches-badge { margin-left: 6px; padding: 1px 6px; border-radius: 999px; font-size: 11px; background: var(--el-color-primary-light-9); color: var(--el-color-primary); }
.edit-matches-actions { display: flex; align-items: center; gap: 6px; }
.edit-matches-stats { display: flex; flex-wrap: wrap; gap: 12px; font-size: 12px; color: var(--el-text-color-secondary); margin-bottom: 8px; }
.edit-matches-stats em { font-style: normal; margin-left: 4px; }
.match-ok { color: var(--el-color-success); }
.match-warn { color: var(--el-color-warning); }
.match-err { color: var(--el-color-danger); }
.lot-sub { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; font-size: 11px; color: var(--el-text-color-secondary); }
.lot-status { padding: 0 5px; border-radius: 4px; font-size: 11px; }
.lot-status.is-open { background: var(--el-color-success-light-9); color: var(--el-color-success); }
.lot-status.is-closed { background: var(--el-fill-color-light); color: var(--el-text-color-secondary); }
.edit-matches-mobile { display: flex; flex-direction: column; gap: 8px; max-height: 260px; overflow-y: auto; }
.m-lot-card { padding: 8px 10px; border: 1px solid var(--el-border-color-lighter); border-radius: 6px; display: flex; flex-direction: column; gap: 6px; }
.m-lot-card.is-checked { border-color: var(--el-color-primary-light-5); background: var(--el-color-primary-light-9); }
.m-lot-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.edit-matches-hint { margin: 8px 0 0; font-size: 12px; }
</style>
