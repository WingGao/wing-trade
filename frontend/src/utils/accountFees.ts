import type { Account, FeeChargeSide } from '../api/types'

export type TradeFeeSide = 'BUY' | 'SELL'

export interface AccountFeeFormValues {
  commissionWan: string
  commissionMin: string
  commissionSide: FeeChargeSide
  stampDutyWan: string
  stampDutySide: FeeChargeSide
}

export interface CalculatedTradeFees {
  applicable: boolean
  hasRateConfig: boolean
  commission: string
  stampDuty: string
}

/** 新建 CNY 账户时的默认 A 股费率配置（佣金万 2、最低 5 元、双向；印花税万 5、仅卖出）。 */
export const DEFAULT_CN_ACCOUNT_FEE_FORM: AccountFeeFormValues = {
  commissionWan: '2',
  commissionMin: '5',
  commissionSide: 'BOTH',
  stampDutyWan: '5',
  stampDutySide: 'SELL',
}

/** 费用收取方向下拉选项。 */
export const FEE_CHARGE_SIDE_OPTIONS: ReadonlyArray<{ label: string; value: FeeChargeSide }> = [
  { label: '双向收费', value: 'BOTH' },
  { label: '仅买入', value: 'BUY' },
  { label: '仅卖出', value: 'SELL' },
]

interface ScaledDecimal {
  value: bigint
  scale: number
}

/** 将非负十进制数字字符串解析为精确的 BigInt 定点数，非法或负数返回 null。 */
function parseNonNegativeDecimal(raw: string | number | null | undefined): ScaledDecimal | null {
  if (raw === null || raw === undefined) return null
  const text = String(raw).trim()
  if (!text) return null
  if (!/^\d+(?:\.\d+)?$/.test(text)) return null
  const [intPart, fracPart = ''] = text.split('.')
  const digits = `${intPart}${fracPart}`
  return {
    value: BigInt(digits),
    scale: fracPart.length,
  }
}

/** 将 BigInt 定点数四舍五入（HALF_UP）到目标小数位并格式化为字符串。 */
function formatRoundedDecimal(value: bigint, scale: number, targetScale: number, trimTrailingZeros = false): string {
  if (value === 0n) {
    return trimTrailingZeros ? '0' : `0.${'0'.repeat(targetScale)}`
  }
  let rounded: bigint
  if (scale <= targetScale) {
    rounded = value * 10n ** BigInt(targetScale - scale)
  } else {
    const diff = scale - targetScale
    const divisor = 10n ** BigInt(diff)
    const half = divisor / 2n
    rounded = (value + half) / divisor
  }
  if (targetScale === 0) return rounded.toString()
  const raw = rounded.toString().padStart(targetScale + 1, '0')
  const intPart = raw.slice(0, -targetScale)
  const fracPart = raw.slice(-targetScale)
  if (!trimTrailingZeros) return `${intPart}.${fracPart}`
  const trimmedFrac = fracPart.replace(/0+$/, '')
  return trimmedFrac ? `${intPart}.${trimmedFrac}` : intPart
}

/** 将“万分之几”输入字符串无损转换为小数费率字符串（如 '2' -> '0.0002'，'2.5' -> '0.00025'）。 */
export function wanToRateString(wanInput: string | null | undefined): string {
  const parsed = parseNonNegativeDecimal(wanInput)
  if (!parsed || parsed.value === 0n) return '0'
  const rateScale = parsed.scale + 4
  const formatted = formatRoundedDecimal(parsed.value, rateScale, Math.min(rateScale, 6), true)
  return formatted
}

/** 将小数费率字符串无损转换为“万分之几”展示字符串（如 '0.000200' -> '2'，'0.000250' -> '2.5'）。 */
export function rateToWanString(rate: string | null | undefined): string {
  const parsed = parseNonNegativeDecimal(rate)
  if (!parsed || parsed.value === 0n) return '0'
  if (parsed.scale <= 4) {
    const multiplied = parsed.value * 10n ** BigInt(4 - parsed.scale)
    return multiplied.toString()
  }
  const newScale = parsed.scale - 4
  return formatRoundedDecimal(parsed.value, newScale, newScale, true)
}

/** 将金额字符串规范为去除多余尾零的展示文本（如 '5.0000' -> '5'，'0.0000' -> '0'）。 */
export function normalizeFeeAmountInput(raw: string | null | undefined): string {
  const parsed = parseNonNegativeDecimal(raw)
  if (!parsed || parsed.value === 0n) return '0'
  return formatRoundedDecimal(parsed.value, parsed.scale, Math.min(parsed.scale, 4), true)
}

/** 从账户对象构造费率表单初始值。 */
export function accountToFeeForm(account: Account | null | undefined): AccountFeeFormValues {
  if (!account) {
    return { ...DEFAULT_CN_ACCOUNT_FEE_FORM }
  }
  return {
    commissionWan: rateToWanString(account.commissionRate),
    commissionMin: normalizeFeeAmountInput(account.commissionMin),
    commissionSide: account.commissionSide ?? 'BOTH',
    stampDutyWan: rateToWanString(account.stampDutyRate),
    stampDutySide: account.stampDutySide ?? 'SELL',
  }
}

