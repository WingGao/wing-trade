import { expect, test, type Page, type Route } from '@playwright/test'
import type { AccountTradeImportRequestPayload } from '../src/api/types'

/** 统一返回 JSON 模拟响应，绝不访问真实后端或本地 ledger.db。 */
async function respond(route: Route, body: unknown, status = 200) {
  await route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) })
}

/** 拦截交易流水页及账户级 CSV 导入相关接口，记录试算与提交请求并支持导入后列表刷新。 */
async function mockAccountImportApi(page: Page) {
  const previewCalls: Array<{ accountId: string; payload: AccountTradeImportRequestPayload }> = []
  const commitCalls: Array<{ accountId: string; payload: AccountTradeImportRequestPayload }> = []
  let imported = false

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
        {
          id: 'account-us',
          name: '长桥美股',
          currency: 'USD',
          broker: '长桥证券',
          commissionRate: '0.000000',
          commissionMin: '0.0000',
          commissionSide: 'BOTH',
          stampDutyRate: '0.000000',
          stampDutySide: 'SELL',
        },
      ])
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
    if (path === '/trades') {
      if (!imported) {
        return respond(route, [])
      }
      return respond(route, [
        {
          id: 'trade-imported-1',
          accountId: 'account-cn',
          currency: 'CNY',
          securityId: 'sec-600519',
          market: 'SH',
          symbol: '600519',
          name: '贵州茅台',
          securityType: 'STOCK',
          strategyId: 'strategy-default',
          cycleId: 'cycle-1',
          side: 'BUY',
          executedAt: '2026-01-05T10:15:00+08:00',
          qty: '100.0000',
          price: '1500.000000',
          grossAmount: '150000.0000',
          commission: '30.0000',
          stampDuty: '0.0000',
          transferFee: '0.0000',
          otherFee: '0.0000',
          feesTotal: '30.0000',
          source: 'IMPORT',
          status: 'ACTIVE',
          revision: 1,
          createdAt: '2026-01-05T10:15:00+08:00',
          matches: [],
        },
        {
          id: 'trade-imported-2',
          accountId: 'account-cn',
          currency: 'CNY',
          securityId: 'sec-300750',
          market: 'SZ',
          symbol: '300750',
          name: '宁德时代',
          securityType: 'STOCK',
          strategyId: 'strategy-default',
          cycleId: 'cycle-2',
          side: 'BUY',
          executedAt: '2026-01-06T10:30:00+08:00',
          qty: '200.0000',
          price: '210.000000',
          grossAmount: '42000.0000',
          commission: '8.4000',
          stampDuty: '0.0000',
          transferFee: '0.0000',
          otherFee: '0.0000',
          feesTotal: '8.4000',
          source: 'IMPORT',
          status: 'ACTIVE',
          revision: 1,
          createdAt: '2026-01-06T10:30:00+08:00',
          matches: [],
        },
      ])
    }
    if (path.startsWith('/accounts/') && path.endsWith('/trades/import/preview')) {
      const accountId = path.split('/')[2]
      const payload = route.request().postDataJSON() as AccountTradeImportRequestPayload
      previewCalls.push({ accountId, payload })
      const isHighest = payload.matchingMethod === 'HIGHEST_PRICE'
      return respond(route, {
        canImport: true,
        accountId,
        strategyId: 'strategy-default',
        currency: accountId === 'account-us' ? 'USD' : 'CNY',
        matchingMethod: payload.matchingMethod,
        feeAutoApplicable: accountId === 'account-cn',
        summary: {
          securityCount: 3,
          newSecurityCount: 2,
          totalCount: payload.rows.length,
          buyCount: payload.rows.filter((r) => r.side === 'BUY').length,
          sellCount: payload.rows.filter((r) => r.side === 'SELL').length,
          totalFees: '149.0000',
          realizedPnl: isHighest ? '7600.0000' : '7859.4000',
        },
        securities: [
          {
            securityId: 'sec-600519',
            market: 'SH',
            symbol: '600519',
            name: '贵州茅台',
            securityType: 'STOCK',
            isNewSecurity: false,
            totalCount: 2,
            buyCount: 1,
            sellCount: 1,
            totalFees: '140.6000',
            realizedPnl: isHighest ? '7600.0000' : '7859.4000',
            endingQty: '0.0000',
            errorCount: 0,
          },
          {
            securityId: null,
            market: 'SZ',
            symbol: '300750',
            name: '宁德时代',
            securityType: 'STOCK',
            isNewSecurity: true,
            totalCount: 1,
            buyCount: 1,
            sellCount: 0,
            totalFees: '8.4000',
            realizedPnl: '0.0000',
            endingQty: '200.0000',
            errorCount: 0,
          },
          {
            securityId: null,
            market: 'OF',
            symbol: '005827',
            name: '易方达蓝筹精选混合',
            securityType: 'FUND',
            isNewSecurity: true,
            totalCount: 1,
            buyCount: 1,
            sellCount: 0,
            totalFees: '0.0000',
            realizedPnl: '0.0000',
            endingQty: '540.5400',
            errorCount: 0,
          },
        ],
        errors: [],
        items: [
          {
            rowNumber: 2,
            orderIndex: 1,
            securityId: 'sec-600519',
            market: 'SH',
            symbol: '600519',
            securityName: '贵州茅台',
            securityType: 'STOCK',
            isNewSecurity: false,
            executedAt: '2026-01-05T10:15:00+08:00',
            side: 'BUY',
            qty: '100.0000',
            price: '1500.000000',
            grossAmount: '150000.0000',
            commission: '30.0000',
            stampDuty: '0.0000',
            transferFee: '0.0000',
            otherFee: '0.0000',
            feesTotal: '30.0000',
            commissionAuto: true,
            stampDutyAuto: true,
            memo: '首批建仓',
            realizedPnl: null,
            matches: [],
          },
          {
            rowNumber: 3,
            orderIndex: 2,
            securityId: null,
            market: 'SZ',
            symbol: '300750',
            securityName: '宁德时代',
            securityType: 'STOCK',
            isNewSecurity: true,
            executedAt: '2026-01-06T10:30:00+08:00',
            side: 'BUY',
            qty: '200.0000',
            price: '210.000000',
            grossAmount: '42000.0000',
            commission: '8.4000',
            stampDuty: '0.0000',
            transferFee: '0.0000',
            otherFee: '0.0000',
            feesTotal: '8.4000',
            commissionAuto: true,
            stampDutyAuto: true,
            memo: '新建标的自动建档',
            realizedPnl: null,
            matches: [],
          },
        ],
      })
    }
    if (path.startsWith('/accounts/') && path.endsWith('/trades/import')) {
      const accountId = path.split('/')[2]
      const payload = route.request().postDataJSON() as AccountTradeImportRequestPayload
      commitCalls.push({ accountId, payload })
      imported = true
      return respond(
        route,
        {
          importBatchId: 'batch-acc-1',
          accountId,
          strategyId: 'strategy-default',
          matchingMethod: payload.matchingMethod,
          securityCount: 3,
          importedCount: payload.rows.length,
          buyCount: payload.rows.filter((r) => r.side === 'BUY').length,
          sellCount: payload.rows.filter((r) => r.side === 'SELL').length,
          createdSecurities: [
            {
              id: 'sec-300750',
              market: 'SZ',
              symbol: '300750',
              name: '宁德时代',
              securityType: 'STOCK',
              status: 'ACTIVE',
              currency: 'CNY',
            },
            {
              id: 'sec-005827',
              market: 'OF',
              symbol: '005827',
              name: '易方达蓝筹精选混合',
              securityType: 'FUND',
              status: 'ACTIVE',
              currency: 'CNY',
            },
          ],
          trades: [],
        },
        201,
      )
    }
    return respond(route, {})
  })

  return { previewCalls, commitCalls }
}

