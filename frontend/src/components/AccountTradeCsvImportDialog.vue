<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { api } from '../api/client'
import type {
  AccountTradeImportPreviewItem,
  AccountTradeImportPreviewRead,
  AccountTradeImportSecuritySummary,
  Currency,
  TradeImportMatchingMethod,
} from '../api/types'
import { useAccountsStore } from '../stores/accounts'
import { formatAccountFeeSummary, hasConfiguredCnFeeRates } from '../utils/accountFees'
import {
  formatDateTime,
  formatMoney,
  formatQuantity,
  isFundSecurity,
  priceDigits,
  quantityUnit,
  trendClass,
} from '../utils/format'
import { copyTextToClipboard } from '../utils/strategyMarkdown'
import {
  ACCOUNT_TRADE_CSV_HEADER_LINE,
  ACCOUNT_TRADE_CSV_OPTIONAL_HEADERS,
  ACCOUNT_TRADE_CSV_REQUIRED_HEADERS,
  buildSampleAccountTradeCsv,
  downloadAccountTradeCsvTemplate,
  parseAccountTradeCsv,
} from '../utils/tradeCsv'
import { useViewport } from '../utils/viewport'

const props = withDefaults(defineProps<{
  defaultAccountId?: string
}>(), {
  defaultAccountId: '',
})

const emit = defineEmits<{ saved: [accountId: string] }>()
const visible = defineModel<boolean>({ default: false })

const accountsStore = useAccountsStore()
const { isMobile } = useViewport()

const selectedAccountId = ref('')
const matchingMethod = ref<TradeImportMatchingMethod>('LOWEST_PRICE')
const rawCsv = ref('')
const showSample = ref(true)
const fileInputRef = ref<HTMLInputElement | null>(null)
const uploadedFileName = ref('')
const previewLoading = ref(false)
const importing = ref(false)
const previewData = ref<AccountTradeImportPreviewRead | null>(null)
const previewSignature = ref('')
const previewError = ref('')

let previewGeneration = 0

const targetAccount = computed(() => {
  const id = selectedAccountId.value
  return accountsStore.accounts.find((item) => item.id === id) ?? accountsStore.activeAccount ?? accountsStore.accounts[0]
})

const currency = computed<Currency>(() => targetAccount.value?.currency ?? 'CNY')
const isUSAccount = computed(() => currency.value === 'USD')
const hasAccountFeeConfig = computed(() =>
  !isUSAccount.value && hasConfiguredCnFeeRates(targetAccount.value),
)
const feeSummaryText = computed(() =>
  !isUSAccount.value ? formatAccountFeeSummary(targetAccount.value) : '',
)

const sampleCsvText = computed(() =>
  buildSampleAccountTradeCsv({ currency: currency.value }),
)

const parsedCsv = computed(() => parseAccountTradeCsv(rawCsv.value))

const currentSignature = computed(() =>
  JSON.stringify([
    targetAccount.value?.id ?? '',
    matchingMethod.value,
    rawCsv.value,
  ]),
)

const isPreviewFresh = computed(() =>
  previewData.value !== null && previewSignature.value === currentSignature.value,
)

