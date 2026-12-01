import { expect, test, type Page, type Route } from '@playwright/test'
import type { Trade } from '../src/api/types'

/** 统一返回 JSON 模拟响应，避免 E2E 访问真实后端或本地账本。 */
async function respond(route: Route, body: unknown, status = 200) {
  await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

/** 构造 25 条（15 买 10 卖）时间递增的模拟交易流水，用于验证时间倒序与每页 10 条分页。 */
function fixtureTrades(): Trade[] {
  const list: Trade[] = []
  for (let i = 1; i <= 25; i += 1) {
    const day = String(Math.min(28, i)).padStart(2, '0')
    const side: 'BUY' | 'SELL' = i <= 15 ? 'BUY' : 'SELL'
    list.push({
      id: `trade-${String(i).padStart(2, '0')}`,
      accountId: 'account-a',
      securityId: 'security-a',
      strategyId: 'default',
      side,
      executedAt: `2026-11-${day}T02:00:00Z`,
      qty: '100.0000',
      price: `${(10 + i * 0.1).toFixed(3)}000`,
      grossAmount: `${(1000 + i * 10).toFixed(4)}`,
      feesTotal: '5.0000',
      commission: '5.0000',
      stampDuty: '0.0000',
      transferFee: '0.0000',
      otherFee: '0.0000',
      revision: 1,
      status: 'ACTIVE',
      memo: `第${String(i).padStart(2, '0')}笔流水`,
      currency: 'CNY',
      market: 'SH',
      symbol: '600519',
      name: '贵州茅台',
      securityType: 'STOCK',
    })
  }
  return list
}

/** 拦截个股详情接口，并记录 /trades 请求参数与调用次数。 */
async function mockDetailPage(page: Page) {
  const tradeRequests: Array<{ accountId: string | null; securityId: string | null }> = []
  const trades = fixtureTrades()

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
    if (path === '/dashboard') {
      return respond(route, {
        accountId: 'account-a',
        currency: 'CNY',
        asOf: '2026-11-28T03:00:00Z',
        pollAfterSeconds: 60,
        summary: {
          marketValue: '2200.0000',
          totalBuyCashOut: '2005.0000',
          totalSellCashIn: '0.0000',
          realizedPnl: '0.0000',
          unrealizedPnl: '195.0000',
          unrealizedReturnPct: '9.725686',
          valuationStatus: 'fresh',
          totalOpenPositions: 1,
          quotedOpenPositions: 1,
          staleOpenPositions: 0,
        },
        pendingRefreshScopes: [],
        positions: [],
        quotes: [],
      })
    }
    if (path === '/securities') {
      return respond(route, [{ id: 'security-a', market: 'SH', symbol: '600519', name: '贵州茅台', currency: 'CNY' }])
    }
    if (path.endsWith('/intraday')) {
      return respond(route, {
        symbol: 'SH:600519',
        currency: 'CNY',
        tradingDate: '2026-11-28',
        points: [{ time: '2026-11-28T02:00:00Z', price: '11.000000' }],
        quote: {
          symbol: 'SH:600519',
          securityId: 'security-a',
          market: 'SH',
          currency: 'CNY',
          lastPrice: '11.000000',
          prevClose: '10.800000',
          changePct: '1.851852',
          sourceTime: '2026-11-28T02:00:00Z',
          fetchedAt: '2026-11-28T02:00:00Z',
          provider: 'fixture',
          isStale: false,
        },
        provider: 'fixture',
        fetchedAt: '2026-11-28T02:00:00Z',
        isStale: false,
        error: null,
      })
    }
    if (path.endsWith('/lots')) {
      return respond(route, {
        accountId: 'account-a',
        strategyId: 'default',
        lots: [
          {
            id: '11111111-lot-open',
            buyTradeId: 'trade-01',
            accountId: 'account-a',
            securityId: 'security-a',
            strategyId: 'default',
            cycleId: 'cycle-a',
            originalQty: '200.0000',
            originalCost: '2005.0000',
            remainingQty: '200.0000',
            remainingCost: '2005.0000',
            unitCost: '10.025000',
            purchasePrice: '10.000000',
            executedAt: '2026-11-20T02:00:00Z',
            status: 'OPEN',
            targets: [],
            unrealizedPnl: '195.0000',
            unrealizedReturnPct: '9.725686',
            effectiveTarget: null,
          },
        ],
        summary: {
          remainingQty: '200.0000',
          remainingCost: '2005.0000',
          realizedPnl: '0.0000',
          unrealizedPnl: '195.0000',
          unrealizedReturnPct: '9.725686',
          lastSellPrice: null,
          lastSellAt: null,
          vsLastSellPct: null,
        },
        closedLotCount: 0,
        closedTradeDetails: [],
        needsRefresh: false,
        quote: null,
      })
    }
    if (path === '/trades') {
      tradeRequests.push({
        accountId: url.searchParams.get('accountId'),
        securityId: url.searchParams.get('securityId'),
      })
      return respond(route, trades)
    }
    if (path === '/watchlist' || path.endsWith('/strategy-rows')) {
      return respond(route, [])
    }
    return respond(route, {})
  })

  return { tradeRequests }
}

