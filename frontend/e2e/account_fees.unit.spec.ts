import { expect, test } from '@playwright/test'
import type { Account } from '../src/api/types'
import {
  calculateAccountTradeFees,
  formatAccountFeeSummary,
  isValidWanInput,
  rateToWanString,
  wanToRateString,
} from '../src/utils/accountFees'

const cnAccount: Account = {
  id: 'acc-cn',
  name: '招商A股',
  currency: 'CNY',
  broker: '招商证券',
  commissionRate: '0.000200',
  commissionMin: '5.0000',
  commissionSide: 'BOTH',
  stampDutyRate: '0.000500',
  stampDutySide: 'SELL',
}

test.describe('accountFees 工具单元测试', () => {
  test('万分比与小数费率双向无损转换', () => {
    expect(wanToRateString('2')).toBe('0.0002')
    expect(wanToRateString('2.5')).toBe('0.00025')
    expect(wanToRateString('0.85')).toBe('0.000085')
    expect(wanToRateString('0')).toBe('0')
    expect(wanToRateString('')).toBe('0')

    expect(rateToWanString('0.000200')).toBe('2')
    expect(rateToWanString('0.000250')).toBe('2.5')
    expect(rateToWanString('0.000085')).toBe('0.85')
    expect(rateToWanString('0.000000')).toBe('0')

    expect(isValidWanInput('2.5')).toBe(true)
    expect(isValidWanInput('9999.99')).toBe(true)
    expect(isValidWanInput('10000')).toBe(false)
    expect(isValidWanInput('-1')).toBe(false)
  })

  test('A 股买入与卖出佣金（含最低 5 元门槛）及印花税计算', () => {
    // 买入 1000 * 10 = 10000，万2 = 2 元 < 最低 5 元 => 佣金 5.00，印花税仅卖 => 0
    const smallBuy = calculateAccountTradeFees({
      account: cnAccount,
      side: 'BUY',
      qty: '1000',
      price: '10',
    })
    expect(smallBuy).toEqual({
      applicable: true,
      hasRateConfig: true,
      commission: '5.00',
      stampDuty: '0',
    })

    // 买入 5000 * 10 = 50000，万2 = 10.00
    const largeBuy = calculateAccountTradeFees({
      account: cnAccount,
      side: 'BUY',
      qty: '5000',
      price: '10',
    })
    expect(largeBuy.commission).toBe('10.00')
    expect(largeBuy.stampDuty).toBe('0')

    // 卖出 5000 * 10 = 50000，佣金 10.00，印花税万5 = 25.00
    const largeSell = calculateAccountTradeFees({
      account: cnAccount,
      side: 'SELL',
      qty: '5000',
      price: '10',
    })
    expect(largeSell.commission).toBe('10.00')
    expect(largeSell.stampDuty).toBe('25.00')
  })

  test('免五、单向收费与四舍五入边界', () => {
    const noMinAcc: Account = {
      ...cnAccount,
      commissionRate: '0.000150',
      commissionMin: '0.0000',
      commissionSide: 'SELL',
      stampDutyRate: '0.000500',
      stampDutySide: 'BOTH',
    }

    // 仅卖收佣金 + 双向印花税
    const buy = calculateAccountTradeFees({
      account: noMinAcc,
      side: 'BUY',
      qty: '100',
      price: '10.33',
    })
    expect(buy.commission).toBe('0')
    // 1033 * 0.0005 = 0.5165 -> 0.52
    expect(buy.stampDuty).toBe('0.52')

    const sell = calculateAccountTradeFees({
      account: noMinAcc,
      side: 'SELL',
      qty: '100',
      price: '10.33',
    })
    // 1033 * 0.00015 = 0.15495 -> 0.15
    expect(sell.commission).toBe('0.15')
    expect(sell.stampDuty).toBe('0.52')
  })

  test('场外基金与 USD 账户跳过自动计算，摘要文案正确', () => {
    const fundBuy = calculateAccountTradeFees({
      account: cnAccount,
      side: 'BUY',
      qty: '1000',
      price: '1.5',
      isFund: true,
    })
    expect(fundBuy.applicable).toBe(false)
    expect(fundBuy.commission).toBe('')

    const usdAcc: Account = { id: 'acc-us', name: '美股', currency: 'USD' }
    const usdSell = calculateAccountTradeFees({
      account: usdAcc,
      side: 'SELL',
      qty: '10',
      price: '200',
    })
    expect(usdSell.applicable).toBe(false)

    expect(formatAccountFeeSummary(cnAccount)).toBe('佣金万2(最低¥5·双向)，印花税万5(仅卖)')
  })
})
