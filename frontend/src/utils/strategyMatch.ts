import type { StrategyRow } from '../api/types'

/** 默认按价格自动预选策略档位的最大相对偏差阈值（±5%）。 */
export const DEFAULT_STRATEGY_MATCH_TOLERANCE = 0.05

/** 将价格字符串或数字安全解析为正有限数，非法或非正时返回 null。 */
function parsePositivePrice(raw: string | number | null | undefined): number | null {
  if (raw === null || raw === undefined) return null
  const text = String(raw).trim().replace(/,/g, '')
  if (!text) return null
  const num = Number(text)
  return Number.isFinite(num) && num > 0 ? num : null
}

/** 计算实际成交价相对于目标策略价的绝对偏差比例。 */
export function calcPriceRelativeDiff(actualPrice: number, targetPrice: number): number {
  return Math.abs(actualPrice - targetPrice) / targetPrice
}

/**
 * 买入按价格自动匹配最接近的待执行（PENDING）策略档位：
 * 仅在相对偏差不超过 tolerance（默认 ±5%）时返回最接近的一档，否则返回 null。
 */
export function findBestBuyStrategyRow(
  rows: readonly StrategyRow[],
  buyPrice: string | number | null | undefined,
  tolerance = DEFAULT_STRATEGY_MATCH_TOLERANCE,
): StrategyRow | null {
  const actual = parsePositivePrice(buyPrice)
  if (actual === null) return null

  let best: { row: StrategyRow; diff: number } | null = null
  for (const row of rows) {
    if (row.status !== 'PENDING') continue
    const target = parsePositivePrice(row.buyPrice)
    if (target === null) continue
    const diff = calcPriceRelativeDiff(actual, target)
    if (diff > tolerance) continue
    if (
      best === null ||
      diff < best.diff - 1e-12 ||
      (Math.abs(diff - best.diff) <= 1e-12 && row.sortOrder < best.row.sortOrder)
    ) {
      best = { row, diff }
    }
  }
  return best ? best.row : null
}

/**
 * 卖出按价格自动匹配已买入（BOUGHT）策略档位 ID 列表：
 * 1. 优先用当前卖出价匹配填写了 sellPrice 的 BOUGHT 档位（偏差 ≤ tolerance 中最接近的一档）；
 * 2. 若未命中，则对未填写 sellPrice 但填写了 buyPrice 的 BOUGHT 档位，用待卖批次买入价兜底匹配。
 */
export function findBestSellStrategyRows(
  rows: readonly StrategyRow[],
  sellPrice: string | number | null | undefined,
  lotBuyPrices: ReadonlyArray<string | number | null | undefined> = [],
  tolerance = DEFAULT_STRATEGY_MATCH_TOLERANCE,
): string[] {
  const boughtRows = rows.filter((row) => row.status === 'BOUGHT')
  if (boughtRows.length === 0) return []

  const actualSell = parsePositivePrice(sellPrice)
  if (actualSell !== null) {
    let bestBySell: { row: StrategyRow; diff: number } | null = null
    for (const row of boughtRows) {
      const targetSell = parsePositivePrice(row.sellPrice)
      if (targetSell === null) continue
      const diff = calcPriceRelativeDiff(actualSell, targetSell)
      if (diff > tolerance) continue
      if (
        bestBySell === null ||
        diff < bestBySell.diff - 1e-12 ||
        (Math.abs(diff - bestBySell.diff) <= 1e-12 && row.sortOrder < bestBySell.row.sortOrder)
      ) {
        bestBySell = { row, diff }
      }
    }
    if (bestBySell !== null) {
      return [bestBySell.row.id]
    }
  }

  const parsedLotBuys = lotBuyPrices
    .map((price) => parsePositivePrice(price))
    .filter((price): price is number => price !== null)
  if (parsedLotBuys.length === 0) return []

  let bestByBuy: { row: StrategyRow; diff: number } | null = null
  for (const row of boughtRows) {
    if (parsePositivePrice(row.sellPrice) !== null) continue
    const targetBuy = parsePositivePrice(row.buyPrice)
    if (targetBuy === null) continue
    for (const lotBuy of parsedLotBuys) {
      const diff = calcPriceRelativeDiff(lotBuy, targetBuy)
      if (diff > tolerance) continue
      if (
        bestByBuy === null ||
        diff < bestByBuy.diff - 1e-12 ||
        (Math.abs(diff - bestByBuy.diff) <= 1e-12 && row.sortOrder < bestByBuy.row.sortOrder)
      ) {
        bestByBuy = { row, diff }
      }
    }
  }
  return bestByBuy ? [bestByBuy.row.id] : []
}

/** 格式化策略档位下拉选项展示文案，突出买入价、卖出价、数量与备注。 */
export function formatStrategyRowOptionLabel(
  row: StrategyRow,
  index: number,
  options: { currencySymbol: string; unitLabel: string },
): string {
  const parts: string[] = [`#${index + 1}`]
  if (row.buyPrice) {
    const qtySuffix = row.buyQty ? ` × ${Number(row.buyQty)}${options.unitLabel}` : ''
    parts.push(`买 ${options.currencySymbol}${Number(row.buyPrice)}${qtySuffix}`)
  }
  if (row.sellPrice) {
    const qtySuffix = row.sellQty ? ` × ${Number(row.sellQty)}${options.unitLabel}` : ''
    parts.push(`卖 ${options.currencySymbol}${Number(row.sellPrice)}${qtySuffix}`)
  }
  if (row.note) {
    parts.push(row.note)
  }
  return parts.join(' | ')
}
