<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api/client'
import type {
  Currency,
  TradeImportMatchingMethod,
  TradeImportPreviewItem,
  TradeImportPreviewRead,
} from '../api/types'
import { useAccountsStore } from '../stores/accounts'
import { formatAccountFeeSummary, hasConfiguredCnFeeRates } from '../utils/accountFees'
import {
  formatDateTime,
  formatMoney,
  formatQuantity,
  priceDigits,
  quantityUnit,
  trendClass,
} from '../utils/format'
import { copyTextToClipboard } from '../utils/strategyMarkdown'
import {
  TRADE_CSV_HEADER_LINE,
  TRADE_CSV_OPTIONAL_HEADERS,
  TRADE_CSV_REQUIRED_HEADERS,
  buildSampleTradeCsv,
  downloadTradeCsvTemplate,
  parseTradeCsv,
} from '../utils/tradeCsv'
import { useViewport } from '../utils/viewport'

const props = withDefaults(defineProps<{
  securityId: string
  securitySymbol?: string
  securityLabel?: string
  accountId?: string
  strategyId?: string
  currency?: Currency
  isFund?: boolean
}>(), {
  securitySymbol: '',
  securityLabel: '',
  accountId: '',
  strategyId: undefined,
  currency: 'CNY',
  isFund: false,
})

const emit = defineEmits<{ saved: [] }>()
const visible = defineModel<boolean>({ default: false })

const accountsStore = useAccountsStore()
const { isMobile } = useViewport()

const matchingMethod = ref<TradeImportMatchingMethod>('LOWEST_PRICE')
const rawCsv = ref('')
const showSample = ref(true)
const fileInputRef = ref<HTMLInputElement | null>(null)
const uploadedFileName = ref('')
const previewLoading = ref(false)
const importing = ref(false)
const previewData = ref<TradeImportPreviewRead | null>(null)
const previewSignature = ref('')
const previewError = ref('')

let previewGeneration = 0

const isUS = computed(() => props.currency === 'USD')
const allowDecimalQty = computed(() => Boolean(props.isFund) || isUS.value)
const digits = computed(() => priceDigits(props.isFund, 3))
const unitLabel = computed(() => quantityUnit(props.isFund))
const qtyTarget = computed(() => ({
  currency: props.currency,
  securityType: props.isFund ? 'FUND' : 'STOCK',
}))

const targetAccount = computed(() => {
  const targetId = props.accountId || accountsStore.activeAccountId
  return accountsStore.accounts.find((item) => item.id === targetId) ?? accountsStore.activeAccount
})

const showAutoFeeBanner = computed(() => !isUS.value && !props.isFund)
const hasAccountFeeConfig = computed(() =>
  showAutoFeeBanner.value && hasConfiguredCnFeeRates(targetAccount.value),
)
const feeSummaryText = computed(() =>
  showAutoFeeBanner.value ? formatAccountFeeSummary(targetAccount.value) : '',
)

const sampleCsvText = computed(() =>
  buildSampleTradeCsv({ isFund: props.isFund, isUS: isUS.value }),
)

const parsedCsv = computed(() =>
  parseTradeCsv(rawCsv.value, { allowDecimalQty: allowDecimalQty.value }),
)

const currentSignature = computed(() =>
  JSON.stringify([
    props.securityId,
    props.accountId || targetAccount.value?.id || '',
    props.strategyId ?? '',
    matchingMethod.value,
    rawCsv.value,
  ]),
)

const isPreviewFresh = computed(() =>
  previewData.value !== null && previewSignature.value === currentSignature.value,
)

const canRequestPreview = computed(() =>
  Boolean(props.securityId)
  && Boolean(props.accountId || targetAccount.value?.id)
  && parsedCsv.value.rows.length > 0
  && parsedCsv.value.errors.length === 0
  && !previewLoading.value
  && !importing.value,
)

const canCommitImport = computed(() =>
  isPreviewFresh.value
  && Boolean(previewData.value?.canImport)
  && parsedCsv.value.errors.length === 0
  && !previewLoading.value
  && !importing.value,
)

