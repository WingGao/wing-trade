import { expect, test } from '@playwright/test'
import {
  TRADE_CSV_HEADER_LINE,
  buildSampleTradeCsv,
  parseRawCsvLines,
  parseTradeCsv,
  parseTradeCsvDateTime,
  parseTradeCsvSide,
} from '../src/utils/tradeCsv'

test.describe('tradeCsv 解析与模板工具单元测试', () => {
  test('支持 RFC-4180 引号字段、转义双引号与 UTF-8 BOM', () => {
    const raw = `\uFEFF成交时间,买卖方向,成交价格,成交数量,备注\r\n2026-01-05 10:30:00,买入,"1,050.50",100,"含逗号,及""引号""备注"\r\n\r\n`
    const rawRows = parseRawCsvLines(raw)
    expect(rawRows).toHaveLength(2)
    expect(rawRows[0].rowNumber).toBe(1)
    expect(rawRows[1].rowNumber).toBe(2)
    expect(rawRows[1].cells[2]).toBe('1,050.50')
    expect(rawRows[1].cells[4]).toBe('含逗号,及"引号"备注')

    const parsed = parseTradeCsv(raw, { allowDecimalQty: false })
    expect(parsed.errors).toEqual([])
    expect(parsed.rows).toHaveLength(1)
    expect(parsed.rows[0]).toEqual({
      rowNumber: 2,
      executedAt: '2026-01-05T10:30:00+08:00',
      side: 'BUY',
      price: '1050.50',
      qty: '100',
      commission: null,
      stampDuty: null,
      transferFee: null,
      otherFee: null,
      memo: '含逗号,及"引号"备注',
    })
  })

  test('兼容英文表头与可选费用列覆盖（留空返回 null 走自动计算）', () => {
    const csv = [
      'executed_at,side,price,qty,commission,stamp_duty,transfer_fee,other_fee,memo',
      '2026/01/05 09:35,B,10.2,200,,,,0.5,自动算佣金税+其他费',
      '2026-01-06,SELL,11.5,100,3.20,0.58,0.10,,显式覆盖',
    ].join('\n')

    const parsed = parseTradeCsv(csv, { allowDecimalQty: false })
    expect(parsed.errors).toEqual([])
    expect(parsed.rows).toHaveLength(2)
    expect(parsed.rows[0]).toMatchObject({
      rowNumber: 2,
      executedAt: '2026-01-05T09:35:00+08:00',
      side: 'BUY',
      price: '10.2',
      qty: '200',
      commission: null,
      stampDuty: null,
      transferFee: null,
      otherFee: '0.5',
    })
    expect(parsed.rows[1]).toMatchObject({
      rowNumber: 3,
      executedAt: '2026-01-06T15:00:00+08:00',
      side: 'SELL',
      price: '11.5',
      qty: '100',
      commission: '3.20',
      stampDuty: '0.58',
      transferFee: '0.10',
      otherFee: null,
    })
  })

  test('日期时间与买卖方向解析及边界拦截', () => {
    expect(parseTradeCsvDateTime('2026-02-28 14:59:59')).toBe('2026-02-28T14:59:59+08:00')
    expect(parseTradeCsvDateTime('2026-02-28')).toBe('2026-02-28T15:00:00+08:00')
    expect(parseTradeCsvDateTime('2026-01-05T02:30:00Z')).toBe('2026-01-05T02:30:00Z')
    expect(parseTradeCsvDateTime('2026-02-31 10:00:00')).toBeNull()
    expect(parseTradeCsvDateTime('not-a-date')).toBeNull()

    expect(parseTradeCsvSide('买入')).toBe('BUY')
    expect(parseTradeCsvSide('卖')).toBe('SELL')
    expect(parseTradeCsvSide('buy')).toBe('BUY')
    expect(parseTradeCsvSide('S')).toBe('SELL')
    expect(parseTradeCsvSide('HOLD')).toBeNull()
  })

  test('校验缺失必填表头、A 股小数拦截与非法数值精准定位行号', () => {
    const missingHeader = parseTradeCsv('时间,方向,价格\n2026-01-05,买入,10', { allowDecimalQty: false })
    expect(missingHeader.rows).toEqual([])
    expect(missingHeader.errors).toHaveLength(1)
    expect(missingHeader.errors[0].rowNumber).toBe(1)
    expect(missingHeader.errors[0].message).toContain('成交数量')

    const badRows = [
      TRADE_CSV_HEADER_LINE + ',佣金',
      '2026-01-05 10:00:00,买入,10.5,100.5,正常买入但小数股数',
      '2026-01-06 10:00:00,未知,-5,0,多项非法,-1',
    ].join('\n')
    const parsedA = parseTradeCsv(badRows, { allowDecimalQty: false })
    expect(parsedA.rows).toEqual([])
    expect(parsedA.errors).toHaveLength(2)
    expect(parsedA.errors[0].rowNumber).toBe(2)
    expect(parsedA.errors[0].message).toContain('正整数')
    expect(parsedA.errors[1].rowNumber).toBe(3)

    // 美股/基金开启 allowDecimalQty 时第 2 行合法
    const parsedUS = parseTradeCsv(
      `${TRADE_CSV_HEADER_LINE}\n2026-01-05 22:30:00,BUY,190.5,2.5,碎股`,
      { allowDecimalQty: true },
    )
    expect(parsedUS.errors).toEqual([])
    expect(parsedUS.rows).toHaveLength(1)
    expect(parsedUS.rows[0].qty).toBe('2.5')
  })

  test('按标的类别生成的示例 CSV 均能被自身零错误解析', () => {
    const cnSample = buildSampleTradeCsv({ isFund: false, isUS: false })
    expect(parseTradeCsv(cnSample, { allowDecimalQty: false }).errors).toEqual([])
    expect(parseTradeCsv(cnSample, { allowDecimalQty: false }).rows).toHaveLength(3)

    const usSample = buildSampleTradeCsv({ isFund: false, isUS: true })
    expect(parseTradeCsv(usSample, { allowDecimalQty: true }).errors).toEqual([])
    expect(parseTradeCsv(usSample, { allowDecimalQty: true }).rows).toHaveLength(3)

    const fundSample = buildSampleTradeCsv({ isFund: true, isUS: false })
    expect(parseTradeCsv(fundSample, { allowDecimalQty: true }).errors).toEqual([])
    expect(parseTradeCsv(fundSample, { allowDecimalQty: true }).rows).toHaveLength(3)
  })
})
