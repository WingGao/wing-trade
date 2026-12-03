import { expect, test, type BrowserContext, type Page, type Route } from '@playwright/test'

interface MockAccount {
  id: string
  name: string
  currency: 'CNY' | 'USD'
  broker?: string | null
}

/** 统一返回模拟 JSON 响应，避免触碰真实后端与本地数据库。 */
async function respond(route: Route, body: unknown, status = 200): Promise<void> {
  await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

/** 构造按用户与账户隔离的模拟后端，支持多标签页并发访问、代管视角与账户增改。 */
async function installMultiAccountApi(target: Page | BrowserContext) {
  const adminUser = {
    id: 'user-admin',
    email: 'admin@example.com',
    displayName: 'Admin',
    role: 'ADMIN',
    status: 'ACTIVE',
    isDefaultAdmin: true,
    createdAt: '2026-11-25T00:00:00Z',
  }
  const aliceUser = {
    id: 'user-alice',
    email: 'alice@example.com',
    displayName: 'Alice',
    role: 'USER',
    status: 'ACTIVE',
    isDefaultAdmin: false,
    createdAt: '2026-11-26T00:00:00Z',
  }

  const accountsByUser: Record<string, MockAccount[]> = {
    'user-admin': [
      { id: 'acc-cn-1', name: 'A股主账户', currency: 'CNY', broker: '华泰' },
      { id: 'acc-us-1', name: '盈透美股', currency: 'USD', broker: 'IBKR' },
    ],
    'user-alice': [
      { id: 'alice-cn-1', name: 'Alice A股', currency: 'CNY', broker: '招商' },
    ],
  }

  const securities = [
    { id: 'sec-600519', market: 'SH', symbol: '600519', name: '贵州茅台', currency: 'CNY', securityType: 'STOCK' },
    { id: 'sec-aapl', market: 'US', symbol: 'AAPL', name: 'Apple', currency: 'USD', securityType: 'STOCK' },
  ]

  const dashboardRequests: Array<{ actingUserId: string; accountId: string }> = []
  const tradesRequests: Array<{ actingUserId: string; accountId: string }> = []
  const lotsRequests: Array<{ actingUserId: string; accountId: string; strategyId: string }> = []
  let createdSeq = 0

  /** 构造指定账户的首页估值快照，附带专属标的便于断言视图归属。 */
  function buildDashboard(account: MockAccount) {
    const isUs = account.currency === 'USD'
    const sec = isUs ? securities[1]! : securities[0]!
    return {
      accountId: account.id,
      currency: account.currency,
      asOf: '2026-12-03T02:30:00Z',
      marketSessionOpen: true,
      marketSession: 'regular',
      pollAfterSeconds: 60,
      pendingRefreshScopes: [],
      quotes: [
        {
          symbol: `${sec.market}:${sec.symbol}`,
          name: sec.name,
          lastPrice: isUs ? '220.00' : '1500.00',
          changePct: '1.25',
          asOf: '2026-12-03T02:30:00Z',
          provider: 'mock',
          isStale: false,
        },
      ],
      positions: [
        {
          accountId: account.id,
          securityId: sec.id,
          market: sec.market,
          symbol: sec.symbol,
          name: sec.name,
          currency: sec.currency,
          securityType: sec.securityType,
          strategyId: `strat-${account.id}`,
          sharesOpen: '100',
          costRemaining: isUs ? '20000.00' : '140000.00',
          avgCost: isUs ? '200.00' : '1400.00',
          realizedPnl: '0.00',
          marketValue: isUs ? '22000.00' : '150000.00',
          unrealizedPnl: isUs ? '2000.00' : '10000.00',
          unrealizedReturnPct: '0.0714',
          quote: {
            symbol: `${sec.market}:${sec.symbol}`,
            name: sec.name,
            lastPrice: isUs ? '220.00' : '1500.00',
            changePct: '1.25',
            asOf: '2026-12-03T02:30:00Z',
            provider: 'mock',
            isStale: false,
          },
          lowestPriceGroup: null,
          needsRefresh: false,
        },
      ],
      summary: {
        marketValue: isUs ? '22000.00' : '150000.00',
        totalBuyCashOut: isUs ? '20000.00' : '140000.00',
        totalSellCashIn: '0.00',
        realizedPnl: '0.00',
        unrealizedPnl: isUs ? '2000.00' : '10000.00',
        unrealizedReturnPct: '0.0714',
        valuationStatus: 'fresh',
        totalOpenPositions: 1,
        quotedOpenPositions: 1,
        staleOpenPositions: 0,
      },
    }
  }

  await target.route('**/api/v1/**', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname.replace('/api/v1', '')
    const actingUserId = req.headers()['x-acting-user-id'] ?? ''
    const effectiveUserId = actingUserId || adminUser.id
    const userAccounts = accountsByUser[effectiveUserId] ?? []

    if (path === '/auth/me') {
      return respond(route, { user: adminUser })
    }
    if (path === `/admin/users/${aliceUser.id}`) {
      return respond(route, aliceUser)
    }
    if (path === '/admin/users') {
      return respond(route, [adminUser, aliceUser])
    }
    if (path === '/accounts' && req.method() === 'GET') {
      return respond(route, userAccounts)
    }
    if (path === '/accounts' && req.method() === 'POST') {
      const payload = req.postDataJSON() as { name: string; currency: 'CNY' | 'USD'; broker?: string | null }
      createdSeq += 1
      const created: MockAccount = {
        id: `acc-new-${createdSeq}`,
        name: payload.name,
        currency: payload.currency,
        broker: payload.broker ?? null,
      }
      userAccounts.push(created)
      return respond(route, created)
    }
    if (path.startsWith('/accounts/') && req.method() === 'PATCH') {
      const targetId = path.replace('/accounts/', '')
      const payload = req.postDataJSON() as { name?: string; broker?: string | null }
      const existing = userAccounts.find((item) => item.id === targetId)
      if (!existing) return respond(route, { error: { message: '账户不存在' } }, 404)
      if (payload.name !== undefined) existing.name = payload.name
      if (payload.broker !== undefined) existing.broker = payload.broker
      return respond(route, existing)
    }
    if (path === '/dashboard') {
      const requestedId = url.searchParams.get('accountId') ?? ''
      dashboardRequests.push({ actingUserId, accountId: requestedId })
      const account = userAccounts.find((item) => item.id === requestedId) ?? userAccounts[0]!
      return respond(route, buildDashboard(account))
    }
    if (path === '/watchlist') {
      return respond(route, [])
    }
    if (path === '/trades') {
      const requestedId = url.searchParams.get('accountId') ?? ''
      tradesRequests.push({ actingUserId, accountId: requestedId })
      const account = userAccounts.find((item) => item.id === requestedId)
      const sec = account?.currency === 'USD' ? securities[1]! : securities[0]!
      return respond(route, [
        {
          id: `trade-${requestedId || 'all'}`,
          accountId: requestedId,
          securityId: sec.id,
          market: sec.market,
          symbol: sec.symbol,
          name: sec.name,
          currency: sec.currency,
          side: 'BUY',
          qty: '100',
          price: sec.currency === 'USD' ? '200.00' : '1400.00',
          feesTotal: '5.00',
          commission: '5.00',
          stampDuty: '0.00',
          transferFee: '0.00',
          otherFee: '0.00',
          executedAt: '2026-12-01T02:00:00Z',
          status: 'ACTIVE',
          revision: 1,
        },
      ])
    }
    if (path === '/analytics/summary') {
      return respond(route, {
        totalBuyCashOut: '10000.00',
        totalSellCashIn: '0.00',
        realizedPnl: '0.00',
        remainingCost: '10000.00',
      })
    }
    if (path === '/analytics/cycles') {
      return respond(route, [])
    }
    if (path === '/securities') {
      const q = (url.searchParams.get('q') ?? '').toUpperCase()
      return respond(route, q ? securities.filter((item) => item.symbol.includes(q)) : securities)
    }
    if (path.startsWith('/securities/') && path.endsWith('/lots')) {
      const securityId = path.split('/')[2] ?? ''
      const accountId = url.searchParams.get('accountId') ?? ''
      const strategyId = url.searchParams.get('strategyId') ?? ''
      lotsRequests.push({ actingUserId, accountId, strategyId })
      const sec = securities.find((item) => item.id === securityId) ?? securities[0]!
      return respond(route, {
        security: sec,
        quote: {
          symbol: `${sec.market}:${sec.symbol}`,
          name: sec.name,
          lastPrice: sec.currency === 'USD' ? '220.00' : '1500.00',
          changePct: '1.25',
          asOf: '2026-12-03T02:30:00Z',
          provider: 'mock',
          isStale: false,
        },
        lots: [],
        summary: {
          sharesOpen: '0',
          costRemaining: '0',
          avgCost: null,
          marketValue: '0',
          unrealizedPnl: '0',
          unrealizedReturnPct: null,
          realizedPnl: '0',
        },
        needsRefresh: false,
        strategyId: strategyId || `strat-${accountId}`,
        profitSetting: null,
      })
    }
    if (path.includes('/intraday')) {
      return respond(route, {
        symbol: 'SH:600519',
        date: '2026-12-03',
        seriesKind: 'intraday',
        points: [],
        quote: null,
      })
    }
    if (path.includes('/profit-settings')) {
      return respond(route, null)
    }
    if (path.includes('/strategies/')) {
      return respond(route, { rows: [] })
    }
    if (path === '/quotes/stream') {
      return route.fulfill({
        status: 200,
        headers: { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' },
        body: 'event: snapshot\ndata: {"serverTime":"2026-12-03T10:30:00+08:00","provider":"mock","streamState":"mock","quotes":[]}\n\n',
      })
    }
    return respond(route, {})
  })

  return { dashboardRequests, tradesRequests, lotsRequests }
}

test.describe('URL 路径携带账户信息与多账户并行查看', () => {
  test('裸路径自动补全 /a/:accountId 并保留 hash，旧 query accountId 自动迁移为路径', async ({ page }) => {
    const tracker = await installMultiAccountApi(page)

    await page.goto('/dashboard#SH:600519')
    await expect(page).toHaveURL(/\/a\/acc-cn-1\/dashboard#SH:600519$/)
    await expect(page).toHaveTitle('[A股主账户] 总览 - 交易账本')

    await page.goto('/security/US/AAPL?accountId=acc-us-1&strategyId=strat-custom')
    await expect(page).toHaveURL(/\/a\/acc-us-1\/security\/US\/AAPL\?strategyId=strat-custom$/)
    await expect(page).toHaveTitle('[盈透美股] 持仓详情 - 交易账本')
    await expect
      .poll(() =>
        tracker.lotsRequests.some(
          (item) => item.accountId === 'acc-us-1' && item.strategyId === 'strat-custom',
        ),
      )
      .toBe(true)
  })

  test('双标签页并发打开不同账户互不干扰，各自刷新与主导航均保持对应账户路径', async ({ browser }) => {
    const context = await browser.newContext()
    const tracker = await installMultiAccountApi(context)
    const tabCn = await context.newPage()
    const tabUs = await context.newPage()

    await tabCn.goto('/a/acc-cn-1/dashboard')
    await tabUs.goto('/a/acc-us-1/dashboard')

    await expect(tabCn).toHaveURL(/\/a\/acc-cn-1\/dashboard$/)
    await expect(tabUs).toHaveURL(/\/a\/acc-us-1\/dashboard$/)
    await expect(tabCn).toHaveTitle('[A股主账户] 总览 - 交易账本')
    await expect(tabUs).toHaveTitle('[盈透美股] 总览 - 交易账本')
    await expect(tabCn.locator('.ap-list')).toContainText('贵州茅台')
    await expect(tabUs.locator('.ap-list')).toContainText('Apple')

    // 两个标签页各自刷新，不因共享 localStorage 串账户
    await tabCn.reload()
    await tabUs.reload()
    await expect(tabCn).toHaveURL(/\/a\/acc-cn-1\/dashboard$/)
    await expect(tabUs).toHaveURL(/\/a\/acc-us-1\/dashboard$/)
    await expect(tabCn.locator('.ap-list')).toContainText('贵州茅台')
    await expect(tabUs.locator('.ap-list')).toContainText('Apple')

    // 两个标签页分别导航到交易流水，URL 与接口请求均保持各自账户
    await tabCn.getByRole('menuitem', { name: '交易流水 Trades' }).click()
    await tabUs.getByRole('menuitem', { name: '交易流水 Trades' }).click()
    await expect(tabCn).toHaveURL(/\/a\/acc-cn-1\/trades$/)
    await expect(tabUs).toHaveURL(/\/a\/acc-us-1\/trades$/)
    await expect(tabCn).toHaveTitle('[A股主账户] 交易流水 - 交易账本')
    await expect(tabUs).toHaveTitle('[盈透美股] 交易流水 - 交易账本')
    await expect.poll(() => tracker.tradesRequests.some((item) => item.accountId === 'acc-cn-1')).toBe(true)
    await expect.poll(() => tracker.tradesRequests.some((item) => item.accountId === 'acc-us-1')).toBe(true)

    await context.close()
  })

  test('顶栏切换账户更新 URL 并支持浏览器前进后退，重命名账户同步更新标签页标题', async ({ page }) => {
    await installMultiAccountApi(page)
    await page.goto('/a/acc-cn-1/dashboard')
    await expect(page).toHaveTitle('[A股主账户] 总览 - 交易账本')

    // 顶栏切换到美股账户
    await page.locator('.topbar-account .el-select').click()
    await page.getByRole('option', { name: '盈透美股 (USD)' }).click()
    await expect(page).toHaveURL(/\/a\/acc-us-1\/dashboard$/)
    await expect(page).toHaveTitle('[盈透美股] 总览 - 交易账本')
    await expect(page.locator('.ap-list')).toContainText('Apple')

    // 浏览器后退回到 A 股账户，前进回到美股账户
    await page.goBack()
    await expect(page).toHaveURL(/\/a\/acc-cn-1\/dashboard$/)
    await expect(page).toHaveTitle('[A股主账户] 总览 - 交易账本')
    await expect(page.locator('.ap-list')).toContainText('贵州茅台')

    await page.goForward()
    await expect(page).toHaveURL(/\/a\/acc-us-1\/dashboard$/)
    await expect(page).toHaveTitle('[盈透美股] 总览 - 交易账本')

    // 编辑重命名当前账户后，标签页标题实时更新
    await page.getByRole('button', { name: '费率设置' }).click()
    const nameInput = page.locator('.el-dialog').getByPlaceholder('例如：招商证券 / 盈透美股')
    await nameInput.fill('美股核心仓')
    await page.locator('.el-dialog').getByRole('button', { name: '保存修改' }).click()
    await expect(page).toHaveTitle('[美股核心仓] 总览 - 交易账本')
  })

  test('非法账户 ID 回退到默认账户，管理员代管视角组合 /u/:userId/a/:accountId 并展示双标识标题', async ({ page }) => {
    await installMultiAccountApi(page)

    // 访问不存在的账户 ID -> 自动回退到默认账户并修正 URL
    await page.goto('/a/non-existent-account/dashboard')
    await expect(page).toHaveURL(/\/a\/acc-cn-1\/dashboard$/)
    await expect(page).toHaveTitle('[A股主账户] 总览 - 交易账本')

    // 管理员代管视角 -> 自动补全目标用户的账户 ID
    await page.goto('/u/user-alice/dashboard')
    await expect(page).toHaveURL(/\/u\/user-alice\/a\/alice-cn-1\/dashboard$/)
    await expect(page).toHaveTitle('[Alice · Alice A股] 总览 - 交易账本')

    // 退出代管视角 -> 返回管理员自己的默认账户路径
    await page.getByRole('button', { name: '返回我的账户' }).click()
    await expect(page).toHaveURL(/\/a\/acc-cn-1\/dashboard$/)
    await expect(page).toHaveTitle('[A股主账户] 总览 - 交易账本')
  })
})