/** 清空旧试算结果与报错状态，避免过期试算被误提交。 */
function resetPreviewState(): void {
  previewGeneration += 1
  previewData.value = null
  previewSignature.value = ''
  previewError.value = ''
}

/** 弹窗打开时重置全部表单、文件与试算状态。 */
function resetDialogState(): void {
  matchingMethod.value = 'LOWEST_PRICE'
  rawCsv.value = ''
  uploadedFileName.value = ''
  showSample.value = true
  resetPreviewState()
}

/** 触发隐藏的文件选择器，读取本地 .csv 文件。 */
function triggerFileUpload(): void {
  fileInputRef.value?.click()
}

/** 处理用户选中的 CSV 文件，读取文本并自动触发服务端试算预览。 */
async function handleFileSelected(event: Event): Promise<void> {
  const input = event.target as HTMLInputElement | null
  const file = input?.files?.[0]
  if (!file) return
  try {
    const content = await file.text()
    uploadedFileName.value = file.name
    rawCsv.value = content
    resetPreviewState()
    if (parsedCsv.value.rows.length > 0 && parsedCsv.value.errors.length === 0) {
      await runPreview()
    }
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '读取 CSV 文件失败')
  } finally {
    if (input) input.value = ''
  }
}

/** 一键下载带 UTF-8 BOM 的标准示例 CSV 模板文件。 */
function handleDownloadTemplate(): void {
  downloadTradeCsvTemplate(props.securitySymbol || 'stock', sampleCsvText.value)
  ElMessage.success('已下载 CSV 模板文件')
}

/** 一键复制示例 CSV 文本到剪贴板，便于粘贴到表格或文本编辑器。 */
async function handleCopySample(): Promise<void> {
  const ok = await copyTextToClipboard(sampleCsvText.value)
  if (ok) {
    ElMessage.success('已复制示例 CSV')
  } else {
    showSample.value = true
    ElMessage.warning('自动复制受限，已展开示例内容，请手动复制')
  }
}

/** 将示例 CSV 填入输入框并立即试算，便于快速体验导入流程与费率计算。 */
async function handleFillSample(): Promise<void> {
  uploadedFileName.value = ''
  rawCsv.value = sampleCsvText.value
  resetPreviewState()
  if (parsedCsv.value.rows.length > 0 && parsedCsv.value.errors.length === 0) {
    await runPreview()
  }
}

/** 请求后端只读试算接口，计算每笔自动费率与卖出配对结果并丢弃过期响应。 */
async function runPreview(): Promise<void> {
  const resolvedAccountId = props.accountId || targetAccount.value?.id
  if (!props.securityId || !resolvedAccountId) {
    ElMessage.warning('当前缺少有效的账户或证券信息')
    return
  }
  if (parsedCsv.value.errors.length > 0) {
    ElMessage.warning('CSV 存在格式错误，请先修正后再试算')
    return
  }
  if (parsedCsv.value.rows.length === 0) {
    ElMessage.warning('请先上传 CSV 文件或粘贴交易数据')
    return
  }

  const generation = ++previewGeneration
  const signature = currentSignature.value
  previewLoading.value = true
  previewError.value = ''
  previewData.value = null
  previewSignature.value = ''

  try {
    const result = await api.previewImportTrades(props.securityId, {
      accountId: resolvedAccountId,
      strategyId: props.strategyId,
      matchingMethod: matchingMethod.value,
      rows: parsedCsv.value.rows,
    })
    if (generation !== previewGeneration || !visible.value) return
    previewData.value = result
    previewSignature.value = signature
  } catch (cause) {
    if (generation === previewGeneration) {
      previewError.value = cause instanceof Error ? cause.message : '导入试算失败'
    }
  } finally {
    if (generation === previewGeneration) {
      previewLoading.value = false
    }
  }
}

