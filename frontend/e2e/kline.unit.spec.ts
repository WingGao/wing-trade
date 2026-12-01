import { expect, test } from '@playwright/test'
import type { ChartBar, Quote } from '../src/api/types'
import { calculateMovingAverage, formatVolume, mergeQuoteIntoKlineBars } from '../src/utils/kline'

/** 构造连续日 K 测试样本。 */
function sampleBars(): ChartBar[] {
  const closes = ['10.000000', '11.000000', '12.000000', '13.000000', '14.000000', '15.000000']
  return closes.map((close, idx) => ({
    date: `2026-11-${String(20 + idx).padStart(2, '0')}`,
    open: close,
    high: String((Number(close) + 0.5).toFixed(6)),
    low: String((Number(close) - 0.5).toFixed(6)),
    close,
    volume: String((idx + 1) * 10000),
    prevClose: idx > 0 ? closes[idx - 1]! : null,
    changePct: idx > 0 ? '10.00' : null,
    amplitudePct: idx > 0 ? '10.00' : null,
  }))
}

test.describe('kline 均线与实时报价合并工具', () => {
  test('calculateMovingAverage 正确计算 MA5 并在数据不足时返回空数组', () => {
    const bars = sampleBars()
    const ma5 = calculateMovingAverage(bars, 5)
    expect(ma5).toEqual([
      { time: '2026-11-24', value: 12 },
      { time: '2026-11-25', value: 13 },
    ])
    expect(calculateMovingAverage(bars, 20)).toEqual([])
  })

  test('formatVolume 正确输出万/亿紧凑格式', () => {
    expect(formatVolume('0')).toBe('—')
    expect(formatVolume('8500')).toBe('8500')
    expect(formatVolume('23456')).toBe('2.35万')
    expect(formatVolume('156000000')).toBe('1.56亿')
  })

  test('mergeQuoteIntoKlineBars 在同周期有效报价到达时实时更新末根 K 线，过期或跨日不误改', () => {
    const bars = sampleBars()
    const liveQuote: Quote = {
      symbol: 'SH:600519',
      lastPrice: '16.800000',
      prevClose: '14.000000',
      sourceTime: '2026-11-25T14:30:00+08:00',
      isStale: false,
    }
    const merged = mergeQuoteIntoKlineBars(bars, liveQuote, 'day')
    const last = merged[merged.length - 1]!
    expect(last.close).toBe('16.800000')
    expect(last.high).toBe('16.800000')
    expect(last.low).toBe('14.500000')
    expect(last.changePct).toBe('20.00')

    // 过期报价不修改
    const stale = mergeQuoteIntoKlineBars(bars, { ...liveQuote, isStale: true }, 'day')
    expect(stale).toBe(bars)

    // 跨日报价对日 K 不修改
    const nextDay = mergeQuoteIntoKlineBars(
      bars,
      { ...liveQuote, sourceTime: '2026-11-26T10:00:00+08:00' },
      'day',
    )
    expect(nextDay).toBe(bars)
  })
})
