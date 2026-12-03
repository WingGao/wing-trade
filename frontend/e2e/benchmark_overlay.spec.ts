import { expect, test, type Page, type Route } from '@playwright/test'
import type { ChartBar } from '../src/api/types'

/** 统一返回 JSON 模拟响应，避免 E2E 访问真实后端或本地账本。 */
async function respond(route: Route, body: unknown, status = 200) {
  await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

/** 构造连续 8 根日 K / 周 K 样本数据。 */
function makeBars(basePrice: number, step: number, pcts: string[]): ChartBar[] {
  return pcts.map((pct, i) => {
    const close = (basePrice + i * step).toFixed(6)
    return {
      date: `2026-11-${String(10 + i).padStart(2, '0')}`,
      open: close,
      high: (basePrice + i * step + step * 0.4).toFixed(6),
      low: (basePrice + i * step - step * 0.4).toFixed(6),
      close,
      volume: String(10000 + i * 500),
      prevClose: i > 0 ? (basePrice + (i - 1) * step).toFixed(6) : null,
      changePct: pct,
      amplitudePct: '1.50',
    }
  })
}

/** 构造 12 个分钟点的分时数据。 */
function makeIntradayPoints(basePrice: number, delta: number): Array<{ time: string; price: string }> {
  const start = new Date('2026-12-03T09:30:00+08:00').getTime()
  return Array.from({ length: 12 }, (_, i) => ({
    time: new Date(start + i * 60_000).toISOString(),
    price: (basePrice + i * delta + (i % 2 === 0 ? 0 : delta * 0.5)).toFixed(6),
  }))
}

interface MockOptions {
  market: 'SH' | 'US' | 'OF'
  symbol: string
  name: string
  securityType: string
  currency: 'CNY' | 'USD'
  failBenchmark?: boolean
}

/** 拦截个股详情接口，覆盖 A 股、美股、场外基金与基准失败降级场景。 */
async function mockBenchmarkDetailPage(page: Page, options: MockOptions) {
  const benchmarkCalls = { intraday: 0, chart: 0 }
  const accountId = options.currency === 'USD' ? 'account-usd' : 'account-cny'
  const securityId = `sec-${options.market.toLowerCase()}-${options.symbol.toLowerCase()}`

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
      return respond(route, [
        { id: 'account-cny', name: 'A股账户', currency: 'CNY' },
        { id: 'account-usd', name: '美股账户', currency: 'USD' },
      ])
    }
    if (path === '/dashboard') {
      return respond(route, {
        accountId,
        currency: options.currency,
        asOf: '2026-12-03T02:00:00Z',
        pollAfterSeconds: 60,
        summary: {
          marketValue: '0.0000',
          totalBuyCashOut: '0.0000',
          totalSellCashIn: '0.0000',
          realizedPnl: '0.0000',
          unrealizedPnl: '0.0000',
          unrealizedReturnPct: null,
          valuationStatus: 'empty',
          totalOpenPositions: 0,
          quotedOpenPositions: 0,
          staleOpenPositions: 0,
        },
        pendingRefreshScopes: [],
        positions: [],
        quotes: [],
      })
    }
    if (path === '/watchlist') {
      return respond(route, [])
    }
    if (path === '/securities') {
      return respond(route, [
        {
          id: securityId,
          market: options.market,
          symbol: options.symbol,
          name: options.name,
          securityType: options.securityType,
          currency: options.currency,
        },
      ])
    }
    if (path === '/market/benchmark/intraday') {
      benchmarkCalls.intraday += 1
      if (options.failBenchmark) {
        return respond(route, { error: { code: 'UPSTREAM_ERROR', message: '基准源超时' } }, 500)
      }
      return respond(route, {
        symbol: 'SH:000300',
        name: '沪深300',
        currency: 'CNY',
        tradingDate: '2026-12-03',
        seriesKind: 'intraday',
        points: makeIntradayPoints(3900, 3),
        quote: {
          symbol: 'SH:000300',
          market: 'SH',
          currency: 'CNY',
          lastPrice: '3934.500000',
          prevClose: '3895.000000',
          changePct: '1.014121',
          sourceTime: '2026-12-03T09:41:00+08:00',
          fetchedAt: '2026-12-03T09:41:02+08:00',
          provider: 'eastmoney-intraday',
          isStale: false,
        },
        provider: 'eastmoney-intraday',
        fetchedAt: '2026-12-03T09:41:02+08:00',
        isStale: false,
        error: null,
      })
    }
    if (path === '/market/benchmark/chart') {
      benchmarkCalls.chart += 1
      if (options.failBenchmark) {
        return respond(route, { error: { code: 'UPSTREAM_ERROR', message: '基准 K 线超时' } }, 500)
      }
      const period = url.searchParams.get('period') || 'day'
      return respond(route, {
        symbol: 'SH:000300',
        name: '沪深300',
        currency: 'CNY',
        period,
        seriesKind: 'kline',
        adjust: 'qfq',
        tradingDate: '2026-11-17',
        asOfDate: '2026-11-17',
        bars: makeBars(3900, 12, ['0.30', '0.80', '-0.40', '1.10', '-0.60', '0.90', '0.50', '0.75']),
        provider: 'eastmoney-kline',
        fetchedAt: '2026-12-03T09:41:02+08:00',
        isStale: false,
        error: null,
      })
    }
    if (path.endsWith('/intraday')) {
      return respond(route, {
        symbol: `${options.market}:${options.symbol}`,
        currency: options.currency,
        tradingDate: '2026-12-03',
        seriesKind: options.market === 'OF' ? 'nav' : 'intraday',
        points: makeIntradayPoints(100, 0.2),
        quote: {
          symbol: `${options.market}:${options.symbol}`,
          securityId,
          market: options.market,
          currency: options.currency,
          lastPrice: '102.300000',
          prevClose: '99.500000',
          changePct: '2.814070',
          sourceTime: '2026-12-03T09:41:00+08:00',
          fetchedAt: '2026-12-03T09:41:02+08:00',
          provider: 'fixture',
          isStale: false,
        },
        provider: 'fixture',
        fetchedAt: '2026-12-03T09:41:02+08:00',
        isStale: false,
        error: null,
      })
    }
    if (path.endsWith('/chart')) {
      const period = url.searchParams.get('period') || 'day'
      return respond(route, {
        symbol: `${options.market}:${options.symbol}`,
        currency: options.currency,
        period,
        seriesKind: 'kline',
        adjust: 'qfq',
        tradingDate: '2026-11-17',
        asOfDate: '2026-11-17',
        bars: makeBars(100, 1.5, ['0.60', '1.50', '-0.70', '2.10', '-1.10', '1.80', '0.90', '1.40']),
        provider: 'fixture-kline',
        fetchedAt: '2026-12-03T09:41:02+08:00',
        isStale: false,
        error: null,
      })
    }
    if (path.endsWith('/lots')) {
      return respond(route, {
        accountId,
        strategyId: 'default',
        lots: [],
        closedLotCount: 0,
        realizedPnl: '0.0000',
        summary: {
          remainingQty: '0.0000',
          remainingCost: '0.0000',
          realizedPnl: '0.0000',
          unrealizedPnl: null,
          unrealizedReturnPct: null,
        },
        closedTradeDetails: [],
        quote: null,
        currency: options.currency,
        needsRefresh: false,
      })
    }
    if (path.endsWith('/strategy-rows')) {
      return respond(route, [])
    }
    if (path === '/quotes/stream') {
      return route.abort()
    }
    return respond(route, {})
  })

  return benchmarkCalls
}