/** 提交已通过试算的批量交易导入请求，成功后通知父组件刷新持仓与流水。 */
async function handleConfirmImport(): Promise<void> {
  if (!canCommitImport.value) {
    ElMessage.warning('输入已变化或尚未通过试算，请先重新试算')
    return
  }
  const resolvedAccountId = props.accountId || targetAccount.value?.id
  if (!props.securityId || !resolvedAccountId) return

  importing.value = true
  try {
    const result = await api.importTrades(props.securityId, {
      accountId: resolvedAccountId,
      strategyId: props.strategyId,
      matchingMethod: matchingMethod.value,
      rows: parsedCsv.value.rows,
    })
    ElMessage.success(
      `导入成功：共写入 ${result.importedCount} 笔交易（买入 ${result.buyCount} 笔，卖出 ${result.sellCount} 笔）`,
    )
    visible.value = false
    emit('saved')
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '导入失败，已整批回滚')
  } finally {
    importing.value = false
  }
}

/** 格式化单笔卖出在预览表中的配对批次摘要文本。 */
function formatMatchSummary(item: TradeImportPreviewItem): string {
  if (item.side !== 'SELL') return '新建买入批次'
  if (item.matches.length === 0) return '—'
  return item.matches
    .map((match) => {
      const priceText = formatMoney(match.buyPrice, props.currency, digits.value)
      const qtyText = formatQuantity(match.matchedQty, qtyTarget.value)
      const sourceText = match.sourceRowNumber ? `第${match.sourceRowNumber}行` : '已有批'
      return `${priceText}×${qtyText}(${sourceText})`
    })
    .join(' + ')
}

watch(visible, (open) => {
  if (open) {
    resetDialogState()
  } else {
    previewGeneration += 1
  }
})

watch(rawCsv, () => {
  if (previewSignature.value && previewSignature.value !== currentSignature.value) {
    resetPreviewState()
  }
})

watch(matchingMethod, () => {
  if (!visible.value) return
  if (previewSignature.value && previewSignature.value !== currentSignature.value) {
    resetPreviewState()
    if (parsedCsv.value.rows.length > 0 && parsedCsv.value.errors.length === 0) {
      void runPreview()
    }
  }
})
</script>