test('桌面端持仓批次下方交易明细默认收起，展开后每页 10 条分页并支持筛选', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 900 })
  const { tradeRequests } = await mockDetailPage(page)

  await page.goto('/security/SH/600519')
  await expect(page.getByText('持仓批次')).toBeVisible()

  const card = page.getByTestId('security-trade-list-card')
  const toggleBtn = page.getByTestId('security-trade-list-toggle')
  await expect(card).toBeVisible()
  await expect(toggleBtn).toHaveAttribute('aria-expanded', 'false')
  await expect(card.locator('.security-trades-table')).toHaveCount(0)
  expect(tradeRequests).toHaveLength(0)

  // 点击展开后按当前账户与标的懒加载
  await toggleBtn.click()
  await expect(toggleBtn).toHaveAttribute('aria-expanded', 'true')
  await expect.poll(() => tradeRequests.length).toBe(1)
  expect(tradeRequests[0]).toEqual({ accountId: 'account-a', securityId: 'security-a' })

  // 第 1 页：倒序前 10 条（第 25 笔 -> 第 16 笔）
  const rows = card.locator('.security-trades-table .el-table__body tbody tr')
  await expect(rows).toHaveCount(10)
  await expect(rows.first()).toContainText('第25笔流水')
  await expect(rows.last()).toContainText('第16笔流水')
  await expect(card).toContainText('共 25 条')

  // 翻至第 2 页：第 15 笔 -> 第 06 笔
  await card.locator('.el-pagination .el-pager li', { hasText: '2' }).click()
  await expect(rows).toHaveCount(10)
  await expect(rows.first()).toContainText('第15笔流水')
  await expect(rows.last()).toContainText('第06笔流水')

  // 翻至第 3 页：最后 5 条（第 05 笔 -> 第 01 笔）
  await card.locator('.el-pagination .el-pager li', { hasText: '3' }).click()
  await expect(rows).toHaveCount(5)
  await expect(rows.first()).toContainText('第05笔流水')
  await expect(rows.last()).toContainText('第01笔流水')

  // 收起后隐藏表格
  await toggleBtn.click()
  await expect(toggleBtn).toHaveAttribute('aria-expanded', 'false')
  await expect(card.locator('.security-trades-table')).toHaveCount(0)
})

test('移动端持仓批次下方交易明细默认收起，展开分页正常且零横向溢出', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const { tradeRequests } = await mockDetailPage(page)

  await page.goto('/security/SH/600519')
  const card = page.getByTestId('security-trade-list-card')
  const toggleBtn = page.getByTestId('security-trade-list-toggle')

  await expect(card).toBeVisible()
  await expect(toggleBtn).toHaveAttribute('aria-expanded', 'false')
  expect(tradeRequests).toHaveLength(0)

  await toggleBtn.click()
  await expect(toggleBtn).toHaveAttribute('aria-expanded', 'true')
  await expect(card.locator('.m-trade-item')).toHaveCount(10)
  await expect(card).toContainText('1 / 3')

  // 下一页
  await card.getByRole('button', { name: '下一页' }).click()
  await expect(card.locator('.m-trade-item')).toHaveCount(10)
  await expect(card).toContainText('2 / 3')

  // 第 3 页剩 5 条
  await card.getByRole('button', { name: '下一页' }).click()
  await expect(card.locator('.m-trade-item')).toHaveCount(5)
  await expect(card).toContainText('3 / 3')

  // 校验零横向溢出
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  expect(overflow).toBeLessThanOrEqual(0)
})
