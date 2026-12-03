import type { ChartBar, RemoteChartPeriod } from '../api/types'

export const CSI300_SYMBOL = 'SH:000300'
export const CSI300_LABEL = '沪深300'

const ASHARE_MARKETS = new Set(['SH', 'SZ', 'BJ'])

export interface BenchmarkSeriesPoint {
  time: string
  value: number
}

export interface AlignedBenchmarkBar {
  /** 与个股主时间轴一致的日期，确保停牌日不产生断层。 */
  time: string
  /** 基准指数对应周期的原始日期。 */
  benchmarkDate: string
  /** 基准指数收盘点位数值（用于折线渲染）。 */
  close: number
  /** 基准指数收盘点位原始字符串（用于精确格式化）。 */
  rawClose: string
  /** 基准指数该周期涨跌幅数值（百分比，如 0.85 表示 +0.85%）。 */
  changePct: number | null
  /** 基准指数该周期涨跌幅原始字符串。 */
  rawChangePct: string | null
  /** 个股相对基准的超额涨跌幅（个股涨跌 - 基准涨跌，保留两位小数）。 */
  excessPct: string | null
}

export interface AlignedBenchmarkResult {
  points: BenchmarkSeriesPoint[]
  byStockDate: Map<string, AlignedBenchmarkBar>
}

export interface CorrelationSummary {
  value: number | null
  text: string
  level: string
  tone: 'positive' | 'negative' | 'neutral'
}

/** 判断标的是否适用 A 股沪深300基准叠加（仅 SH/SZ/BJ，排除美股、场外基金及沪深300本身）。 */
export function supportsAshareBenchmark(
  target?: { market?: string | null; symbol?: string | null; securityType?: string | null } | null,
): boolean {
  if (!target) return false
  const market = target.market?.trim().toUpperCase() ?? ''
  if (!ASHARE_MARKETS.has(market)) return false
  if (target.securityType?.trim().toUpperCase() === 'FUND') return false
  const rawSymbol = target.symbol?.trim().toUpperCase() ?? ''
  const canonical = rawSymbol.includes(':') ? rawSymbol : `${market}:${rawSymbol}`
  return canonical !== CSI300_SYMBOL
}

/** 按周期将 YYYY-MM-DD 日期归桶为唯一周期键（日/自然周周一/自然月/自然季）。 */
export function toPeriodBucketKey(dateStr: string, period: RemoteChartPeriod): string {
  const clean = dateStr.trim().slice(0, 10)
  if (period === 'day') return clean
  const parsed = new Date(`${clean}T00:00:00Z`)
  if (Number.isNaN(parsed.getTime())) return clean
  const year = parsed.getUTCFullYear()
  const month = parsed.getUTCMonth() + 1
  if (period === 'month') {
    return `${year}-${String(month).padStart(2, '0')}`
  }
  if (period === 'quarter') {
    const quarter = Math.floor((month - 1) / 3) + 1
    return `${year}-Q${quarter}`
  }
  const day = parsed.getUTCDay()
  const diffToMonday = day === 0 ? -6 : 1 - day
  const monday = new Date(Date.UTC(year, parsed.getUTCMonth(), parsed.getUTCDate() + diffToMonday))
  const mm = String(monday.getUTCMonth() + 1).padStart(2, '0')
  const dd = String(monday.getUTCDate()).padStart(2, '0')
  return `${monday.getUTCFullYear()}-${mm}-${dd}`
}

/** 计算个股相对基准指数的超额涨跌幅（个股涨跌幅 - 基准涨跌幅），无效输入返回 null。 */
export function computeExcessPct(
  stockChangePct: string | number | null | undefined,
  benchmarkChangePct: string | number | null | undefined,
): string | null {
  if (
    stockChangePct === null
    || stockChangePct === undefined
    || stockChangePct === ''
    || benchmarkChangePct === null
    || benchmarkChangePct === undefined
    || benchmarkChangePct === ''
  ) {
    return null
  }
  const stockNum = Number(stockChangePct)
  const benchNum = Number(benchmarkChangePct)
  if (!Number.isFinite(stockNum) || !Number.isFinite(benchNum)) return null
  const diff = stockNum - benchNum
  if (Math.abs(diff) < 1e-9) return '0.00'
  return diff.toFixed(2)
}

