import type { ChartBar, Quote, RemoteChartPeriod } from '../api/types'

export interface MaPoint {
  time: string
  value: number
}

/** 计算指定周期的简单移动平均线（SMA），窗口不足时跳过不返回。 */
export function calculateMovingAverage(bars: ChartBar[], windowSize: number): MaPoint[] {
  if (windowSize <= 0 || bars.length < windowSize) return []
  const result: MaPoint[] = []
  let rollingSum = 0
  const closes = bars.map((bar) => Number(bar.close))
  for (let i = 0; i < closes.length; i += 1) {
    const close = closes[i]!
    if (!Number.isFinite(close)) return []
    rollingSum += close
    if (i >= windowSize) {
      rollingSum -= closes[i - windowSize]!
    }
    if (i >= windowSize - 1) {
      result.push({
        time: bars[i]!.date,
        value: Number((rollingSum / windowSize).toFixed(4)),
      })
    }
  }
  return result
}

/** 格式化 K 线成交量（手/股），自动采用万/亿紧凑单位。 */
export function formatVolume(rawVolume: string | number | null | undefined): string {
  const num = Number(rawVolume)
  if (!Number.isFinite(num) || num <= 0) return '—'
  if (num >= 1e8) return `${(num / 1e8).toFixed(2)}亿`
  if (num >= 1e4) return `${(num / 1e4).toFixed(2)}万`
  return String(Math.round(num))
}

/** 从 ISO 时间字符串中提取 YYYY-MM-DD 本地交易日期。 */
function extractDatePart(isoTime: string | null | undefined): string | null {
  if (!isoTime) return null
  const match = isoTime.trim().match(/^(\d{4}-\d{2}-\d{2})/)
  return match ? match[1]! : null
}

/** 判断两个 YYYY-MM-DD 日期是否归属于同一周期（日/周/月/季）。 */
function isSamePeriod(barDate: string, quoteDate: string, period: RemoteChartPeriod): boolean {
  if (barDate === quoteDate) return true
  const b = new Date(`${barDate}T00:00:00Z`)
  const q = new Date(`${quoteDate}T00:00:00Z`)
  if (Number.isNaN(b.getTime()) || Number.isNaN(q.getTime())) return false
  if (q < b) return false
  if (period === 'day') return false
  if (period === 'month') {
    return b.getUTCFullYear() === q.getUTCFullYear() && b.getUTCMonth() === q.getUTCMonth()
  }
  if (period === 'quarter') {
    const bQuarter = Math.floor(b.getUTCMonth() / 3)
    const qQuarter = Math.floor(q.getUTCMonth() / 3)
    return b.getUTCFullYear() === q.getUTCFullYear() && bQuarter === qQuarter
  }
  // week：按周一为起始日比较是否同一自然周。
  const toMonday = (d: Date) => {
    const day = d.getUTCDay()
    const diff = day === 0 ? -6 : 1 - day
    return new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate() + diff)).getTime()
  }
  return toMonday(b) === toMonday(q)
}

/** 将 SSE 实时有效报价合并更新到末根同周期 K 线的收盘/最高/最低价（纯前端派生展示）。 */
export function mergeQuoteIntoKlineBars(
  bars: ChartBar[],
  quote: Quote | null | undefined,
  period: RemoteChartPeriod,
): ChartBar[] {
  if (!bars.length || !quote || quote.isStale || !quote.lastPrice) return bars
  const livePrice = Number(quote.lastPrice)
  if (!Number.isFinite(livePrice) || livePrice <= 0) return bars
  const quoteDate = extractDatePart(quote.sourceTime)
  const lastBar = bars[bars.length - 1]!
  if (!quoteDate || !isSamePeriod(lastBar.date, quoteDate, period)) {
    return bars
  }

  const prevHigh = Number(lastBar.high)
  const prevLow = Number(lastBar.low)
  const nextHighNum = Number.isFinite(prevHigh) ? Math.max(prevHigh, livePrice) : livePrice
  const nextLowNum = Number.isFinite(prevLow) ? Math.min(prevLow, livePrice) : livePrice
  const nextHigh = nextHighNum === prevHigh ? lastBar.high : livePrice.toFixed(6)
  const nextLow = nextLowNum === prevLow ? lastBar.low : livePrice.toFixed(6)
  const nextClose = quote.lastPrice

  const prevCloseNum = lastBar.prevClose ? Number(lastBar.prevClose) : null
  let nextChangePct = lastBar.changePct
  let nextAmplitudePct = lastBar.amplitudePct
  if (prevCloseNum !== null && Number.isFinite(prevCloseNum) && prevCloseNum > 0) {
    nextChangePct = (((livePrice - prevCloseNum) / prevCloseNum) * 100).toFixed(2)
    nextAmplitudePct = (((nextHighNum - nextLowNum) / prevCloseNum) * 100).toFixed(2)
  }

  const updated: ChartBar = {
    ...lastBar,
    high: nextHigh,
    low: nextLow,
    close: nextClose,
    changePct: nextChangePct,
    amplitudePct: nextAmplitudePct,
  }
  return [...bars.slice(0, -1), updated]
}
