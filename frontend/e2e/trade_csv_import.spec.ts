import { expect, test, type Page, type Route } from '@playwright/test'
import type { TradeImportRequestPayload } from '../src/api/types'

/** 统一返回 JSON 模拟响应，绝不访问真实后端或本地 ledger.db。 */
async function respond(route: Route, body: unknown, status = 200) {
  await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

/** 拦截个股详情及 CSV 导入相关接口，记录前端发出的试算与提交请求。 */
async function mockSecurityImportApi(page: Page) {
  const previewPayloads: TradeImportRequestPayload[] = []
  const commitPayloads: TradeImportRequestPayload[] = []
  const sellPreviewPayloads: Array<Record<string, unknown>> = []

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
        {
          id: 'account-cn',
          name: '招商A股',
          currency: 'CNY',
          broker: '招商证券',
          commissionRate: '0.000200',
          commissionMin: '5.0000',
          commissionSide: 'BOTH',
          stampDutyRate: '0.000500',
          stampDutySide: 'SELL',
        },
      ])
    }
    if (path === '/dashboard') {
      return respond(route, {
        accountId: 'account-cn',
        currency: 'CNY',
        asOf: '2026-11-28T03:00:00Z',
        pollAfterSeconds: 60,
        summary: {
          marketValue: '2640.0000',
          totalBuyCashOut: '2105.0000',
          totalSellCashIn: '0.0000',
          realizedPnl: '0.0000',
          unrealizedPnl: '535.0000',
          unrealizedReturnPct: '25.415677',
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
    if (path === '/watchlist') {
      return respond(route, [])
    }
    if (path === '/securities') {
      return respond(route, [
        {
          id: 'sec-600519',
          market: 'SH',
          symbol: '600519',
          name: '贵州茅台',
          securityType: 'STOCK',
          status: 'ACTIVE',
          currency: 'CNY',
        },
      ])
    }
    if (path === '/securities/sec-600519/lots') {
      return respond(route, {
        accountId: 'account-cn',
        strategyId: 'strategy-default',
        needsRefresh: false,
        currency: 'CNY',
        realizedPnl: '0.0000',
        quote: {
          symbol: 'SH:600519',
          lastPrice: '13.200000',
          prevClose: '13.000000',
          changePct: '1.538462',
          fetchedAt: '2026-11-28T03:00:00Z',
          isStale: false,
          source: 'mock',
        },
        summary: {
          remainingQty: '200.0000',
          remainingCost: '2105.0000',
          realizedPnl: '0.0000',
          unrealizedPnl: '535.0000',
        },
        lots: [
          {
            id: 'lot-open-1',
            buyTradeId: 'buy-1',
            accountId: 'account-cn',
            securityId: 'sec-600519',
            strategyId: 'strategy-default',
            cycleId: 'cycle-1',
            originalQty: '200.0000',
            originalCost: '2105.0000',
            remainingQty: '200.0000',
            remainingCost: '2105.0000',
            unitCost: '10.525000',
            purchasePrice: '10.500000',
            executedAt: '2026-01-02T02:00:00Z',
            status: 'OPEN',
            targets: [],
          },
        ],
        closedTradeDetails: [],
      })
    }
    if (path === '/securities/sec-600519/intraday') {
      return respond(route, {
        symbol: 'SH:600519',
        currency: 'CNY',
        date: '2026-11-28',
        provider: 'mock',
        fetchedAt: '2026-11-28T03:00:00Z',
        isStale: false,
        seriesKind: 'intraday',
        points: [],
        quote: {
          symbol: 'SH:600519',
          lastPrice: '13.200000',
          prevClose: '13.000000',
          changePct: '1.538462',
          fetchedAt: '2026-11-28T03:00:00Z',
          isStale: false,
          source: 'mock',
        },
      })
    }
    if (path === '/securities/sec-600519/strategy-rows') {
      return respond(route, [])
    }
    if (path === '/securities/sec-600519/trades/import/preview') {
      const payload = route.request().postDataJSON() as TradeImportRequestPayload
      previewPayloads.push(payload)
      const isHighest = payload.matchingMethod === 'HIGHEST_PRICE'
      return respond(route, {
        canImport: true,
        accountId: 'account-cn',
        securityId: 'sec-600519',
        strategyId: 'strategy-default',
        currency: 'CNY',
        matchingMethod: payload.matchingMethod,
        feeAutoApplicable: true,
        summary: {
          totalCount: payload.rows.length,
          buyCount: 2,
          sellCount: 1,
          totalFees: '16.3200',
          realizedPnl: isHighest ? '228.6800' : '528.6800',
          endingQty: '400.0000',
        },
        errors: [],
        items: [
          {
            rowNumber: 2,
            orderIndex: 1,
            executedAt: '2026-01-05T10:15:00+08:00',
            side: 'BUY',
            qty: '200.0000',
            price: '10.500000',
            grossAmount: '2100.0000',
            commission: '5.0000',
            stampDuty: '0.0000',
            transferFee: '0.0000',
            otherFee: '0.0000',
            feesTotal: '5.0000',
            commissionAuto: true,
            stampDutyAuto: true,
            memo: '低位建仓',
            realizedPnl: null,
            matches: [],
          },
          {
            rowNumber: 3,
            orderIndex: 2,
            executedAt: '2026-01-08T14:20:00+08:00',
            side: 'BUY',
            qty: '200.0000',
            price: '12.000000',
            grossAmount: '2400.0000',
            commission: '5.0000',
            stampDuty: '0.0000',
            transferFee: '0.0000',
            otherFee: '0.0000',
            feesTotal: '5.0000',
            commissionAuto: true,
            stampDutyAuto: true,
            memo: '波段加仓',
            realizedPnl: null,
            matches: [],
          },
          {
            rowNumber: 4,
            orderIndex: 3,
            executedAt: '2026-01-15T10:05:00+08:00',
            side: 'SELL',
            qty: '200.0000',
            price: '13.200000',
            grossAmount: '2640.0000',
            commission: '5.0000',
            stampDuty: '1.3200',
            transferFee: '0.0000',
            otherFee: '0.0000',
            feesTotal: '6.3200',
            commissionAuto: true,
            stampDutyAuto: true,
            memo: '高抛止盈（自动算费）',
            realizedPnl: isHighest ? '228.6800' : '528.6800',
            matches: [
              {
                lotId: isHighest ? 'import-row-3' : 'import-row-2',
                sourceRowNumber: isHighest ? 3 : 2,
                buyExecutedAt: isHighest ? '2026-01-08T14:20:00+08:00' : '2026-01-05T10:15:00+08:00',
                buyPrice: isHighest ? '12.000000' : '10.500000',
                matchedQty: '200.0000',
                allocatedBuyCost: isHighest ? '2405.0000' : '2105.0000',
                allocatedSellNet: '2633.6800',
                realizedPnl: isHighest ? '228.6800' : '528.6800',
                matchingMethod: payload.matchingMethod,
              },
            ],
          },
        ],
      })
    }
    if (path === '/securities/sec-600519/trades/import') {
      const payload = route.request().postDataJSON() as TradeImportRequestPayload
      commitPayloads.push(payload)
      return respond(
        route,
        {
          importBatchId: 'batch-001',
          accountId: 'account-cn',
          securityId: 'sec-600519',
          strategyId: 'strategy-default',
          matchingMethod: payload.matchingMethod,
          importedCount: payload.rows.length,
          buyCount: 2,
          sellCount: 1,
          trades: [],
        },
        201,
      )
    }
    if (path === '/trades/sell/preview') {
      const payload = route.request().postDataJSON() as Record<string, unknown>
      sellPreviewPayloads.push(payload)
      return respond(route, {
        currency: 'CNY',
        executedAt: payload.executedAt,
        qty: '100.0000',
        price: '13.200000',
        grossAmount: '1320.0000',
        feesTotal: '5.6600',
        cashIn: '1314.3400',
        realizedPnl: '261.8400',
        matches: [
          {
            lotId: 'lot-open-1',
            buyTradeId: 'buy-1',
            buyExecutedAt: '2026-01-02T02:00:00Z',
            buyPrice: '10.500000',
            buyQty: '200.0000',
            availableQty: '200.0000',
            matchedQty: '100.0000',
            allocatedBuyCost: '1052.5000',
            allocatedSellNet: '1314.3400',
            realizedPnl: '261.8400',
            matchingMethod: payload.matchingMethod ?? 'HIGHEST_PRICE',
          },
        ],
      })
    }
    return respond(route, {})
  })

  await page.route('**/api/v1/quotes/stream**', async (route) => {
    await route.abort()
  })

  return { previewPayloads, commitPayloads, sellPreviewPayloads }
}

test.describe('个股 CSV 交易导入与最高优先匹配策略 E2E', () => {
  test('桌面端支持展示表头示例、切换最低/最高优先试算自动费率并确认导入，以及手动卖出最高优先', async ({ page }) => {
    const tracker = await mockSecurityImportApi(page)
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/security/SH/600519?accountId=account-cn')

    // 1. 打开导入交易弹窗并核对表头、账户费率摘要与示例
    await page.getByRole('button', { name: '导入交易' }).click()
    const dialog = page.getByRole('dialog', { name: /导入交易（CSV）/ })
    await expect(dialog).toBeVisible()
    await expect(dialog).toContainText('自动费率：佣金万2(最低¥5·双向)，印花税万5(仅卖)')
    await expect(dialog).toContainText('成交时间,买卖方向,成交价格,成交数量,备注')

    // 2. 点击「填入示例」自动触发最低优先试算
    await dialog.getByRole('button', { name: '填入示例' }).click()
    await expect(dialog).toContainText('3 笔')
    await expect(dialog).toContainText('528.68')
    expect(tracker.previewPayloads).toHaveLength(1)
    expect(tracker.previewPayloads[0].matchingMethod).toBe('LOWEST_PRICE')

    // 3. 切换为「最高优先」，自动重新触发试算并展示高价匹配结果
    await dialog.locator('.el-radio-button').filter({ hasText: '最高优先' }).click()
    await expect(dialog).toContainText('228.68')
    expect(tracker.previewPayloads).toHaveLength(2)
    expect(tracker.previewPayloads[1].matchingMethod).toBe('HIGHEST_PRICE')

    // 4. 点击「确认导入」提交 HIGHEST_PRICE 批量导入
    await dialog.getByRole('button', { name: /确认导入/ }).click()
    await expect(dialog).not.toBeVisible()
    expect(tracker.commitPayloads).toHaveLength(1)
    expect(tracker.commitPayloads[0].matchingMethod).toBe('HIGHEST_PRICE')
    expect(tracker.commitPayloads[0].rows).toHaveLength(3)

    // 5. 验证手动「卖出配对」抽屉也支持「最高优先」
    await page.getByRole('button', { name: '卖出配对' }).click()
    const drawer = page.getByRole('dialog', { name: /卖出配对工作台/ })
    await expect(drawer).toBeVisible()
    await drawer.locator('.el-radio-button').filter({ hasText: '最高优先' }).click()
    await expect(drawer.getByRole('button', { name: '预览最高优先配对' })).toBeVisible()
    await drawer.locator('.el-form-item').filter({ hasText: '卖出数量' }).locator('input').fill('100')
    await drawer.locator('.el-form-item').filter({ hasText: '卖出价格' }).locator('input').fill('13.2')
    await drawer.getByRole('button', { name: '预览最高优先配对' }).click()
    await expect(drawer).toContainText('261.84')
    expect(tracker.sellPreviewPayloads[0].matchingMethod).toBe('HIGHEST_PRICE')
  })

  test('移动端 390x844 打开导入交易弹窗试算预览零横向溢出', async ({ page }) => {
    await mockSecurityImportApi(page)
    await page.setViewportSize({ width: 390, height: 844 })
    await page.goto('/security/SH/600519?accountId=account-cn')

    await page.getByRole('button', { name: /操作/ }).click()
    await page.getByRole('button', { name: '导入交易' }).click()
    const dialog = page.getByRole('dialog', { name: /导入交易（CSV）/ })
    await expect(dialog).toBeVisible()

    await dialog.getByRole('button', { name: '填入示例' }).click()
    await expect(dialog).toContainText('528.68')

    const overflow = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
    }))
    expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.innerWidth)
  })

  test('总览页查找尚未创建的股票并选中建档后，可直接点击导入交易完成导入', async ({ page }) => {
    const tracker = await mockSecurityImportApi(page)
    let createdSymbol = ''

    await page.route('**/api/v1/securities/lookup**', async (route) => {
      return respond(route, {
        securities: [
          {
            market: 'SZ',
            symbol: '000001',
            name: '平安银行',
            securityType: 'STOCK',
            currency: 'CNY',
          },
        ],
        error: null,
      })
    })
    await page.route('**/api/v1/securities', async (route) => {
      if (route.request().method() === 'POST') {
        const body = route.request().postDataJSON() as Record<string, string>
        createdSymbol = `${body.market}:${body.symbol}`
        return respond(
          route,
          {
            id: 'sec-new-000001',
            market: body.market,
            symbol: body.symbol,
            name: body.name,
            securityType: body.securityType ?? 'STOCK',
            status: 'ACTIVE',
            currency: 'CNY',
          },
          201,
        )
      }
      return respond(route, [])
    })
    await page.route('**/api/v1/securities/sec-new-000001/lots**', async (route) => {
      return respond(route, {
        accountId: 'account-cn',
        strategyId: 'strategy-default',
        needsRefresh: false,
        currency: 'CNY',
        realizedPnl: '0.0000',
        quote: null,
        summary: { remainingQty: '0.0000', remainingCost: '0.0000', realizedPnl: '0.0000', unrealizedPnl: null },
        lots: [],
        closedTradeDetails: [],
      })
    })
    await page.route('**/api/v1/securities/sec-new-000001/trades/import/preview', async (route) => {
      const payload = route.request().postDataJSON() as TradeImportRequestPayload
      tracker.previewPayloads.push(payload)
      return respond(route, {
        canImport: true,
        accountId: 'account-cn',
        securityId: 'sec-new-000001',
        strategyId: 'strategy-default',
        currency: 'CNY',
        matchingMethod: payload.matchingMethod,
        feeAutoApplicable: true,
        summary: { totalCount: payload.rows.length, buyCount: 2, sellCount: 1, totalFees: '16.3200', realizedPnl: '528.6800', endingQty: '200.0000' },
        errors: [],
        items: [],
      })
    })
    await page.route('**/api/v1/securities/sec-new-000001/trades/import', async (route) => {
      const payload = route.request().postDataJSON() as TradeImportRequestPayload
      tracker.commitPayloads.push(payload)
      return respond(
        route,
        {
          importBatchId: 'batch-new-001',
          accountId: 'account-cn',
          securityId: 'sec-new-000001',
          strategyId: 'strategy-default',
          matchingMethod: payload.matchingMethod,
          importedCount: payload.rows.length,
          buyCount: 2,
          sellCount: 1,
          trades: [],
        },
        201,
      )
    })

    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/dashboard')
    await page.getByPlaceholder(/输入证券代码/).fill('000001')
    await page.getByRole('button', { name: '查找证券' }).click()
    await page.getByRole('button', { name: /SZ:000001/ }).click()

    expect(createdSymbol).toBe('SZ:000001')
    await page.getByRole('button', { name: '导入交易' }).click()
    const dialog = page.getByRole('dialog', { name: /导入交易（CSV） · SZ:000001 平安银行/ })
    await expect(dialog).toBeVisible()
    await dialog.getByRole('button', { name: '填入示例' }).click()
    await dialog.getByRole('button', { name: /确认导入/ }).click()
    await expect(dialog).not.toBeVisible()
    expect(tracker.commitPayloads).toHaveLength(1)
  })
})