<template>
  <el-dialog
    v-model="visible"
    :title="`导入交易（CSV）${securityLabel ? ` · ${securityLabel}` : ''}`"
    :width="isMobile ? '94vw' : '880px'"
    top="5vh"
    destroy-on-close
  >
    <div class="import-dialog-body">
      <div class="context-bar">
        <div class="context-meta">
          <span>目标账户：<strong>{{ targetAccount?.name ?? '未选择' }}</strong>（{{ currency }}）</span>
          <span v-if="showAutoFeeBanner && hasAccountFeeConfig" class="fee-tag">
            自动费率：{{ feeSummaryText }}
          </span>
          <span v-else-if="showAutoFeeBanner" class="fee-tag is-muted">
            当前 CNY 账户未配置费率（默认 0，可在账户设置中配置或 CSV 显式指定）
          </span>
          <span v-else class="fee-tag is-muted">
            {{ isFund ? '场外基金' : '美股' }}不适用 A 股自动费率（CSV 费用列留空默认 0）
          </span>
        </div>
        <div class="strategy-row">
          <span class="strategy-label">卖出匹配策略</span>
          <el-radio-group v-model="matchingMethod" size="small">
            <el-radio-button value="LOWEST_PRICE">最低优先</el-radio-button>
            <el-radio-button value="HIGHEST_PRICE">最高优先</el-radio-button>
          </el-radio-group>
          <span class="strategy-hint">
            {{
              matchingMethod === 'LOWEST_PRICE'
                ? '按买入价从低到高优先扣减（同价按最近买入优先）'
                : '按买入价从高到低优先扣减（同价按最近买入优先）'
            }}
          </span>
        </div>
      </div>

      <section class="template-box">
        <div class="template-head">
          <div class="template-title-wrap">
            <strong>CSV 表头与示例</strong>
            <el-button link type="primary" size="small" @click="showSample = !showSample">
              {{ showSample ? '收起示例 ▴' : '展开示例 ▾' }}
            </el-button>
          </div>
          <div class="template-actions">
            <el-button size="small" @click="handleDownloadTemplate">下载模板</el-button>
            <el-button size="small" @click="handleCopySample">复制示例</el-button>
            <el-button size="small" type="primary" plain @click="handleFillSample">填入示例</el-button>
            <el-button size="small" type="primary" @click="triggerFileUpload">上传 CSV 文件</el-button>
            <input
              ref="fileInputRef"
              type="file"
              accept=".csv,text/csv"
              class="sr-only-input"
              @change="handleFileSelected"
            >
          </div>
        </div>
        <div class="header-guide">
          <div class="header-group">
            <span class="header-label">必填表头：</span>
            <el-tag v-for="col in TRADE_CSV_REQUIRED_HEADERS" :key="col" size="small" type="danger" effect="plain">
              {{ col }}
            </el-tag>
          </div>
          <div class="header-group">
            <span class="header-label">可选表头：</span>
            <el-tag v-for="col in TRADE_CSV_OPTIONAL_HEADERS" :key="col" size="small" type="info" effect="plain">
              {{ col }}
            </el-tag>
          </div>
          <p class="header-tip">
            费用列（佣金/印花税/过户费/其他费用）可省略或留空，导入时自动按账户费率计算；若填写数值则优先使用 CSV 填写值。仅支持追加导入（成交时间不得早于该标的已有最新交易）。
          </p>
        </div>
        <pre v-if="showSample" class="sample-code">{{ sampleCsvText }}</pre>
      </section>

      <section class="editor-box">
        <div class="editor-head">
          <span class="editor-title">
            CSV 数据内容
            <span v-if="uploadedFileName" class="file-badge">已载入：{{ uploadedFileName }}</span>
            <span v-else-if="parsedCsv.rows.length > 0" class="file-badge">已解析 {{ parsedCsv.rows.length }} 笔</span>
          </span>
          <div class="editor-ops">
            <el-button v-if="rawCsv" link size="small" @click="rawCsv = ''; uploadedFileName = ''; resetPreviewState()">清空</el-button>
            <el-button
              size="small"
              type="primary"
              :disabled="!canRequestPreview"
              :loading="previewLoading"
              @click="runPreview"
            >
              解析并试算费率与配对
            </el-button>
          </div>
        </div>
        <el-input
          v-model="rawCsv"
          type="textarea"
          :rows="isMobile ? 5 : 6"
          :placeholder="`请上传 .csv 文件或直接粘贴 CSV 内容，首行为表头：\n${TRADE_CSV_HEADER_LINE}`"
        />
      </section>

      <el-alert
        v-if="parsedCsv.errors.length > 0"
        type="error"
        :closable="false"
        show-icon
        title="CSV 格式校验未通过，请修正以下问题"
      >
        <ul class="error-list">
          <li v-for="(err, idx) in parsedCsv.errors" :key="`parse-${idx}`">{{ err.message }}</li>
        </ul>
      </el-alert>

      <el-alert
        v-if="previewError"
        type="error"
        :closable="false"
        show-icon
        :title="previewError"
      />

      <el-alert
        v-if="isPreviewFresh && previewData && previewData.errors.length > 0"
        type="error"
        :closable="false"
        show-icon
        title="试算校验未通过（不可导入，请修正后重试）"
      >
        <ul class="error-list">
          <li v-for="(err, idx) in previewData.errors" :key="`srv-${idx}`">{{ err.message }}</li>
        </ul>
      </el-alert>

      <section v-if="isPreviewFresh && previewData" class="preview-box">
        <div :class="['summary-grid', { 'is-mobile': isMobile }]">
          <div class="summary-card">
            <span class="summary-label">待导入笔数</span>
            <strong class="num">{{ previewData.summary.totalCount }} 笔</strong>
            <span class="summary-sub">买 {{ previewData.summary.buyCount }} / 卖 {{ previewData.summary.sellCount }}</span>
          </div>
          <div class="summary-card">
            <span class="summary-label">自动/合计费用</span>
            <strong class="num">{{ formatMoney(previewData.summary.totalFees, currency) }}</strong>
            <span class="summary-sub">{{ previewData.feeAutoApplicable ? '已按账户费率计算' : '无自动费率' }}</span>
          </div>
          <div class="summary-card">
            <span class="summary-label">预计已实现收益</span>
            <strong :class="['num', trendClass(previewData.summary.realizedPnl)]">
              {{ formatMoney(previewData.summary.realizedPnl, currency) }}
            </strong>
            <span class="summary-sub">{{ previewData.matchingMethod === 'HIGHEST_PRICE' ? '最高优先' : '最低优先' }}</span>
          </div>
          <div class="summary-card">
            <span class="summary-label">导入后期末持仓</span>
            <strong class="num">{{ formatQuantity(previewData.summary.endingQty, qtyTarget) }} {{ unitLabel }}</strong>
            <span class="summary-sub">仅追加模式</span>
          </div>
        </div>

        <el-table
          v-if="!isMobile"
          :data="previewData.items"
          size="small"
          max-height="260"
          class="preview-table"
        >
          <el-table-column label="行" width="52" align="center">
            <template #default="{ row }"><span class="num">#{{ row.rowNumber }}</span></template>
          </el-table-column>
          <el-table-column label="成交时间" min-width="148">
            <template #default="{ row }"><span class="num">{{ formatDateTime(row.executedAt) }}</span></template>
          </el-table-column>
          <el-table-column label="方向" width="66" align="center">
            <template #default="{ row }">
              <el-tag :type="row.side === 'BUY' ? 'danger' : 'success'" size="small">
                {{ row.side === 'BUY' ? '买入' : '卖出' }}
              </el-tag>
            </template>
          </el-table-column>
          <el-table-column label="成交价 × 数量" min-width="145">
            <template #default="{ row }">
              <span class="num">
                {{ formatMoney(row.price, currency, digits) }} × {{ formatQuantity(row.qty, qtyTarget) }}
              </span>
            </template>
          </el-table-column>
          <el-table-column label="费用明细" min-width="165">
            <template #default="{ row }">
              <div class="fee-cell num">
                <strong>{{ formatMoney(row.feesTotal, currency) }}</strong>
                <span class="fee-sub">
                  佣 {{ formatMoney(row.commission, currency) }}<em v-if="row.commissionAuto" class="auto-badge">自动</em>
                  <template v-if="Number(row.stampDuty) > 0 || row.stampDutyAuto">
                    · 税 {{ formatMoney(row.stampDuty, currency) }}<em v-if="row.stampDutyAuto" class="auto-badge">自动</em>
                  </template>
                  <template v-if="Number(row.transferFee) > 0">
                    · 过 {{ formatMoney(row.transferFee, currency) }}
                  </template>
                  <template v-if="Number(row.otherFee) > 0">
                    · 他 {{ formatMoney(row.otherFee, currency) }}
                  </template>
                </span>
              </div>
            </template>
          </el-table-column>
          <el-table-column label="配对 / 收益" min-width="180">
            <template #default="{ row }">
              <div class="match-cell">
                <span class="match-text num">{{ formatMatchSummary(row) }}</span>
                <span
                  v-if="row.realizedPnl !== null"
                  :class="['pnl-text', 'num', trendClass(row.realizedPnl)]"
                >
                  收益 {{ formatMoney(row.realizedPnl, currency) }}
                </span>
              </div>
            </template>
          </el-table-column>
        </el-table>

        <div v-else class="m-import-list">
          <article v-for="item in previewData.items" :key="`${item.orderIndex}-${item.rowNumber}`" class="m-import-item">
            <div class="m-import-top">
              <div class="m-import-left">
                <span class="row-num num">#{{ item.rowNumber }}</span>
                <el-tag :type="item.side === 'BUY' ? 'danger' : 'success'" size="small">
                  {{ item.side === 'BUY' ? '买入' : '卖出' }}
                </el-tag>
                <strong class="num">
                  {{ formatMoney(item.price, currency, digits) }} × {{ formatQuantity(item.qty, qtyTarget) }}
                </strong>
              </div>
              <span class="m-import-time num">{{ formatDateTime(item.executedAt) }}</span>
            </div>
            <div class="m-import-meta num">
              <span>费用 {{ formatMoney(item.feesTotal, currency) }}（佣 {{ formatMoney(item.commission, currency) }}{{ item.commissionAuto ? '·自动' : '' }} / 税 {{ formatMoney(item.stampDuty, currency) }}{{ item.stampDutyAuto ? '·自动' : '' }}）</span>
              <span v-if="item.side === 'SELL'" class="m-import-match">{{ formatMatchSummary(item) }}</span>
              <span v-if="item.realizedPnl !== null" :class="trendClass(item.realizedPnl)">
                收益 {{ formatMoney(item.realizedPnl, currency) }}
              </span>
            </div>
          </article>
        </div>
      </section>
    </div>

    <template #footer>
      <el-button :disabled="importing" @click="visible = false">取消</el-button>
      <el-button
        type="primary"
        :disabled="!canCommitImport"
        :loading="importing"
        @click="handleConfirmImport"
      >
        确认导入{{ previewData?.canImport ? ` (${previewData.summary.totalCount} 笔)` : '' }}
      </el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.import-dialog-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-height: 72vh;
  overflow-y: auto;
  padding-right: 2px;
}