test.describe('交易流水页账户级 CSV 批量导入', () => {
  test('桌面端支持填入多标的示例、切换匹配策略重算并原子提交刷新流水', async ({ page }) => {
    await page.setViewportSize({ width: 1280, height: 800 })
    const { previewCalls, commitCalls } = await mockAccountImportApi(page)

    await page.goto('/trades')
    await expect(page.getByRole('button', { name: '导入流水' })).toBeVisible()
    await page.getByRole('button', { name: '导入流水' }).click()

    const dialog = page.getByRole('dialog', { name: '导入账户交易流水（CSV）' })
    await expect(dialog).toBeVisible()
    await expect(dialog.getByText('自动费率：')).toBeVisible()

    // 点击「填入示例」自动触发试算预览，展示已建档与将自动建档标的分组
    await dialog.getByRole('button', { name: '填入示例' }).click()
    await expect.poll(() => previewCalls.length).toBe(1)
    expect(previewCalls[0].accountId).toBe('account-cn')
    expect(previewCalls[0].payload.matchingMethod).toBe('LOWEST_PRICE')
    await expect(dialog.getByText('将自动建档').first()).toBeVisible()
    await expect(dialog.getByText('已建档', { exact: true })).toBeVisible()
    await expect(dialog.getByText('SZ:300750 宁德时代')).toBeVisible()

    // 切换为最高优先后自动重新试算
    await dialog.getByText('最高优先', { exact: true }).click()
    await expect.poll(() => previewCalls.length).toBe(2)
    expect(previewCalls[1].payload.matchingMethod).toBe('HIGHEST_PRICE')

    // 确认提交并刷新流水页列表
    await dialog.getByRole('button', { name: /确认导入/ }).click()
    await expect.poll(() => commitCalls.length).toBe(1)
    expect(commitCalls[0].accountId).toBe('account-cn')
    expect(commitCalls[0].payload.matchingMethod).toBe('HIGHEST_PRICE')
    await expect(dialog).toBeHidden()
    await expect(page.getByText('SZ:300750')).toBeVisible()
    await expect(page.getByText('宁德时代')).toBeVisible()
  })

  test('移动端 375px 视口下流水页与导入弹窗均零横向溢出', async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 812 })
    const { previewCalls } = await mockAccountImportApi(page)

    await page.goto('/trades')
    await expect(page.getByRole('button', { name: '导入', exact: true })).toBeVisible()

    const pageOverflow = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
    }))
    expect(pageOverflow.scrollWidth).toBeLessThanOrEqual(pageOverflow.innerWidth)

    await page.getByRole('button', { name: '导入', exact: true }).click()
    const dialog = page.getByRole('dialog', { name: '导入账户交易流水（CSV）' })
    await expect(dialog).toBeVisible()

    await dialog.getByRole('button', { name: '填入示例' }).click()
    await expect.poll(() => previewCalls.length).toBe(1)
    await expect(dialog.getByText('逐笔试算明细')).toBeVisible()

    const dialogOverflow = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
    }))
    expect(dialogOverflow.scrollWidth).toBeLessThanOrEqual(dialogOverflow.innerWidth)
  })
})