/** 判断指定收费方向规则是否适用于当前交易方向（买入或卖出）。 */
export function matchesFeeChargeSide(rule: FeeChargeSide | undefined, tradeSide: TradeFeeSide): boolean {
  if (!rule || rule === 'BOTH') return true
  return rule === tradeSide
}

/** 校验万分比输入是否为合法的 [0, 10000) 数值字符串（对应费率 [0, 1)）。 */
export function isValidWanInput(raw: string | null | undefined): boolean {
  const text = (raw ?? '').trim()
  if (!text) return true
  const parsed = parseNonNegativeDecimal(text)
  if (!parsed) return false
  const limit = 10000n * 10n ** BigInt(parsed.scale)
  return parsed.value < limit
}

/** 校验最低佣金输入是否为合法的非负数字字符串。 */
export function isValidMinFeeInput(raw: string | null | undefined): boolean {
  const text = (raw ?? '').trim()
  if (!text) return true
  return parseNonNegativeDecimal(text) !== null
}

/** 判断账户是否配置了任意非零的 A 股费率（佣金率或印花税率 > 0）。 */
export function hasConfiguredCnFeeRates(account: Account | null | undefined): boolean {
  if (!account || account.currency !== 'CNY') return false
  const commRate = parseNonNegativeDecimal(account.commissionRate)
  const stampRate = parseNonNegativeDecimal(account.stampDutyRate)
  return Boolean((commRate && commRate.value > 0n) || (stampRate && stampRate.value > 0n))
}

/** 返回账户费率的可读摘要文本，用于在交易表单或设置提示中展示。 */
export function formatAccountFeeSummary(account: Account | null | undefined): string {
  if (!account || account.currency !== 'CNY') return ''
  const parts: string[] = []
  const commRate = parseNonNegativeDecimal(account.commissionRate)
  if (commRate && commRate.value > 0n) {
    const wan = rateToWanString(account.commissionRate)
    const min = normalizeFeeAmountInput(account.commissionMin)
    const sideLabel = sideShortLabel(account.commissionSide ?? 'BOTH')
    const minText = min !== '0' ? `最低¥${min}` : '免五'
    parts.push(`佣金万${wan}(${minText}·${sideLabel})`)
  }
  const stampRate = parseNonNegativeDecimal(account.stampDutyRate)
  if (stampRate && stampRate.value > 0n) {
    const wan = rateToWanString(account.stampDutyRate)
    const sideLabel = sideShortLabel(account.stampDutySide ?? 'SELL')
    parts.push(`印花税万${wan}(${sideLabel})`)
  }
  return parts.join('，')
}

/** 将收费方向枚举转换为简短中文标签。 */
function sideShortLabel(side: FeeChargeSide): string {
  if (side === 'BUY') return '仅买'
  if (side === 'SELL') return '仅卖'
  return '双向'
}

/** 按账户 A 股费率配置实时计算单笔买入或卖出的佣金与印花税（四舍五入保留 2 位小数）。 */
export function calculateAccountTradeFees(params: {
  account: Account | null | undefined
  side: TradeFeeSide
  qty: string | number | null | undefined
  price: string | number | null | undefined
  isFund?: boolean
}): CalculatedTradeFees {
  const { account, side, qty, price, isFund } = params
  if (!account || account.currency !== 'CNY' || isFund) {
    return { applicable: false, hasRateConfig: false, commission: '', stampDuty: '' }
  }

  const hasRateConfig = hasConfiguredCnFeeRates(account)
  const parsedQty = parseNonNegativeDecimal(qty)
  const parsedPrice = parseNonNegativeDecimal(price)
  if (!parsedQty || !parsedPrice || parsedQty.value <= 0n || parsedPrice.value <= 0n) {
    return { applicable: true, hasRateConfig, commission: '', stampDuty: '' }
  }

  const grossValue = parsedQty.value * parsedPrice.value
  const grossScale = parsedQty.scale + parsedPrice.scale

  let commission = '0'
  const commRate = parseNonNegativeDecimal(account.commissionRate)
  if (
    commRate &&
    commRate.value > 0n &&
    matchesFeeChargeSide(account.commissionSide ?? 'BOTH', side)
  ) {
    let feeValue = grossValue * commRate.value
    let feeScale = grossScale + commRate.scale
    const commMin = parseNonNegativeDecimal(account.commissionMin)
    if (commMin && commMin.value > 0n) {
      const commonScale = Math.max(feeScale, commMin.scale)
      const scaledFee = feeValue * 10n ** BigInt(commonScale - feeScale)
      const scaledMin = commMin.value * 10n ** BigInt(commonScale - commMin.scale)
      if (scaledMin > scaledFee) {
        feeValue = scaledMin
        feeScale = commonScale
      } else {
        feeValue = scaledFee
        feeScale = commonScale
      }
    }
    commission = formatRoundedDecimal(feeValue, feeScale, 2, false)
  }

  let stampDuty = '0'
  const stampRate = parseNonNegativeDecimal(account.stampDutyRate)
  if (
    stampRate &&
    stampRate.value > 0n &&
    matchesFeeChargeSide(account.stampDutySide ?? 'SELL', side)
  ) {
    const feeValue = grossValue * stampRate.value
    const feeScale = grossScale + stampRate.scale
    stampDuty = formatRoundedDecimal(feeValue, feeScale, 2, false)
  }

  return {
    applicable: true,
    hasRateConfig,
    commission,
    stampDuty,
  }
}