/** 解析 K 线涨跌幅字段为有限数值，无法解析返回 null。 */
function parseOptionalNumber(raw: string | null | undefined): number | null {
  if (raw === null || raw === undefined || raw === '') return null
  const parsed = Number(raw)
  return Number.isFinite(parsed) ? parsed : null
}

/** 严格以个股 K 线日期为主轴对齐基准指数数据，过滤停牌多余日期并按周期桶匹配。 */
export function alignBenchmarkBars(
  stockBars: ChartBar[],
  benchmarkBars: ChartBar[],
  period: RemoteChartPeriod,
): AlignedBenchmarkResult {
  const byStockDate = new Map<string, AlignedBenchmarkBar>()
  const points: BenchmarkSeriesPoint[] = []
  if (!stockBars.length || !benchmarkBars.length) {
    return { points, byStockDate }
  }

  const benchmarkByBucket = new Map<string, ChartBar>()
  for (const bar of benchmarkBars) {
    const close = Number(bar.close)
    if (!Number.isFinite(close) || close <= 0) continue
    const bucket = toPeriodBucketKey(bar.date, period)
    benchmarkByBucket.set(bucket, bar)
  }

  for (const stockBar of stockBars) {
    const bucket = toPeriodBucketKey(stockBar.date, period)
    const matched = benchmarkByBucket.get(bucket)
    if (!matched) continue
    const close = Number(matched.close)
    if (!Number.isFinite(close) || close <= 0) continue
    const benchChangePct = parseOptionalNumber(matched.changePct)
    const item: AlignedBenchmarkBar = {
      time: stockBar.date,
      benchmarkDate: matched.date,
      close,
      rawClose: matched.close,
      changePct: benchChangePct,
      rawChangePct: matched.changePct,
      excessPct: computeExcessPct(stockBar.changePct, matched.changePct),
    }
    byStockDate.set(stockBar.date, item)
    points.push({ time: stockBar.date, value: close })
  }

  return { points, byStockDate }
}

/** 计算两组等长收益率序列的皮尔逊相关系数 r，样本不足或零方差返回 null。 */
export function calculatePearsonCorrelation(
  xs: number[],
  ys: number[],
  minSamples = 5,
): number | null {
  const pairs: Array<[number, number]> = []
  const count = Math.min(xs.length, ys.length)
  for (let i = 0; i < count; i += 1) {
    const x = xs[i]
    const y = ys[i]
    if (x !== undefined && y !== undefined && Number.isFinite(x) && Number.isFinite(y)) {
      pairs.push([x, y])
    }
  }
  if (pairs.length < minSamples) return null

  let sumX = 0
  let sumY = 0
  for (const [x, y] of pairs) {
    sumX += x
    sumY += y
  }
  const meanX = sumX / pairs.length
  const meanY = sumY / pairs.length

  let cov = 0
  let varX = 0
  let varY = 0
  for (const [x, y] of pairs) {
    const dx = x - meanX
    const dy = y - meanY
    cov += dx * dy
    varX += dx * dx
    varY += dy * dy
  }

  const denom = Math.sqrt(varX * varY)
  if (!Number.isFinite(denom) || denom <= 1e-12) return null
  const r = cov / denom
  if (!Number.isFinite(r)) return null
  return Math.max(-1, Math.min(1, r))
}