const canRequestPreview = computed(() =>
  Boolean(targetAccount.value?.id)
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

/** 解析弹窗打开时应默认选中的目标账户 ID。 */
function resolveInitialAccountId(): string {
  if (props.defaultAccountId && accountsStore.accounts.some((item) => item.id === props.defaultAccountId)) {
    return props.defaultAccountId
  }
  if (accountsStore.activeAccountId && accountsStore.accounts.some((item) => item.id === accountsStore.activeAccountId)) {
    return accountsStore.activeAccountId
  }
  return accountsStore.accounts[0]?.id ?? ''
}

/** 清空旧试算结果与报错状态，避免过期试算被误提交。 */
function resetPreviewState(): void {
  previewGeneration += 1
  previewData.value = null
  previewSignature.value = ''
  previewError.value = ''
}

/** 弹窗打开时重置表单、文件与试算状态，并回填当前目标账户。 */
function resetDialogState(): void {
  selectedAccountId.value = resolveInitialAccountId()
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

/** 一键下载带 UTF-8 BOM 的账户级标准示例 CSV 模板文件。 */
function handleDownloadTemplate(): void {
  downloadAccountTradeCsvTemplate(targetAccount.value?.name || 'account', sampleCsvText.value)
  ElMessage.success('已下载账户级 CSV 模板文件')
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

/** 将示例 CSV 填入输入框并立即试算，便于快速体验跨多标的导入流程。 */
async function handleFillSample(): Promise<void> {
  uploadedFileName.value = ''
  rawCsv.value = sampleCsvText.value
  resetPreviewState()
  if (parsedCsv.value.rows.length > 0 && parsedCsv.value.errors.length === 0) {
    await runPreview()
  }
}

/** 请求后端只读试算接口，完成证券识别、自动费率计算与按标的卖出配对模拟。 */
async function runPreview(): Promise<void> {
  const resolvedAccountId = targetAccount.value?.id
  if (!resolvedAccountId) {
    ElMessage.warning('请先选择目标资金账户')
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
    const result = await api.previewImportAccountTrades(resolvedAccountId, {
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

/** 提交已通过试算的账户级批量导入请求，成功后关闭弹窗并通知流水页刷新。 */
async function handleConfirmImport(): Promise<void> {
  if (!canCommitImport.value) {
    ElMessage.warning('输入已变化或尚未通过试算，请先重新试算')
    return
  }
  const resolvedAccountId = targetAccount.value?.id
  if (!resolvedAccountId) return

  importing.value = true
  try {
    const result = await api.importAccountTrades(resolvedAccountId, {
      matchingMethod: matchingMethod.value,
      rows: parsedCsv.value.rows,
    })
    const createdHint = result.createdSecurities.length > 0
      ? `，自动建档 ${result.createdSecurities.length} 只新证券`
      : ''
    ElMessage.success(
      `导入成功：共写入 ${result.importedCount} 笔交易（${result.securityCount} 只标的，买入 ${result.buyCount} 笔，卖出 ${result.sellCount} 笔${createdHint}）`,
    )
    visible.value = false
    emit('saved', resolvedAccountId)
  } catch (cause) {
    ElMessage.error(cause instanceof Error ? cause.message : '导入失败，已整批回滚')
  } finally {
    importing.value = false
  }
}

/** 构造单条标的或明细的证券特征对象，用于基金份额/美股碎股与价格精度格式化。 */
function securityMeta(item: { market: string; securityType: string }): {
  market: string
  securityType: string
  currency: Currency
} {
  return {
    market: item.market,
    securityType: item.securityType,
    currency: currency.value,
  }
}

/** 判断标的汇总项或明细项是否为场外基金。 */
function isItemFund(item: { market: string; securityType: string }): boolean {
  return isFundSecurity(securityMeta(item))
}

/** 格式化标的展示标题（市场:代码 + 名称）。 */
function formatSecurityTitle(item: Pick<AccountTradeImportSecuritySummary, 'market' | 'symbol' | 'name'>): string {
  const code = `${item.market}:${item.symbol}`
  return item.name && item.name !== item.symbol ? `${code} ${item.name}` : code
}

/** 格式化单笔卖出在预览表中的配对批次摘要文本。 */
function formatMatchSummary(item: AccountTradeImportPreviewItem): string {
  if (item.side !== 'SELL') return '新建买入批次'
  if (item.matches.length === 0) return '—'
  const meta = securityMeta(item)
  const itemDigits = priceDigits(isItemFund(item), 3)
  return item.matches
    .map((match) => {
      const priceText = formatMoney(match.buyPrice, currency.value, itemDigits)
      const qtyText = formatQuantity(match.matchedQty, meta)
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

watch([selectedAccountId, matchingMethod], () => {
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
    title="导入账户交易流水（CSV）"
    :width="isMobile ? '94vw' : '960px'"
    top="4vh"
    destroy-on-close
  >
    <div class="import-dialog-body">
      <div class="context-bar">
        <div class="account-row">
          <span class="field-label">目标账户</span>
          <el-select
            v-model="selectedAccountId"
            size="small"
            :style="{ width: isMobile ? '100%' : '220px' }"
            placeholder="选择资金账户"
          >
            <el-option
              v-for="account in accountsStore.accounts"
              :key="account.id"
              :label="`${account.name} (${account.currency})`"
              :value="account.id"
            />
          </el-select>
          <span v-if="!isUSAccount && hasAccountFeeConfig" class="fee-tag">
            自动费率：{{ feeSummaryText }}（场外基金默认 0）
          </span>
          <span v-else-if="!isUSAccount" class="fee-tag is-muted">
            当前 CNY 账户未配置费率（留空默认 0，可在账户设置配置或 CSV 显式指定）
          </span>
          <span v-else class="fee-tag is-muted">
            USD 账户不适用 A 股自动费率（CSV 费用列留空默认 0）
          </span>
        </div>
        <div class="strategy-row">
          <span class="field-label">卖出匹配策略</span>
          <el-radio-group v-model="matchingMethod" size="small">
            <el-radio-button value="LOWEST_PRICE">最低优先</el-radio-button>
            <el-radio-button value="HIGHEST_PRICE">最高优先</el-radio-button>
          </el-radio-group>
          <span class="strategy-hint">
            {{
              matchingMethod === 'LOWEST_PRICE'
                ? '整批标的均按买入价从低到高优先扣减（同价按最近买入优先）'
                : '整批标的均按买入价从高到低优先扣减（同价按最近买入优先）'
            }}
          </span>
        </div>
      </div>

      <section class="template-box">
        <div class="template-head">
          <div class="template-title-wrap">
            <strong>账户级 CSV 表头与示例</strong>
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
            <el-tag v-for="col in ACCOUNT_TRADE_CSV_REQUIRED_HEADERS" :key="col" size="small" type="danger" effect="plain">
              {{ col }}
            </el-tag>
          </div>
          <div class="header-group">
            <span class="header-label">可选表头：</span>
            <el-tag v-for="col in ACCOUNT_TRADE_CSV_OPTIONAL_HEADERS" :key="col" size="small" type="info" effect="plain">
              {{ col }}
            </el-tag>
          </div>
          <p class="header-tip">
            证券代码支持 <code>600519</code>、<code>SH:600519</code>、<code>000001.SZ</code>、<code>OF:005827</code>、<code>US:AAPL</code> 等写法；本地尚不存在的标的将在预览识别并于提交时自动建档。每只标的独立执行仅追加校验，任意行报错将阻断整批导入。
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
              解析并试算
            </el-button>
          </div>
        </div>
        <el-input
          v-model="rawCsv"
          type="textarea"
          :rows="isMobile ? 5 : 6"
          :placeholder="`请上传 .csv 文件或直接粘贴多标的 CSV 内容，首行为表头：\n${ACCOUNT_TRADE_CSV_HEADER_LINE}`"
        />
      </section>

      <el-alert
        v-if="parsedCsv.errors.length > 0"
        type="error"
        :closable="false"
        show-icon
        title="CSV 解析发现格式问题，请修正后重试："
      >
        <ul class="error-list">
          <li v-for="(err, idx) in parsedCsv.errors.slice(0, 12)" :key="`local-${err.rowNumber}-${idx}`">
            {{ err.message }}
          </li>
          <li v-if="parsedCsv.errors.length > 12">
            其余还有 {{ parsedCsv.errors.length - 12 }} 条解析错误，请检查完整 CSV。
          </li>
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
        v-if="previewData && previewData.errors.length > 0"
        type="error"
        :closable="false"
        show-icon
        :title="`服务端试算发现 ${previewData.errors.length} 处业务错误，已阻断整批导入：`"
      >
        <ul class="error-list">
          <li v-for="(err, idx) in previewData.errors.slice(0, 15)" :key="`srv-${err.rowNumber}-${idx}`">
            {{ err.message }}
          </li>
          <li v-if="previewData.errors.length > 15">
            其余还有 {{ previewData.errors.length - 15 }} 条校验错误。
          </li>
        </ul>
      </el-alert>

      <section v-if="previewData" class="preview-box">
        <div class="preview-summary">
          <div class="summary-chip">
            <span>涉及标的</span>
            <strong class="num">
              {{ previewData.summary.securityCount }} 只
              <em v-if="previewData.summary.newSecurityCount > 0" class="new-sec-count">
                (含 {{ previewData.summary.newSecurityCount }} 新建)
              </em>
            </strong>
          </div>
          <div class="summary-chip">
            <span>导入笔数</span>
            <strong class="num">
              {{ previewData.summary.totalCount }} 笔
              <span class="sub-split">(买 {{ previewData.summary.buyCount }} / 卖 {{ previewData.summary.sellCount }})</span>
            </strong>
          </div>
          <div class="summary-chip">
            <span>合计费用</span>
            <strong class="num">{{ formatMoney(previewData.summary.totalFees, previewData.currency) }}</strong>
          </div>
          <div class="summary-chip">
            <span>预计已实现收益</span>
            <strong :class="['num', trendClass(previewData.summary.realizedPnl)]">
              {{ formatMoney(previewData.summary.realizedPnl, previewData.currency) }}
            </strong>
          </div>
        </div>

        <div v-if="previewData.securities.length > 0" class="sec-group-section">
          <div class="sub-heading">标的识别与分组汇总（{{ previewData.securities.length }} 只）</div>
          <div class="sec-chip-grid">
            <article
              v-for="sec in previewData.securities"
              :key="`${sec.market}:${sec.symbol}`"
              :class="['sec-group-card', { 'has-error': sec.errorCount > 0 }]"
            >
              <div class="sec-card-top">
                <strong class="sec-card-title">{{ formatSecurityTitle(sec) }}</strong>
                <div class="sec-card-tags">
                  <el-tag :type="sec.isNewSecurity ? 'warning' : 'success'" size="small" effect="plain">
                    {{ sec.isNewSecurity ? '将自动建档' : '已建档' }}
                  </el-tag>
                  <el-tag v-if="sec.errorCount > 0" type="danger" size="small">
                    {{ sec.errorCount }} 错
                  </el-tag>
                </div>
              </div>
              <div class="sec-card-meta num">
                <span>买 {{ sec.buyCount }} / 卖 {{ sec.sellCount }}</span>
                <span>费 {{ formatMoney(sec.totalFees, previewData.currency) }}</span>
                <span>
                  期末 {{ formatQuantity(sec.endingQty, securityMeta(sec)) }} {{ quantityUnit(isItemFund(sec)) }}
                </span>
              </div>
            </article>
          </div>
        </div>

        <div v-if="!isMobile && previewData.items.length > 0" class="preview-table-wrap">
          <div class="sub-heading">逐笔试算明细（按成交时间排序）</div>
          <el-table :data="previewData.items" size="small" max-height="280" stripe border>
            <el-table-column prop="orderIndex" label="序" width="44" align="center" />
            <el-table-column prop="rowNumber" label="行号" width="54" align="center" />
            <el-table-column label="证券" min-width="145">
              <template #default="{ row }">
                <div class="sec-cell">
                  <strong>{{ row.market }}:{{ row.symbol }}</strong>
                  <el-tag v-if="row.isNewSecurity" size="small" type="warning" effect="plain" class="mini-tag">新</el-tag>
                </div>
                <div v-if="row.securityName && row.securityName !== row.symbol" class="sec-cell-name">
                  {{ row.securityName }}
                </div>
              </template>
            </el-table-column>
            <el-table-column label="成交时间" min-width="142">
              <template #default="{ row }">{{ formatDateTime(row.executedAt) }}</template>
            </el-table-column>
            <el-table-column label="方向" width="60" align="center">
              <template #default="{ row }">
                <el-tag :type="row.side === 'BUY' ? 'danger' : 'success'" size="small">
                  {{ row.side === 'BUY' ? '买' : '卖' }}
                </el-tag>
              </template>
            </el-table-column>
            <el-table-column label="价格" min-width="86" align="right">
              <template #default="{ row }">
                <span class="num">{{ formatMoney(row.price, previewData.currency, priceDigits(isItemFund(row), 3)) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="数量" min-width="82" align="right">
              <template #default="{ row }">
                <span class="num">{{ formatQuantity(row.qty, securityMeta(row)) }}</span>
              </template>
            </el-table-column>
            <el-table-column label="佣金" min-width="96" align="right">
              <template #default="{ row }">
                <span class="num">{{ formatMoney(row.commission, previewData.currency) }}</span>
                <span v-if="row.commissionAuto" class="auto-pill">自动</span>
              </template>
            </el-table-column>
            <el-table-column label="印花税" min-width="96" align="right">
              <template #default="{ row }">
                <span class="num">{{ formatMoney(row.stampDuty, previewData.currency) }}</span>
                <span v-if="row.stampDutyAuto && Number(row.stampDuty) > 0" class="auto-pill">自动</span>
              </template>
            </el-table-column>
            <el-table-column label="配对 / 预计收益" min-width="175">
              <template #default="{ row }">
                <div class="match-cell">
                  <span>{{ formatMatchSummary(row) }}</span>
                  <span v-if="row.realizedPnl !== null" :class="['num', trendClass(row.realizedPnl)]">
                    {{ formatMoney(row.realizedPnl, previewData.currency) }}
                  </span>
                </div>
              </template>
            </el-table-column>
          </el-table>
        </div>

        <div v-else-if="previewData.items.length > 0" class="m-preview-list">
          <div class="sub-heading">逐笔试算明细（{{ previewData.items.length }} 笔）</div>
          <article v-for="row in previewData.items" :key="`m-${row.orderIndex}-${row.rowNumber}`" class="m-preview-item">
            <div class="m-preview-top">
              <div class="m-preview-sec">
                <el-tag :type="row.side === 'BUY' ? 'danger' : 'success'" size="small">
                  {{ row.side === 'BUY' ? '买入' : '卖出' }}
                </el-tag>
                <strong>{{ row.market }}:{{ row.symbol }}</strong>
                <el-tag v-if="row.isNewSecurity" size="small" type="warning" effect="plain">新</el-tag>
              </div>
              <span class="m-row-tag">#{{ row.rowNumber }}</span>
            </div>
            <div class="m-preview-time">{{ formatDateTime(row.executedAt) }}</div>
            <div class="m-preview-mid num">
              <span>
                {{ formatMoney(row.price, previewData.currency, priceDigits(isItemFund(row), 3)) }}
                × {{ formatQuantity(row.qty, securityMeta(row)) }} {{ quantityUnit(isItemFund(row)) }}
              </span>
              <span>费 {{ formatMoney(row.feesTotal, previewData.currency) }}</span>
            </div>
            <div class="m-preview-foot">
              <span>{{ formatMatchSummary(row) }}</span>
              <span v-if="row.realizedPnl !== null" :class="['num', trendClass(row.realizedPnl)]">
                {{ formatMoney(row.realizedPnl, previewData.currency) }}
              </span>
            </div>
          </article>
        </div>
      </section>
    </div>

    <template #footer>
      <div class="dialog-footer">
        <span v-if="previewData && !isPreviewFresh" class="stale-hint">输入已变更，请重新点击「解析并试算」</span>
        <span v-else-if="previewData?.canImport" class="ready-hint">
          试算通过，将在单一事务内完成建档与写入
        </span>
        <div class="footer-btns">
          <el-button @click="visible = false">取消</el-button>
          <el-button
            type="primary"
            :disabled="!canCommitImport"
            :loading="importing"
            @click="handleConfirmImport"
          >
            确认导入{{ previewData?.canImport ? `（${previewData.summary.totalCount} 笔 / ${previewData.summary.securityCount} 只标的）` : '' }}
          </el-button>
        </div>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.import-dialog-body {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.context-bar {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 8px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  font-size: 13px;
}

.account-row,
.strategy-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.field-label {
  color: #475569;
  font-weight: 600;
  white-space: nowrap;
}

.fee-tag {
  color: #0f766e;
  background: #f0fdfa;
  border: 1px solid #ccfbf1;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 12px;
}

.fee-tag.is-muted {
  color: #64748b;
  background: #f1f5f9;
  border-color: #e2e8f0;
}

.strategy-hint {
  font-size: 12px;
  color: #64748b;
}

.template-box,
.editor-box,
.preview-box {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  padding: 10px 12px;
  background: #fff;
}

.template-head,
.editor-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 8px;
}

.template-title-wrap,
.template-actions,
.editor-ops {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.editor-title {
  font-size: 13px;
  font-weight: 600;
  color: #1e293b;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.file-badge {
  font-size: 12px;
  font-weight: 400;
  color: #0369a1;
  background: #e0f2fe;
  padding: 1px 7px;
  border-radius: 999px;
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
  font-size: 12px;
}

.header-label {
  color: #475569;
  font-weight: 500;
}

.header-tip {
  margin: 0;
  font-size: 12px;
  color: #64748b;
  line-height: 1.5;
}

.header-tip code {
  background: #f1f5f9;
  color: #0f172a;
  padding: 1px 4px;
  border-radius: 3px;
  font-size: 11px;
}

.sample-code {
  margin: 8px 0 0;
  padding: 8px 10px;
  border-radius: 6px;
  background: #0f172a;
  color: #e2e8f0;
  font-size: 12px;
  line-height: 1.5;
  overflow-x: auto;
  white-space: pre;
}

.error-list {
  margin: 4px 0 0;
  padding-left: 18px;
  font-size: 12px;
  line-height: 1.55;
}

.preview-summary {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
  margin-bottom: 10px;
}

.summary-chip {
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
  color: #64748b;
}

.summary-chip strong {
  font-size: 14px;
  color: #0f172a;
}

.new-sec-count {
  font-style: normal;
  font-size: 11px;
  font-weight: 500;
  color: #b45309;
  margin-left: 4px;
}

.sub-split {
  font-size: 11px;
  font-weight: 400;
  color: #64748b;
}

.sub-heading {
  font-size: 12px;
  font-weight: 600;
  color: #334155;
  margin-bottom: 6px;
}

.sec-group-section {
  margin-bottom: 10px;
}

.sec-chip-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 8px;
}

.sec-group-card {
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  padding: 7px 9px;
  background: #fcfdff;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.sec-group-card.has-error {
  border-color: #fca5a5;
  background: #fef2f2;
}

.sec-card-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.sec-card-title {
  font-size: 12px;
  color: #0f172a;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sec-card-tags {
  display: inline-flex;
  gap: 4px;
  flex-shrink: 0;
}

.sec-card-meta {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 6px;
  font-size: 11px;
  color: #64748b;
}

.sec-cell {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
}

.sec-cell-name {
  font-size: 11px;
  color: #64748b;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mini-tag {
  height: 16px;
  padding: 0 4px;
  line-height: 14px;
  font-size: 10px;
}

.auto-pill {
  display: inline-block;
  margin-left: 3px;
  padding: 0 4px;
  font-size: 10px;
  line-height: 15px;
  border-radius: 3px;
  background: #ecfeff;
  color: #0e7490;
  border: 1px solid #cffafe;
}

.match-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
}

.m-preview-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 260px;
  overflow-y: auto;
}

.m-preview-item {
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  padding: 7px 9px;
  background: #f8fafc;
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
}

.m-preview-top,
.m-preview-mid,
.m-preview-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.m-preview-sec {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
}

.m-row-tag {
  font-size: 11px;
  color: #64748b;
  flex-shrink: 0;
}

.m-preview-time {
  font-size: 11px;
  color: #64748b;
}

.m-preview-foot {
  font-size: 11px;
  color: #475569;
}

.dialog-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.stale-hint {
  font-size: 12px;
  color: #d97706;
}

.ready-hint {
  font-size: 12px;
  color: #059669;
}

.footer-btns {
  display: flex;
  gap: 8px;
  margin-left: auto;
}

@media (max-width: 768px) {
  .preview-summary {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .sec-chip-grid {
    grid-template-columns: 1fr;
  }
}
</style>
