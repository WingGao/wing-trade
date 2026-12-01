/**
 * 外部行情与资讯站点跳转链接构造工具。
 */

/** 根据市场与证券代码构造雪球个股或场外基金行情页 URL。 */
export function buildXueqiuUrl(market?: string | null, symbol?: string | null): string | null {
  const normalizedMarket = (market ?? '').trim().toUpperCase()
  const normalizedSymbol = (symbol ?? '').trim().toUpperCase()
  if (!normalizedMarket || !normalizedSymbol) return null
  if (normalizedMarket === 'US') {
    return `https://www.xueqiu.com/S/${encodeURIComponent(normalizedSymbol)}`
  }
  if (normalizedMarket === 'OF') {
    const code = normalizedSymbol.startsWith('F') ? normalizedSymbol : `F${normalizedSymbol}`
    return `https://www.xueqiu.com/S/${encodeURIComponent(code)}`
  }
  return `https://www.xueqiu.com/S/${encodeURIComponent(`${normalizedMarket}${normalizedSymbol}`)}`
}