.context-bar {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--el-fill-color-light);
}

.context-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 14px;
  font-size: 13px;
}

.fee-tag {
  font-size: 12px;
  color: var(--el-color-primary);
}

.fee-tag.is-muted {
  color: var(--el-text-color-secondary);
}

.strategy-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
}

.strategy-label {
  font-size: 13px;
  font-weight: 600;
  color: var(--el-text-color-primary);
}

.strategy-hint {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.template-box {
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.template-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.template-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
}

.template-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.sr-only-input {
  display: none;
}

.header-guide {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.header-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.header-label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.header-tip {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--el-text-color-secondary);
}

.sample-code {
  margin: 0;
  padding: 8px 10px;
  border-radius: 6px;
  background: var(--el-fill-color-lighter);
  font-size: 12px;
  line-height: 1.55;
  overflow-x: auto;
  white-space: pre;
}

.editor-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.editor-head {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}

.editor-title {
  font-size: 13px;
  font-weight: 600;
  display: flex;
  align-items: center;
  gap: 8px;
}

.file-badge {
  font-weight: 400;
  font-size: 12px;
  color: var(--el-color-primary);
}

.editor-ops {
  display: flex;
  align-items: center;
  gap: 8px;
}

.error-list {
  margin: 4px 0 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.55;
}

.preview-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.summary-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}

