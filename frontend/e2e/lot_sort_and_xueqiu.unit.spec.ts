import { expect, test } from '@playwright/test'
import type { Lot } from '../src/api/types'
import { buildXueqiuUrl } from '../src/utils/externalLinks'
import { buildLotDisplayRows } from '../src/utils/lotMerge'

/** 构造用于排序测试的精简持仓批次夹具。 */
function makeLot(overrides: Partial<Lot> & { id: string; purchasePrice: string; executedAt: string }): Lot {
  return {
    buyTradeId: `buy-${overrides.id}`,
    accountId: 'acc-1',
    securityId: 'sec-1',
    strategyId: 'default',
    cycleId: 'cycle-1',
    originalQty: '100.0000',
    originalCost: '1000.0000',
    remainingQty: '100.0000',
    remainingCost: '1000.0000',
    unitCost: overrides.purchasePrice,
    status: 'OPEN',
    targets: [],
    unrealizedPnl: '0.0000',
    unrealizedReturnPct: '0.000000',
    effectiveTarget: null,
    ...overrides,
  }
}

test.describe('持仓批次默认按股价升序排序与雪球链接构造', () => {
  test('默认按买入股价从低到高排序（合并与平铺模式一致，不依赖买入时间顺序）', () => {
    const lots: Lot[] = [
      makeLot({ id: 'lot-high-newest', purchasePrice: '15.200000', executedAt: '2026-11-25T02:00:00Z' }),
      makeLot({ id: 'lot-mid-older', purchasePrice: '10.000000', executedAt: '2026-11-18T02:00:00Z' }),
      makeLot({ id: 'lot-low-oldest', purchasePrice: '8.500000', executedAt: '2026-11-10T02:00:00Z' }),
      makeLot({ id: 'lot-mid-newer', purchasePrice: '10.000000', executedAt: '2026-11-22T02:00:00Z' }),
      makeLot({ id: 'lot-mid-closed', purchasePrice: '10.000000', executedAt: '2026-11-23T02:00:00Z', status: 'CLOSED', remainingQty: '0.0000', remainingCost: '0.0000', unrealizedPnl: null, unrealizedReturnPct: null }),
    ]

    // 合并模式：8.50 -> 10.00(OPEN合并2批) -> 10.00(CLOSED) -> 15.20
    const mergedRows = buildLotDisplayRows(lots, true)
    expect(mergedRows.map((r) => `${r.buyPrice}|${r.status}|${r.lotCount}`)).toEqual([
      '8.500000|OPEN|1',
      '10.000000|OPEN|2',
      '10.000000|CLOSED|1',
      '15.200000|OPEN|1',
    ])
    // 合并组内部子批次保持时间倒序，父行显示最新买入时间
    expect(mergedRows[1]!.executedAt).toBe('2026-11-22T02:00:00Z')
    expect(mergedRows[1]!.children?.map((c) => c.id)).toEqual(['lot-mid-newer', 'lot-mid-older'])

    // 平铺模式：同样按股价从低到高，同价时持有中优先且时间倒序
    const flatRows = buildLotDisplayRows(lots, false)
    expect(flatRows.map((r) => r.id)).toEqual([
      'lot-low-oldest',
      'lot-mid-newer',
      'lot-mid-older',
      'lot-mid-closed',
      'lot-high-newest',
    ])
  })

  test('支持切换按股价降序与按买入日期排序，精确比较高精度小数价格', () => {
    const lots: Lot[] = [
      makeLot({ id: 'lot-b', purchasePrice: '10.000001', executedAt: '2026-11-20T02:00:00Z' }),
      makeLot({ id: 'lot-a', purchasePrice: '10.000000', executedAt: '2026-11-22T02:00:00Z' }),
      makeLot({ id: 'lot-c', purchasePrice: '9.999999', executedAt: '2026-11-18T02:00:00Z' }),
    ]

    expect(buildLotDisplayRows(lots, true, 'price', 'ascending').map((r) => r.id)).toEqual(['lot-c', 'lot-a', 'lot-b'])
    expect(buildLotDisplayRows(lots, true, 'price', 'descending').map((r) => r.id)).toEqual(['lot-b', 'lot-a', 'lot-c'])
    expect(buildLotDisplayRows(lots, true, 'executedAt', 'descending').map((r) => r.id)).toEqual(['lot-a', 'lot-b', 'lot-c'])
    expect(buildLotDisplayRows(lots, true, 'executedAt', 'ascending').map((r) => r.id)).toEqual(['lot-c', 'lot-b', 'lot-a'])
  })

  test('buildXueqiuUrl 正确构造各市场雪球跳转链接', () => {
    expect(buildXueqiuUrl('SZ', '300342')).toBe('https://www.xueqiu.com/S/SZ300342')
    expect(buildXueqiuUrl('sh', ' 600519 ')).toBe('https://www.xueqiu.com/S/SH600519')
    expect(buildXueqiuUrl('BJ', '830799')).toBe('https://www.xueqiu.com/S/BJ830799')
    expect(buildXueqiuUrl('US', 'aapl')).toBe('https://www.xueqiu.com/S/AAPL')
    expect(buildXueqiuUrl('OF', '110011')).toBe('https://www.xueqiu.com/S/F110011')
    expect(buildXueqiuUrl('OF', 'F110011')).toBe('https://www.xueqiu.com/S/F110011')
    expect(buildXueqiuUrl('', '300342')).toBeNull()
    expect(buildXueqiuUrl('SZ', '')).toBeNull()
  })
})
