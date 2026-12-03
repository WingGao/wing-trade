import { expect, test } from '@playwright/test'
import type { ChartBar } from '../src/api/types'
import {
  alignBenchmarkBars,
  calculateIntradayCorrelation,
  calculateKlineCorrelation,
  calculatePearsonCorrelation,
  computeExcessPct,
  formatCorrelationSummary,
  supportsAshareBenchmark,
  toPeriodBucketKey,
} from '../src/utils/benchmark'

/** 构造精简 K 线对象供对齐与相关性单测使用。 */
function makeBar(date: string, close: string, changePct: string | null): ChartBar {
  return {
    date,
    open: close,
    high: close,
    low: close,
    close,
    volume: '10000',
    prevClose: null,
    changePct,
    amplitudePct: null,
  }
}

test.describe('benchmark 沪深300叠加对齐与相关性计算', () => {
  test('supportsAshareBenchmark 仅放行非 SH:000300 的沪深北证券', () => {
    expect(supportsAshareBenchmark({ market: 'SH', symbol: '600519', securityType: 'STOCK' })).toBe(true)
    expect(supportsAshareBenchmark({ market: 'SZ', symbol: '002594', securityType: 'STOCK' })).toBe(true)
    expect(supportsAshareBenchmark({ market: 'BJ', symbol: '430047', securityType: 'STOCK' })).toBe(true)
    expect(supportsAshareBenchmark({ market: 'SH', symbol: '510300', securityType: 'ETF' })).toBe(true)

    expect(supportsAshareBenchmark({ market: 'SH', symbol: '000300', securityType: 'INDEX' })).toBe(false)
    expect(supportsAshareBenchmark({ market: 'US', symbol: 'AAPL', securityType: 'STOCK' })).toBe(false)
    expect(supportsAshareBenchmark({ market: 'OF', symbol: '110020', securityType: 'FUND' })).toBe(false)
    expect(supportsAshareBenchmark(null)).toBe(false)
  })

  test('toPeriodBucketKey 正确归桶日/周/月/季周期键', () => {
    expect(toPeriodBucketKey('2026-12-03', 'day')).toBe('2026-12-03')
    // 2026-12-02 (周三) 与 2026-12-04 (周五) 同属 2026-11-30 周一所在自然周
    expect(toPeriodBucketKey('2026-12-02', 'week')).toBe('2026-11-30')
    expect(toPeriodBucketKey('2026-12-04', 'week')).toBe('2026-11-30')
    expect(toPeriodBucketKey('2026-12-03', 'month')).toBe('2026-12')
    expect(toPeriodBucketKey('2026-10-15', 'quarter')).toBe('2026-Q4')
    expect(toPeriodBucketKey('2026-03-31', 'quarter')).toBe('2026-Q1')
  })

  test('alignBenchmarkBars 过滤停牌日多余指数并支持周K期末日期偏移归桶匹配', () => {
    // 日 K：个股 12-02 停牌，结果应仅包含个股存在的日期
    const stockDay = [
      makeBar('2026-12-01', '10.00', '1.00'),
      makeBar('2026-12-03', '10.50', '5.00'),
    ]
    const benchDay = [
      makeBar('2026-12-01', '3900.00', '0.50'),
      makeBar('2026-12-02', '3910.00', '0.26'),
      makeBar('2026-12-03', '3950.00', '1.02'),
    ]
    const alignedDay = alignBenchmarkBars(stockDay, benchDay, 'day')
    expect(alignedDay.points.map((p) => p.time)).toEqual(['2026-12-01', '2026-12-03'])
    expect(alignedDay.byStockDate.get('2026-12-03')?.excessPct).toBe('3.98')

    // 周 K：个股周三停牌止于 2026-12-02，沪深300止于 2026-12-04，应正确匹配并落到个股日期
    const stockWeek = [makeBar('2026-12-02', '10.50', '2.00')]
    const benchWeek = [makeBar('2026-12-04', '3950.00', '1.20')]
    const alignedWeek = alignBenchmarkBars(stockWeek, benchWeek, 'week')
    expect(alignedWeek.points).toEqual([{ time: '2026-12-02', value: 3950 }])
    expect(alignedWeek.byStockDate.get('2026-12-02')?.benchmarkDate).toBe('2026-12-04')
    expect(alignedWeek.byStockDate.get('2026-12-02')?.excessPct).toBe('0.80')
  })

  test('calculatePearsonCorrelation 与 calculateKlineCorrelation 正确计算正负相关、边界及可视区切片', () => {
    expect(calculatePearsonCorrelation([1, 2, 3, 4, 5], [2, 4, 6, 8, 10])).toBeCloseTo(1, 6)
    expect(calculatePearsonCorrelation([1, 2, 3, 4, 5], [-1, -2, -3, -4, -5])).toBeCloseTo(-1, 6)
    // 样本不足或零方差返回 null
    expect(calculatePearsonCorrelation([1, 2, 3], [1, 2, 3])).toBeNull()
    expect(calculatePearsonCorrelation([1, 1, 1, 1, 1], [1, 2, 3, 4, 5])).toBeNull()

    // 前 5 根正相关、后 5 根负相关，验证可视区间切片动态结果
    const dates = Array.from({ length: 10 }, (_, i) => `2026-11-${String(10 + i).padStart(2, '0')}`)
    const stockChanges = ['1.00', '2.00', '-1.00', '3.00', '-2.00', '1.00', '2.00', '-1.00', '3.00', '-2.00']
    const benchChanges = ['0.50', '1.00', '-0.50', '1.50', '-1.00', '-0.50', '-1.00', '0.50', '-1.50', '1.00']
    const stockBars = dates.map((d, i) => makeBar(d, String(10 + i), stockChanges[i]!))
    const benchBars = dates.map((d, i) => makeBar(d, String(3900 + i * 10), benchChanges[i]!))
    const aligned = alignBenchmarkBars(stockBars, benchBars, 'day')

    expect(calculateKlineCorrelation(stockBars, aligned.byStockDate, 0, 4)).toBeCloseTo(1, 6)
    expect(calculateKlineCorrelation(stockBars, aligned.byStockDate, 5, 9)).toBeCloseTo(-1, 6)
  })

  test('calculateIntradayCorrelation 按分钟桶计算日内收益率相关性并格式化语义摘要', () => {
    const baseMs = new Date('2026-12-03T09:30:00+08:00').getTime()
    const stockPts = Array.from({ length: 12 }, (_, i) => ({
      time: new Date(baseMs + i * 60_000).toISOString(),
      price: (10 + (i % 2 === 0 ? i * 0.1 : i * 0.15)).toFixed(3),
    }))
    const benchPts = Array.from({ length: 12 }, (_, i) => ({
      time: new Date(baseMs + i * 60_000).toISOString(),
      price: (3900 + (i % 2 === 0 ? i * 3 : i * 4.5)).toFixed(2),
    }))
    const r = calculateIntradayCorrelation(stockPts, benchPts, 10)
    expect(r).not.toBeNull()
    expect(r!).toBeGreaterThan(0.95)

    expect(formatCorrelationSummary(0.82)).toEqual({
      value: 0.82,
      text: '+0.82',
      level: '强正相关',
      tone: 'positive',
    })
    expect(formatCorrelationSummary(-0.65)).toEqual({
      value: -0.65,
      text: '-0.65',
      level: '强负相关',
      tone: 'negative',
    })
    expect(formatCorrelationSummary(null).text).toBe('—')
    expect(computeExcessPct('1.50', '0.50')).toBe('1.00')
    expect(computeExcessPct('0.50', '0.50')).toBe('0.00')
  })
})
