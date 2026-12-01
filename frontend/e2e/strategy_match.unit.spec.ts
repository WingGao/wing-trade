import { expect, test } from '@playwright/test'
import type { StrategyRow } from '../src/api/types'
import {
  findBestBuyStrategyRow,
  findBestSellStrategyRows,
} from '../src/utils/strategyMatch'

function makeRow(partial: Partial<StrategyRow> & { id: string; sortOrder: number }): StrategyRow {
  return {
    securityId: 'sec-1',
    buyPrice: null,
    buyQty: null,
    sellPrice: null,
    sellQty: null,
    note: null,
    status: 'PENDING',
    createdAt: '2026-11-26T00:00:00+08:00',
    updatedAt: '2026-11-26T00:00:00+08:00',
    ...partial,
  }
}

test('买入按价格 ±5% 自动预选最接近的 PENDING 档位，超容差不预选', () => {
  const rows: StrategyRow[] = [
    makeRow({ id: 'r1', sortOrder: 0, buyPrice: '10.000000', status: 'PENDING' }),
    makeRow({ id: 'r2', sortOrder: 1, buyPrice: '9.200000', status: 'PENDING' }),
    makeRow({ id: 'r3', sortOrder: 2, buyPrice: '10.100000', status: 'BOUGHT' }),
  ]

  // 10.20 距离 10.00 为 +2%（≤5%），且忽略 BOUGHT 行 r3
  expect(findBestBuyStrategyRow(rows, '10.20')?.id).toBe('r1')
  // 9.00 距离 9.20 为 -2.17%（≤5%）
  expect(findBestBuyStrategyRow(rows, '9.00')?.id).toBe('r2')
  // 11.00 距离 10.00 为 +10%（>5%），不预选
  expect(findBestBuyStrategyRow(rows, '11.00')).toBeNull()
  // 非法输入不预选
  expect(findBestBuyStrategyRow(rows, '')).toBeNull()
})

test('卖出优先按卖出价匹配 BOUGHT 档位，无卖出价时兜底用批次买入价匹配', () => {
  const rows: StrategyRow[] = [
    makeRow({ id: 'b1', sortOrder: 0, buyPrice: '10.000000', sellPrice: '11.500000', status: 'BOUGHT' }),
    makeRow({ id: 'b2', sortOrder: 1, buyPrice: '9.500000', sellPrice: null, status: 'BOUGHT' }),
    makeRow({ id: 'p1', sortOrder: 2, buyPrice: '11.500000', sellPrice: '11.500000', status: 'PENDING' }),
  ]

  // 卖出价 11.40 距离 b1.sellPrice(11.50) < 1%，命中 b1
  expect(findBestSellStrategyRows(rows, '11.40', ['10.00'])).toEqual(['b1'])
  // 卖出价 10.20 距离 b1.sellPrice > 5%，但所卖批次买入价 9.60 距离无 sellPrice 的 b2.buyPrice(9.50) 为 1.05% -> 兜底命中 b2
  expect(findBestSellStrategyRows(rows, '10.20', ['9.60'])).toEqual(['b2'])
  // 卖出价与批次买入价均超 5% 容差 -> 不预选
  expect(findBestSellStrategyRows(rows, '13.00', ['8.00'])).toEqual([])
})
