<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api/client'
import type { StrategyRow } from '../api/types'
import { useAccountsStore } from '../stores/accounts'
import {
  calculateAccountTradeFees,
  formatAccountFeeSummary,
  hasConfiguredCnFeeRates,
} from '../utils/accountFees'
import { quantityUnit } from '../utils/format'
import { findBestBuyStrategyRow, formatStrategyRowOptionLabel } from '../utils/strategyMatch'
import { nowBeijingPickerValue, toAwareBeijingIso } from '../utils/time'
import { useViewport } from '../utils/viewport'

const props = defineProps<{
  securityId: string
  accountId?: string
  currency?: string
  isFund?: boolean
  initialPrice?: string
  initialQty?: string
  initialStrategyRowId?: string | null
}>()
const emit = defineEmits<{ saved: [] }>()
const visible = defineModel<boolean>({ default: false })
const accountsStore = useAccountsStore()
const { isMobile } = useViewport()
const saving = ref(false)
const isUS = computed(() => props.currency === 'USD')
const allowDecimalQty = computed(() => Boolean(props.isFund) || isUS.value)
const showStampDuty = computed(() => !isUS.value && !props.isFund)
const currencySymbol = computed(() => (isUS.value ? '$' : '¥'))
const unitLabel = computed(() => quantityUnit(props.isFund))
const targetAccount = computed(() => {
  const targetId = props.accountId || accountsStore.activeAccountId
  return accountsStore.accounts.find((item) => item.id === targetId) ?? accountsStore.activeAccount
})
const feeSummaryText = computed(() =>
  showStampDuty.value ? formatAccountFeeSummary(targetAccount.value) : '',
)
const hasAccountFeeConfig = computed(() =>
  showStampDuty.value && hasConfiguredCnFeeRates(targetAccount.value),
)
const manualFeeOverride = reactive({
  commission: false,
  stampDuty: false,
})
const hasManualFeeOverride = computed(() => manualFeeOverride.commission || manualFeeOverride.stampDuty)
const form = reactive({
  qty: '',
  price: '',
  executedAt: nowBeijingPickerValue(),
  commission: '',
  stampDuty: '',
  transferFee: '',
  otherFee: '',
})

const strategyRows = ref<StrategyRow[]>([])
const loadingStrategyRows = ref(false)
const selectedStrategyRowId = ref<string>('')
const userTouchedStrategy = ref(false)
let strategyLoadGeneration = 0

/** 当前标的待执行（PENDING）的策略档位列表。 */
const pendingStrategyRows = computed(() =>
  strategyRows.value.filter((row) => row.status === 'PENDING'),
)

/** 将可选数值规范为输入框字符串，剔除多余尾随零。 */
function formatPrefillNumber(raw: string | undefined): string {
  if (!raw) return ''
  const trimmed = raw.trim()
  if (!trimmed) return ''
  const num = Number(trimmed)
  return Number.isFinite(num) && num > 0 ? String(num) : ''
}

/** 按当前输入买入价在待执行策略档位中自动预选 ±5% 内最接近的一档。 */
function autoSelectBuyStrategyRow(): void {
  if (userTouchedStrategy.value) return
  const matched = findBestBuyStrategyRow(pendingStrategyRows.value, form.price)
  selectedStrategyRowId.value = matched?.id ?? ''
}

/** 异步拉取当前标的的买卖策略档位，并用代次避免切换串台。 */
async function loadStrategyRows(): Promise<void> {
  if (!props.securityId) {
    strategyRows.value = []
    return
  }
  const gen = ++strategyLoadGeneration
  loadingStrategyRows.value = true
  try {
    const rows = await api.strategyRows(props.securityId)
    if (gen !== strategyLoadGeneration || !visible.value) return
    strategyRows.value = rows
    if (props.initialStrategyRowId) {
      const exists = rows.some(
        (row) => row.id === props.initialStrategyRowId && row.status === 'PENDING',
      )
      if (exists) {
        selectedStrategyRowId.value = props.initialStrategyRowId
        userTouchedStrategy.value = true
        return
      }
    }
    autoSelectBuyStrategyRow()
  } catch {
    if (gen === strategyLoadGeneration) {
      strategyRows.value = []
    }
  } finally {
    if (gen === strategyLoadGeneration) {
      loadingStrategyRows.value = false
    }
  }
}

/** 记录用户手动调整过关联策略选择，避免后续价格输入覆盖用户意愿。 */
function handleStrategySelectChange(): void {
  userTouchedStrategy.value = true
}

/** 按当前账户 A 股费率自动计算并回填未被手工锁定的佣金与印花税。 */
function applyAutoFees(): void {
  const result = calculateAccountTradeFees({
    account: targetAccount.value,
    side: 'BUY',
    qty: form.qty,
    price: form.price,
    isFund: props.isFund,
  })
  if (!result.applicable || !result.hasRateConfig) return
  if (!manualFeeOverride.commission) {
    form.commission = result.commission
  }
  if (!manualFeeOverride.stampDuty) {
    form.stampDuty = result.stampDuty
  }
}

/** 记录用户手工编辑了买入佣金或印花税，锁定对应字段不被自动覆盖。 */
function markFeeManuallyEdited(field: 'commission' | 'stampDuty'): void {
  manualFeeOverride[field] = true
}

/** 解除手工费用覆盖锁定并按当前账户费率重新计算佣金与印花税。 */
function resetAutoFees(): void {
  manualFeeOverride.commission = false
  manualFeeOverride.stampDuty = false
  applyAutoFees()
}