/** 计算指定索引区间内个股与已对齐基准 K 线的周期收益率相关系数 r。 */
export function calculateKlineCorrelation(
  stockBars: ChartBar[],
  alignedByStockDate: Map<string, AlignedBenchmarkBar>,
  startIndex = 0,
  endIndex = stockBars.length - 1,
  minSamples = 5,
): number | null {
  if (!stockBars.length || !alignedByStockDate.size) return null
  const safeStart = Math.max(0, Math.floor(startIndex))
  const safeEnd = Math.min(stockBars.length - 1, Math.ceil(endIndex))
  if (safeEnd < safeStart) return null

  const stockReturns: number[] = []
  const benchReturns: number[] = []
  let prevStockClose: number | null = null
  let prevBenchClose: number | null = null

  for (let i = safeStart; i <= safeEnd; i += 1) {
    const bar = stockBars[i]!
    const aligned = alignedByStockDate.get(bar.date)
    const stockClose = Number(bar.close)
    if (!aligned || !Number.isFinite(stockClose) || stockClose <= 0) {
      prevStockClose = Number.isFinite(stockClose) && stockClose > 0 ? stockClose : null
      prevBenchClose = null
      continue
    }

    let stockRet = parseOptionalNumber(bar.changePct)
    let benchRet = aligned.changePct
    if (stockRet === null && prevStockClose !== null && prevStockClose > 0) {
      stockRet = ((stockClose - prevStockClose) / prevStockClose) * 100
    }
    if (benchRet === null && prevBenchClose !== null && prevBenchClose > 0) {
      benchRet = ((aligned.close - prevBenchClose) / prevBenchClose) * 100
    }

    if (stockRet !== null && benchRet !== null) {
      stockReturns.push(stockRet)
      benchReturns.push(benchRet)
    }

    prevStockClose = stockClose
    prevBenchClose = aligned.close
  }

  return calculatePearsonCorrelation(stockReturns, benchReturns, minSamples)
}

/** 按分钟桶对齐分时点序列并计算日内分钟收益率皮尔逊相关系数 r。 */
export function calculateIntradayCorrelation(
  stockPoints: Array<{ time: string; price: string }>,
  benchmarkPoints: Array<{ time: string; price: string }>,
  minSamples = 10,
): number | null {
  if (!stockPoints.length || !benchmarkPoints.length) return null

  const toMinuteBucket = (iso: string): number | null => {
    const stamp = new Date(iso).getTime()
    return Number.isFinite(stamp) ? Math.floor(stamp / 60000) : null
  }

  const benchByMinute = new Map<number, number>()
  for (const pt of benchmarkPoints) {
    const minute = toMinuteBucket(pt.time)
    const price = Number(pt.price)
    if (minute !== null && Number.isFinite(price) && price > 0) {
      benchByMinute.set(minute, price)
    }
  }

  const alignedPairs: Array<{ minute: number; stock: number; bench: number }> = []
  const seenMinutes = new Set<number>()
  for (const pt of stockPoints) {
    const minute = toMinuteBucket(pt.time)
    const stockPrice = Number(pt.price)
    if (minute === null || !Number.isFinite(stockPrice) || stockPrice <= 0 || seenMinutes.has(minute)) {
      continue
    }
    const benchPrice = benchByMinute.get(minute)
    if (benchPrice !== undefined) {
      seenMinutes.add(minute)
      alignedPairs.push({ minute, stock: stockPrice, bench: benchPrice })
    }
  }

  alignedPairs.sort((a, b) => a.minute - b.minute)
  if (alignedPairs.length < minSamples + 1) return null

  const stockReturns: number[] = []
  const benchReturns: number[] = []
  for (let i = 1; i < alignedPairs.length; i += 1) {
    const prev = alignedPairs[i - 1]!
    const curr = alignedPairs[i]!
    // 跳过跨午休大间隔以外的正常连续或小间隔分钟收益率
    if (prev.stock <= 0 || prev.bench <= 0) continue
    stockReturns.push((curr.stock - prev.stock) / prev.stock)
    benchReturns.push((curr.bench - prev.bench) / prev.bench)
  }

  return calculatePearsonCorrelation(stockReturns, benchReturns, minSamples)
}

/** 将相关系数 r 格式化为带正负号与强弱语义标签的展示对象。 */
export function formatCorrelationSummary(r: number | null): CorrelationSummary {
  if (r === null || !Number.isFinite(r)) {
    return { value: null, text: '—', level: '样本不足', tone: 'neutral' }
  }
  const normalized = Math.abs(r) < 0.005 ? 0 : r
  const sign = normalized > 0 ? '+' : ''
  const text = `${sign}${normalized.toFixed(2)}`
  const absR = Math.abs(normalized)
  if (absR < 0.2) {
    return { value: normalized, text, level: '弱相关', tone: 'neutral' }
  }
  if (normalized > 0) {
    return {
      value: normalized,
      text,
      level: absR >= 0.6 ? '强正相关' : '中正相关',
      tone: 'positive',
    }
  }
  return {
    value: normalized,
    text,
    level: absR >= 0.6 ? '强负相关' : '中负相关',
    tone: 'negative',
  }
}
