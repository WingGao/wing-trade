import { expect, test, type Page, type Route } from '@playwright/test'

/** 统一返回 JSON 模拟响应。 */
async function respond(route: Route, body: unknown, status = 200) {
  await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

/** 构造 10 根前复权 K 线测试数据。 */
function fixtureBars(startPrice: number) {
  return Array.from({ length: 10 }, (_, idx) => {
    const open = startPrice + idx * 0.5
    const close = open + (idx % 2 === 0 ? 0.6 : -0.3)
    const high = Math.max(open, close) + 0.4
    const low = Math.min(open, close) - 0.4
    const prevClose = idx > 0 ? startPrice + (idx - 1) * 0.5 + ((idx - 1) % 2 === 0 ? 0.6 : -0.3) : null
    return {
      date: `2026-11-${String(10 + idx).padStart(2, '0')}`,
      open: open.toFixed(6),
      high: high.toFixed(6),
      low: low.toFixed(6),
      close: close.toFixed(6),
      volume: String(15000 + idx * 2500),
      prevClose: prevClose !== null ? prevClose.toFixed(6) : null,
      changePct: prevClose !== null ? (((close - prevClose) / prevClose) * 100).toFixed(2) : null,
      amplitudePct: prevClose !== null ? (((high - low) / prevClose) * 100).toFixed(2) : null,
    }
  })
}

/** 拦截个股详情页全部 API 并记录多周期图表请求。 */
async function mockMultiPeriodDetail(page: Page) {
  const requestedPeriods: string[] = []

  await page.route('**/api/v1/**', async (route) => {
    const url = new URL(route.request().url())
    const path = url.pathname.replace('/api/v1', '')

    if (path === '/auth/me') {
      return respond(route, {
        user: {
          id: 'admin-1',
          email: 'admin@localhost',
          displayName: '默认管理员',
          role: 'ADMIN',
          status: 'ACTIVE',
          isDefaultAdmin: true,
          createdAt: '2026-11-18T00:00:00Z',
        },
      })
    }
    if (path === '/accounts') {
      return respond(route, [{ id: 'account-a', name: '主账户', currency: 'CNY' }])
    }
    if (path === '/securities') {
      return respond(route, [
        { id: 'sec-1', market: 'SH', symbol: '600519', name: '贵州茅台', securityType: 'STOCK', currency: 'CNY' },
      ])
    }
    if (path === '/securities/sec-1/lots') {
      return respond(route, {
        securityId: 'sec-1',
        accountId: 'account-a',
        strategyId: 'default',
        currency: 'CNY',
        quote: { symbol: 'SH:600519', lastPrice: '1505.000000', prevClose: '1490.000000', changePct: '1.01', isStale: false },
        lots: [],
        closedTradeDetails: [],
        closedLotCount: 0,
        needsRefresh: false,
        summary: {
          remainingQty: '0.0000',
          remainingCost: '0.0000',
          realizedPnl: '0.0000',
          unrealizedPnl: null,
          unrealizedReturnPct: null,
        },
      })
    }
    if (path === '/securities/sec-1/intraday') {
      return respond(route, {
        symbol: 'SH:600519',
        currency: 'CNY',
        tradingDate: '2026-12-01',
        seriesKind: 'intraday',
        points: [
          { time: '2026-12-01T09:31:00+08:00', price: '1495.000000' },
          { time: '2026-12-01T10:00:00+08:00', price: '1505.000000' },
        ],
        quote: { symbol: 'SH:600519', lastPrice: '1505.000000', prevClose: '1490.000000', changePct: '1.01', isStale: false },
        provider: 'eastmoney-intraday',
        fetchedAt: '2026-12-01T10:00:00+08:00',
        isStale: false,
        error: null,
      })
    }
    if (path === '/securities/sec-1/chart') {
      const period = url.searchParams.get('period') ?? 'day'
      requestedPeriods.push(period)
      return respond(route, {
        symbol: 'SH:600519',
        currency: 'CNY',
        period,
        seriesKind: 'kline',
        adjust: 'qfq',
        tradingDate: '2026-11-19',
        asOfDate: '2026-11-19',
        bars: fixtureBars(period === 'quarter' ? 1400 : 1490),
        provider: 'longbridge-kline',
        fetchedAt: '2026-12-01T10:00:00+08:00',
        isStale: false,
        error: null,
      })
    }
    if (path === '/watchlist' || path === '/securities/sec-1/strategy-rows' || path === '/trades') {
      return respond(route, [])
    }
    if (path === '/quotes/stream') {
      return route.abort()
    }
    return respond(route, {})
  })

  return { requestedPeriods }
}

test.describe('股价图多周期切换（分时 / 日K / 周K / 月K / 季K）', () => {
  test('桌面端可平滑切换 5 个周期并正确渲染 Lightweight Charts K 线', async ({ page }) => {
    const { requestedPeriods } = await mockMultiPeriodDetail(page)
    await page.goto('/security/SH/600519')

    await expect(page.getByRole('tablist', { name: '股价图周期切换' })).toBeVisible()
    await expect(page.getByRole('img', { name: '当前交易日股价走势图' })).toBeVisible()

    // 切换日K / 周K / 月K / 季K
    for (const label of ['日K', '周K', '月K', '季K']) {
      await page.getByRole('button', { name: label, exact: true }).click()
      await expect(page.getByRole('img', { name: '前复权 K 线蜡烛图' })).toBeVisible()
      await expect(page.locator('.kline-canvas-host canvas').first()).toBeVisible()
      await expect(page.locator('.kline-ma-list')).toContainText('MA5')
    }
    expect(requestedPeriods).toEqual(['day', 'week', 'month', 'quarter'])

    // 切回分时
    await page.getByRole('button', { name: '分时', exact: true }).click()
    await expect(page.getByRole('img', { name: '当前交易日股价走势图' })).toBeVisible()
  })

  test('移动端 390x844 展开图表并切换周期时零横向溢出', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await mockMultiPeriodDetail(page)
    await page.goto('/security/SH/600519')

    await page.locator('.m-chart-box .m-collapse-head').click()
    await expect(page.getByRole('tablist', { name: '移动端股价图周期切换' })).toBeVisible()

    await page.locator('.m-period-tab', { hasText: '日K' }).click()
    await expect(page.locator('.kline-canvas-host canvas').first()).toBeVisible()

    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
    expect(overflow).toBe(false)
  })
})