test.describe('A股图表叠加沪深300指数对比线', () => {
  test('A股默认开启叠加、分时与K线均展示相关性且开关偏好持久化', async ({ page }) => {
    await mockBenchmarkDetailPage(page, {
      market: 'SH',
      symbol: '600519',
      name: '贵州茅台',
      securityType: 'STOCK',
      currency: 'CNY',
    })

    await page.goto('/security/SH/600519')

    // 1. 分时图默认开启叠加，可见开关、图例与沪深300虚线
    const overlaySwitch = page.getByTestId('benchmark-overlay-switch')
    await expect(overlaySwitch).toBeVisible()
    await expect(page.getByTestId('intraday-benchmark-legend')).toContainText('沪深300')
    await expect(page.getByTestId('intraday-benchmark-line')).toBeVisible()

    // 2. 切换日K，可见 K 线基准图例与收益率相关系数徽章
    await page.getByRole('button', { name: '日K' }).click()
    await expect(page.getByTestId('kline-benchmark-legend')).toContainText('沪深300')
    await expect(page.getByTestId('kline-correlation-badge')).toContainText('相关 r=+1.00')

    // 3. 关闭开关后立即隐藏，且刷新后保持关闭（localStorage 持久化）
    await overlaySwitch.click()
    await expect(page.getByTestId('kline-benchmark-legend')).toHaveCount(0)

    await page.reload()
    await expect(page.getByTestId('benchmark-overlay-switch')).toBeVisible()
    await expect(page.getByTestId('intraday-benchmark-line')).toHaveCount(0)

    // 4. 重新打开后立即恢复叠加
    await page.getByTestId('benchmark-overlay-switch').click()
    await expect(page.getByTestId('intraday-benchmark-line')).toBeVisible()
  })

  test('美股与场外基金不展示沪深300叠加开关，基准异常时静默降级不阻断主图', async ({ page }) => {
    // 1. 美股不展示开关，也不请求基准接口
    const usCalls = await mockBenchmarkDetailPage(page, {
      market: 'US',
      symbol: 'AAPL',
      name: 'Apple',
      securityType: 'STOCK',
      currency: 'USD',
    })
    await page.goto('/security/US/AAPL')
    await expect(page.getByRole('heading', { name: /US:AAPL/ })).toBeVisible()
    await expect(page.getByTestId('benchmark-overlay-switch')).toHaveCount(0)
    expect(usCalls.intraday).toBe(0)

    // 2. 场外基金不展示开关
    await page.unroute('**/api/v1/**')
    const ofCalls = await mockBenchmarkDetailPage(page, {
      market: 'OF',
      symbol: '110020',
      name: '易方达沪深300ETF联接',
      securityType: 'FUND',
      currency: 'CNY',
    })
    await page.goto('/security/OF/110020')
    await expect(page.getByRole('heading', { name: /OF:110020/ })).toBeVisible()
    await expect(page.getByTestId('benchmark-overlay-switch')).toHaveCount(0)
    expect(ofCalls.intraday).toBe(0)

    // 3. A 股基准接口失败时静默降级：个股主图正常显示且无红色/黄色错误告警
    await page.unroute('**/api/v1/**')
    await mockBenchmarkDetailPage(page, {
      market: 'SH',
      symbol: '600519',
      name: '贵州茅台',
      securityType: 'STOCK',
      currency: 'CNY',
      failBenchmark: true,
    })
    await page.goto('/security/SH/600519')
    await expect(page.locator('.intraday-chart svg')).toBeVisible()
    await expect(page.getByTestId('intraday-benchmark-line')).toHaveCount(0)
    await expect(page.locator('.el-alert--warning, .el-alert--error')).toHaveCount(0)
  })

  test('移动端 390x844 展开股价图叠加沪深300并保持零横向溢出', async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 })
    await mockBenchmarkDetailPage(page, {
      market: 'SH',
      symbol: '600519',
      name: '贵州茅台',
      securityType: 'STOCK',
      currency: 'CNY',
    })

    await page.goto('/security/SH/600519')
    await page.getByRole('button', { name: /分时走势图/ }).click()
    await expect(page.getByTestId('benchmark-overlay-switch-mobile')).toBeVisible()
    await expect(page.getByTestId('intraday-benchmark-line')).toBeVisible()

    const intradayOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    )
    expect(intradayOverflow).toBeLessThanOrEqual(0)

    await page.getByRole('button', { name: '日K' }).click()
    await expect(page.getByTestId('kline-benchmark-legend')).toBeVisible()
    const klineOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    )
    expect(klineOverflow).toBeLessThanOrEqual(0)
  })
})