watch(visible, (open) => {
  if (open) {
    form.executedAt = nowBeijingPickerValue()
    form.qty = formatPrefillNumber(props.initialQty)
    form.price = formatPrefillNumber(props.initialPrice)
    form.commission = ''
    form.stampDuty = ''
    form.transferFee = ''
    form.otherFee = ''
    manualFeeOverride.commission = false
    manualFeeOverride.stampDuty = false
    selectedStrategyRowId.value = ''
    userTouchedStrategy.value = Boolean(props.initialStrategyRowId)
    applyAutoFees()
    void loadStrategyRows()
  }
})

watch(
  () => [form.qty, form.price, targetAccount.value, props.isFund] as const,
  () => {
    if (visible.value) {
      applyAutoFees()
    }
  },
)

watch(
  () => form.price,
  () => {
    if (visible.value) {
      autoSelectBuyStrategyRow()
    }
  },
)

/** 提交买入成交记录，若有选中策略档位则同步流转为已买入，成功后通知父组件刷新。 */
async function submit() {
  saving.value = true
  try {
    await api.buy({
      accountId: props.accountId,
      securityId: props.securityId,
      qty: form.qty,
      price: form.price,
      executedAt: toAwareBeijingIso(form.executedAt),
      commission: form.commission || '0',
      stampDuty: form.stampDuty || '0',
      transferFee: form.transferFee || '0',
      otherFee: form.otherFee || '0',
      clientRequestId: crypto.randomUUID(),
      strategyRowId: selectedStrategyRowId.value || undefined,
    })
    ElMessage.success(
      selectedStrategyRowId.value ? '买入已记账，关联策略已标记为已买入' : '买入已记账',
    )
    visible.value = false
    emit('saved')
  } catch (error) {
    ElMessage.error(error instanceof Error ? error.message : '买入失败')
  } finally {
    saving.value = false
  }
}
</script>
<template>
  <el-dialog v-model="visible" :title="`录入买入成交（${currency ?? 'CNY'}）`" :width="isMobile ? '94vw' : '480px'">
    <el-form :label-position="isMobile ? 'top' : 'right'" :label-width="isMobile ? undefined : '96px'" class="buy-trade-form">
      <el-form-item :label="isFund ? '确认份额' : '成交数量'"><el-input v-model="form.qty" :inputmode="allowDecimalQty ? 'decimal' : 'numeric'" :placeholder="isFund ? '支持小数份额，如 1234.56' : isUS ? '支持碎股小数，如 0.5' : undefined" /></el-form-item>
      <el-form-item :label="isFund ? '单位净值' : '成交价格'"><el-input v-model="form.price" inputmode="decimal" :placeholder="isFund ? '如 1.2345' : isUS ? '美元单价，如 225.50' : undefined" /></el-form-item>
      <el-form-item v-if="pendingStrategyRows.length > 0" label="关联策略">
        <el-select
          v-model="selectedStrategyRowId"
          clearable
          filterable
          :loading="loadingStrategyRows"
          placeholder="不更新策略（偏差 ±5% 内自动预选）"
          class="strategy-select"
          @change="handleStrategySelectChange"
        >
          <el-option
            v-for="(row, idx) in pendingStrategyRows"
            :key="row.id"
            :label="formatStrategyRowOptionLabel(row, idx, { currencySymbol, unitLabel })"
            :value="row.id"
          />
        </el-select>
        <div class="strategy-hint">提交买入后，所选待执行档位将自动更新为「已买入」</div>
      </el-form-item>
      <el-form-item label="成交时间"><el-date-picker v-model="form.executedAt" type="datetime" value-format="YYYY-MM-DDTHH:mm" /></el-form-item>
      <el-form-item :label="isFund ? '申购费' : '佣金'">
        <el-input v-model="form.commission" inputmode="decimal" placeholder="默认 0" @input="markFeeManuallyEdited('commission')" />
      </el-form-item>
      <el-form-item v-if="showStampDuty" label="印花税">
        <el-input v-model="form.stampDuty" inputmode="decimal" placeholder="默认 0" @input="markFeeManuallyEdited('stampDuty')" />
      </el-form-item>
      <div v-if="feeSummaryText" class="fee-auto-bar">
        <span>已按账户费率自动计算：{{ feeSummaryText }}</span>
        <el-button v-if="hasAccountFeeConfig && hasManualFeeOverride" type="primary" link size="small" @click="resetAutoFees">
          按费率重算
        </el-button>
      </div>
      <el-form-item v-if="!isFund" :label="isUS ? '平台/监管费' : '其他费用'"><el-input v-model="form.otherFee" inputmode="decimal" placeholder="默认 0" /></el-form-item>
    </el-form>
    <template #footer><el-button @click="visible = false">取消</el-button><el-button type="primary" :loading="saving" @click="submit">保存买入</el-button></template>
  </el-dialog>
</template>
<style scoped>
.buy-trade-form :deep(.el-date-editor) { width: 100%; }
.strategy-select { width: 100%; }
.strategy-hint { font-size: 12px; color: var(--el-text-color-secondary); line-height: 1.4; margin-top: 4px; }
.fee-auto-bar { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; margin: -6px 0 12px; padding: 6px 10px; border-radius: 6px; background: var(--el-fill-color-light); font-size: 12px; color: var(--el-text-color-secondary); }
</style>