.summary-grid.is-mobile {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.summary-card {
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid var(--el-border-color-lighter);
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.summary-label {
  font-size: 12px;
  color: var(--el-text-color-secondary);
}

.summary-sub {
  font-size: 11px;
  color: var(--el-text-color-secondary);
}

.fee-cell,
.match-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.fee-sub,
.match-text {
  font-size: 12px;
  color: var(--el-text-color-secondary);
  word-break: break-all;
}

.auto-badge {
  font-style: normal;
  margin-left: 2px;
  padding: 0 3px;
  border-radius: 3px;
  font-size: 10px;
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary);
}

.pnl-text {
  font-size: 12px;
  font-weight: 600;
}

.m-import-list {
  display: flex;
  flex-direction: column;
  border: 1px solid var(--el-border-color-lighter);
  border-radius: 8px;
  overflow: hidden;
}

.m-import-item {
  padding: 8px 10px;
  border-bottom: 1px solid var(--el-border-color-lighter);
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.m-import-item:last-child {
  border-bottom: none;
}

.m-import-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.m-import-left {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
}

.row-num {
  font-size: 11px;
  color: var(--el-text-color-secondary);
}

.m-import-time {
  font-size: 11px;
  color: var(--el-text-color-secondary);
}

.m-import-meta {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
  color: var(--el-text-color-secondary);
  word-break: break-all;
}

.m-import-match {
  color: var(--el-text-color-regular);
}
</style>
