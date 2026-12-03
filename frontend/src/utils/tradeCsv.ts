import type { AccountTradeImportRowPayload, Currency, TradeImportRowPayload } from '../api/types'

/** 默认展示和模板下载使用的标准必填 + 备注表头行。 */
export const TRADE_CSV_HEADER_LINE = '成交时间,买卖方向,成交价格,成交数量,备注'

/** 必填列名（中文标准名）。 */
export const TRADE_CSV_REQUIRED_HEADERS = ['成交时间', '买卖方向', '成交价格', '成交数量'] as const

/** 可选列名（中文标准名；费用列留空按账户费率自动计算，填写则优先覆盖）。 */
export const TRADE_CSV_OPTIONAL_HEADERS = ['备注', '佣金', '印花税', '过户费', '其他费用'] as const

/** 最大允许单次导入行数，与后端 schema 限制保持一致。 */
export const MAX_TRADE_CSV_ROWS = 500

/** 账户级 CSV 导入标准表头行（含证券代码必填列及备注）。 */
export const ACCOUNT_TRADE_CSV_HEADER_LINE = '证券代码,成交时间,买卖方向,成交价格,成交数量,备注'

/** 账户级 CSV 导入必填列名（中文标准名）。 */
export const ACCOUNT_TRADE_CSV_REQUIRED_HEADERS = [
  '证券代码',
  '成交时间',
  '买卖方向',
  '成交价格',
  '成交数量',
] as const

/** 账户级 CSV 导入可选列名（中文标准名）。 */
export const ACCOUNT_TRADE_CSV_OPTIONAL_HEADERS = [
  '市场',
  '证券名称',
  '备注',
  '佣金',
  '印花税',
  '过户费',
  '其他费用',
] as const

/** 账户级 CSV 单次导入最大行数，与后端 AccountTradeImportRequest 保持一致。 */
export const MAX_ACCOUNT_TRADE_CSV_ROWS = 2000

export interface TradeCsvParseError {
  rowNumber: number
  message: string
}

export interface ParsedTradeCsvResult {
  rows: TradeImportRowPayload[]
  errors: TradeCsvParseError[]
  detectedHeaders: string[]
}

export interface ParsedAccountTradeCsvResult {
  rows: AccountTradeImportRowPayload[]
  errors: TradeCsvParseError[]
  detectedHeaders: string[]
}

type CanonicalColumnKey =
  | 'symbol'
  | 'market'
  | 'securityName'
  | 'executedAt'
  | 'side'
  | 'price'
  | 'qty'
  | 'memo'
  | 'commission'
  | 'stampDuty'
  | 'transferFee'
  | 'otherFee'

const HEADER_ALIAS_MAP: Record<string, CanonicalColumnKey> = {
  // 证券代码（账户级必填）
  证券代码: 'symbol',
  股票代码: 'symbol',
  基金代码: 'symbol',
  标的代码: 'symbol',
  代码: 'symbol',
  symbol: 'symbol',
  code: 'symbol',
  ticker: 'symbol',
  // 市场（账户级可选）
  市场: 'market',
  交易所: 'market',
  交易市场: 'market',
  market: 'market',
  exchange: 'market',
  // 证券名称（账户级可选）
  证券名称: 'securityName',
  股票名称: 'securityName',
  基金名称: 'securityName',
  标的名称: 'securityName',
  名称: 'securityName',
  name: 'securityName',
  security_name: 'securityName',
  securityname: 'securityName',
  // 成交时间
  成交时间: 'executedAt',
  时间: 'executedAt',
  日期: 'executedAt',
  成交日期: 'executedAt',
  交易时间: 'executedAt',
  交易日期: 'executedAt',
  executed_at: 'executedAt',
  executedat: 'executedAt',
  time: 'executedAt',
  date: 'executedAt',
  datetime: 'executedAt',
  // 买卖方向
  买卖方向: 'side',
  方向: 'side',
  买卖: 'side',
  类型: 'side',
  交易方向: 'side',
  操作: 'side',
  side: 'side',
  action: 'side',
  type: 'side',
  // 成交价格
  成交价格: 'price',
  价格: 'price',
  成交价: 'price',
  单价: 'price',
  净值: 'price',
  成交净值: 'price',
  price: 'price',
  // 成交数量
  成交数量: 'qty',
  数量: 'qty',
  成交量: 'qty',
  股数: 'qty',
  份额: 'qty',
  qty: 'qty',
  quantity: 'qty',
  shares: 'qty',
  // 备注
  备注: 'memo',
  说明: 'memo',
  memo: 'memo',
  note: 'memo',
  remark: 'memo',
  // 可选费用列
  佣金: 'commission',
  手续费: 'commission',
  申购费: 'commission',
  赎回费: 'commission',
  commission: 'commission',
  印花税: 'stampDuty',
  stamp_duty: 'stampDuty',
  stampduty: 'stampDuty',
  过户费: 'transferFee',
  transfer_fee: 'transferFee',
  transferfee: 'transferFee',
  其他费用: 'otherFee',
  其他费: 'otherFee',
  平台费: 'otherFee',
  监管费: 'otherFee',
  other_fee: 'otherFee',
  otherfee: 'otherFee',
}

const BUY_SIDE_ALIASES = new Set(['买入', '买', '申购', 'BUY', 'B'])
const SELL_SIDE_ALIASES = new Set(['卖出', '卖', '赎回', 'SELL', 'S'])

interface RawCsvRow {
  rowNumber: number
  cells: string[]
}

/**
 * 解析 RFC-4180 风格 CSV 文本（支持 UTF-8 BOM、双引号字段、转义引号 "" 与 CRLF/LF），
 * 并为每条非空逻辑行保留 1-based 原始物理行号，便于精准报错定位。
 */
export function parseRawCsvLines(rawText: string): RawCsvRow[] {
  const text = rawText.replace(/^\uFEFF/, '')
  const rows: RawCsvRow[] = []
  let cells: string[] = []
  let field = ''
  let inQuotes = false
  let currentLineNumber = 1
  let rowStartLine = 1

  /** 结束当前字段并写入当前行单元列表。 */
  const pushField = () => {
    cells.push(field)
    field = ''
  }

  /** 结束当前逻辑行，忽略全空行后加入结果集。 */
  const pushRow = () => {
    pushField()
    const isEmptyRow = cells.every((cell) => cell.trim() === '')
    if (!isEmptyRow) {
      rows.push({ rowNumber: rowStartLine, cells })
    }
    cells = []
  }

  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i]
    if (inQuotes) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          field += '"'
          i += 1
        } else {
          inQuotes = false
        }
      } else {
        if (ch === '\n') currentLineNumber += 1
        field += ch
      }
      continue
    }

    if (ch === '"' && field === '') {
      inQuotes = true
      continue
    }
    if (ch === ',') {
      pushField()
      continue
    }
    if (ch === '\r') {
      if (text[i + 1] === '\n') i += 1
      pushRow()
      currentLineNumber += 1
      rowStartLine = currentLineNumber
      continue
    }
    if (ch === '\n') {
      pushRow()
      currentLineNumber += 1
      rowStartLine = currentLineNumber
      continue
    }
    field += ch
  }

  if (field !== '' || cells.length > 0) {
    pushRow()
  }

  return rows
}

/** 规范化表头名称以便匹配中英文别名（去除空白、全角空格、BOM 与大小写差异）。 */
function normalizeHeaderKey(raw: string): string {
  return raw.replace(/^\uFEFF/, '').replace(/\s+/g, '').toLowerCase()
}

/** 补齐两位数字字符串，用于构造标准 ISO-8601 时间文本。 */
function pad2(value: number): string {
  return String(value).padStart(2, '0')
}

/** 校验年月日时分秒是否为真实合法日历时间，避免如 2026-02-31 误通过。 */
function isValidCalendarDateTime(
  year: number,
  month: number,
  day: number,
  hour: number,
  minute: number,
  second: number,
): boolean {
  if (month < 1 || month > 12 || day < 1 || day > 31) return false
  if (hour < 0 || hour > 23 || minute < 0 || minute > 59 || second < 0 || second > 59) return false
  const probe = new Date(Date.UTC(year, month - 1, day))
  return (
    probe.getUTCFullYear() === year
    && probe.getUTCMonth() === month - 1
    && probe.getUTCDate() === day
  )
}

/**
 * 将常见交易时间文本规范化为带显式时区（默认北京时间 +08:00）的 ISO-8601 字符串。
 * 支持：YYYY-MM-DD HH:MM:SS、YYYY-MM-DD HH:MM、YYYY/MM/DD HH:MM(:SS)、YYYY-MM-DD（默认 15:00:00+08:00）
 * 以及已携带 Z 或 ±HH:MM 偏移的 ISO-8601 时间。
 */
export function parseTradeCsvDateTime(raw: string): string | null {
  const trimmed = raw.trim()
  if (!trimmed) return null

  // 1. 已携带显式时区偏移的 ISO-8601（如 2026-01-05T10:30:00+08:00 或 2026-01-05T02:30:00Z）
  const tzMatch = /^(\d{4})[-/](\d{1,2})[-/](\d{1,2})[T\s](\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?(Z|[+-]\d{2}:?\d{2})$/i.exec(trimmed)
  if (tzMatch) {
    const year = Number(tzMatch[1])
    const month = Number(tzMatch[2])
    const day = Number(tzMatch[3])
    const hour = Number(tzMatch[4])
    const minute = Number(tzMatch[5])
    const second = tzMatch[6] ? Number(tzMatch[6]) : 0
    if (!isValidCalendarDateTime(year, month, day, hour, minute, second)) return null
    const frac = tzMatch[7] ? `.${tzMatch[7]}` : ''
    let offset = tzMatch[8].toUpperCase()
    if (offset !== 'Z' && offset.length === 5) {
      offset = `${offset.slice(0, 3)}:${offset.slice(3)}`
    }
    return `${year}-${pad2(month)}-${pad2(day)}T${pad2(hour)}:${pad2(minute)}:${pad2(second)}${frac}${offset}`
  }

  // 2. 无时区的日期时间（按北京时间 +08:00 解析）
  const localMatch = /^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:[T\s](\d{1,2}):(\d{2})(?::(\d{2}))?)?$/.exec(trimmed)
  if (!localMatch) return null
  const year = Number(localMatch[1])
  const month = Number(localMatch[2])
  const day = Number(localMatch[3])
  const hasTime = localMatch[4] !== undefined
  const hour = hasTime ? Number(localMatch[4]) : 15
  const minute = hasTime ? Number(localMatch[5]) : 0
  const second = localMatch[6] ? Number(localMatch[6]) : 0
  if (!isValidCalendarDateTime(year, month, day, hour, minute, second)) return null
  return `${year}-${pad2(month)}-${pad2(day)}T${pad2(hour)}:${pad2(minute)}:${pad2(second)}+08:00`
}

/** 解析买卖方向文本，支持中英文常见写法。 */
export function parseTradeCsvSide(raw: string): 'BUY' | 'SELL' | null {
  const normalized = raw.trim().toUpperCase()
  if (!normalized) return null
  if (BUY_SIDE_ALIASES.has(normalized)) return 'BUY'
  if (SELL_SIDE_ALIASES.has(normalized)) return 'SELL'
  return null
}

/** 解析十进制正数或非负数字符串（自动清理千分位逗号和货币符号），非法返回 null。 */
function parseDecimalString(raw: string, allowZero: boolean): string | null {
  const cleaned = raw.trim().replace(/,/g, '').replace(/^[¥$]/, '')
  if (!cleaned) return null
  if (!/^\d+(?:\.\d+)?$/.test(cleaned)) return null
  const num = Number(cleaned)
  if (!Number.isFinite(num)) return null
  if (allowZero ? num < 0 : num <= 0) return null
  return cleaned
}

/** 判断十进制数字字符串是否为纯整数（允许末尾全零小数如 100.00）。 */
function isIntegralDecimalString(value: string): boolean {
  const [, frac = ''] = value.split('.')
  return /^0*$/.test(frac)
}

/**
 * 解析个股交易 CSV 文本，校验表头、日期时间、方向、价格、数量与可选费用字段，
 * 输出可直接提交给后端试算预览与导入接口的结构化行列表及精准行号错误。
 */
export function parseTradeCsv(
  rawText: string,
  options: { allowDecimalQty: boolean },
): ParsedTradeCsvResult {
  const rawRows = parseRawCsvLines(rawText)
  if (rawRows.length === 0) {
    return { rows: [], errors: [], detectedHeaders: [] }
  }

  const headerRow = rawRows[0]
  const detectedHeaders = headerRow.cells.map((cell) => cell.trim())
  const columnIndex = new Map<CanonicalColumnKey, number>()
  headerRow.cells.forEach((cell, idx) => {
    const key = HEADER_ALIAS_MAP[normalizeHeaderKey(cell)]
    if (key && !columnIndex.has(key)) {
      columnIndex.set(key, idx)
    }
  })

  const missingLabels: string[] = []
  if (!columnIndex.has('executedAt')) missingLabels.push('成交时间')
  if (!columnIndex.has('side')) missingLabels.push('买卖方向')
  if (!columnIndex.has('price')) missingLabels.push('成交价格')
  if (!columnIndex.has('qty')) missingLabels.push('成交数量')

  if (missingLabels.length > 0) {
    return {
      rows: [],
      detectedHeaders,
      errors: [
        {
          rowNumber: headerRow.rowNumber,
          message: `第 ${headerRow.rowNumber} 行表头缺少必填列：${missingLabels.join('、')}（标准表头：${TRADE_CSV_HEADER_LINE}）`,
        },
      ],
    }
  }

  const dataRows = rawRows.slice(1)
  if (dataRows.length === 0) {
    return {
      rows: [],
      detectedHeaders,
      errors: [{ rowNumber: headerRow.rowNumber, message: '表头下方暂无交易数据行' }],
    }
  }

  const errors: TradeCsvParseError[] = []
  if (dataRows.length > MAX_TRADE_CSV_ROWS) {
    errors.push({
      rowNumber: dataRows[MAX_TRADE_CSV_ROWS].rowNumber,
      message: `单次最多导入 ${MAX_TRADE_CSV_ROWS} 笔交易，当前共 ${dataRows.length} 笔，请分批导入`,
    })
    return { rows: [], detectedHeaders, errors }
  }

  const rows: TradeImportRowPayload[] = []

  /** 按列键读取当前数据行的去首尾空白文本。 */
  const cellOf = (cells: string[], key: CanonicalColumnKey): string => {
    const idx = columnIndex.get(key)
    if (idx === undefined || idx >= cells.length) return ''
    return (cells[idx] ?? '').trim()
  }

  for (const rawRow of dataRows) {
    const { rowNumber, cells } = rawRow
    const rowErrors: string[] = []

    const rawTime = cellOf(cells, 'executedAt')
    const executedAt = parseTradeCsvDateTime(rawTime)
    if (!executedAt) {
      rowErrors.push(`成交时间「${rawTime || '空'}」格式无效（示例：2026-01-05 10:30:00）`)
    }

    const rawSide = cellOf(cells, 'side')
    const side = parseTradeCsvSide(rawSide)
    if (!side) {
      rowErrors.push(`买卖方向「${rawSide || '空'}」无效（支持：买入/卖出/BUY/SELL）`)
    }

    const rawPrice = cellOf(cells, 'price')
    const price = parseDecimalString(rawPrice, false)
    if (!price) {
      rowErrors.push(`成交价格「${rawPrice || '空'}」必须为大于 0 的数字`)
    }

    const rawQty = cellOf(cells, 'qty')
    const qty = parseDecimalString(rawQty, false)
    if (!qty) {
      rowErrors.push(`成交数量「${rawQty || '空'}」必须为大于 0 的数字`)
    } else if (!options.allowDecimalQty && !isIntegralDecimalString(qty)) {
      rowErrors.push(`成交数量「${rawQty}」须为正整数（当前标的为 A 股股票）`)
    }

    const parseOptionalFee = (key: CanonicalColumnKey, label: string): string | null => {
      const raw = cellOf(cells, key)
      if (!raw) return null
      const parsed = parseDecimalString(raw, true)
      if (parsed === null) {
        rowErrors.push(`${label}「${raw}」必须为大于等于 0 的数字`)
        return null
      }
      return parsed
    }

    const commission = parseOptionalFee('commission', '佣金')
    const stampDuty = parseOptionalFee('stampDuty', '印花税')
    const transferFee = parseOptionalFee('transferFee', '过户费')
    const otherFee = parseOptionalFee('otherFee', '其他费用')
    const memo = cellOf(cells, 'memo') || null

    if (rowErrors.length > 0) {
      errors.push({
        rowNumber,
        message: `第 ${rowNumber} 行：${rowErrors.join('；')}`,
      })
      continue
    }

    rows.push({
      rowNumber,
      executedAt: executedAt!,
      side: side!,
      price: price!,
      qty: qty!,
      commission,
      stampDuty,
      transferFee,
      otherFee,
      memo,
    })
  }

  return { rows, errors, detectedHeaders }
}

/** 按标的类别生成贴合实际的 CSV 示例文本（包含多档价位买入与卖出，便于对比最低优先/最高优先）。 */
export function buildSampleTradeCsv(options: { isFund?: boolean; isUS?: boolean } = {}): string {
  if (options.isFund) {
    return [
      TRADE_CSV_HEADER_LINE,
      '2026-01-05 15:00:00,买入,1.2500,1000.50,首批定投',
      '2026-01-12 15:00:00,买入,1.3200,800.00,加仓',
      '2026-01-20 15:00:00,卖出,1.4100,800.00,部分止盈',
    ].join('\n')
  }
  if (options.isUS) {
    return [
      TRADE_CSV_HEADER_LINE,
      '2026-01-05 22:30:00,BUY,180.50,10,首批建仓',
      '2026-01-08 22:35:00,BUY,195.00,5.5,高位加仓',
      '2026-01-15 23:00:00,SELL,205.00,5.5,阶段止盈',
    ].join('\n')
  }
  return [
    TRADE_CSV_HEADER_LINE,
    '2026-01-05 10:15:00,买入,10.50,200,低位建仓',
    '2026-01-08 14:20:00,买入,12.00,200,波段加仓',
    '2026-01-15 10:05:00,卖出,13.20,200,高抛止盈（自动算费）',
  ].join('\n')
}

/** 触发浏览器下载带 UTF-8 BOM 的 CSV 模板文件，确保 Excel 直接打开中文不乱码。 */
export function downloadTradeCsvTemplate(symbol: string, content: string): void {
  if (typeof window === 'undefined' || typeof document === 'undefined') return
  const safeSymbol = symbol.trim().replace(/[^a-zA-Z0-9_-]/g, '') || 'security'
  const blob = new Blob([`\uFEFF${content}\n`], { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${safeSymbol}_trades_template.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

const EXPLICIT_CN_STOCK_MARKETS = new Set(['SH', 'SZ', 'BJ', 'SS'])

/** 从证券代码前缀/后缀或显式市场列提取明确的市场标识，用于前端整数股数预检。 */
function extractExplicitMarket(rawSymbol: string, rawMarket: string): string | null {
  const cleanedMarket = rawMarket.trim().toUpperCase()
  if (cleanedMarket) return cleanedMarket
  const upper = rawSymbol.trim().toUpperCase()
  if (upper.includes(':')) {
    return upper.split(':', 1)[0].trim() || null
  }
  const dotIdx = upper.lastIndexOf('.')
  if (dotIdx > 0) {
    const suffix = upper.slice(dotIdx + 1).trim()
    if (['SH', 'SZ', 'BJ', 'OF', 'US', 'SS'].includes(suffix)) return suffix
  }
  return null
}

/**
 * 解析账户级（跨多标的）交易流水 CSV 文本，校验表头、证券代码、日期时间、方向、
 * 价格、数量与可选市场/名称/费用字段，返回可直接提交给后端试算预览与导入接口的结构化行。
 */
export function parseAccountTradeCsv(rawText: string): ParsedAccountTradeCsvResult {
  const rawRows = parseRawCsvLines(rawText)
  if (rawRows.length === 0) {
    return { rows: [], errors: [], detectedHeaders: [] }
  }

  const headerRow = rawRows[0]
  const detectedHeaders = headerRow.cells.map((cell) => cell.trim())
  const columnIndex = new Map<CanonicalColumnKey, number>()
  headerRow.cells.forEach((cell, idx) => {
    const key = HEADER_ALIAS_MAP[normalizeHeaderKey(cell)]
    if (key && !columnIndex.has(key)) {
      columnIndex.set(key, idx)
    }
  })

  const missingLabels: string[] = []
  if (!columnIndex.has('symbol')) missingLabels.push('证券代码')
  if (!columnIndex.has('executedAt')) missingLabels.push('成交时间')
  if (!columnIndex.has('side')) missingLabels.push('买卖方向')
  if (!columnIndex.has('price')) missingLabels.push('成交价格')
  if (!columnIndex.has('qty')) missingLabels.push('成交数量')

  if (missingLabels.length > 0) {
    return {
      rows: [],
      detectedHeaders,
      errors: [
        {
          rowNumber: headerRow.rowNumber,
          message: `第 ${headerRow.rowNumber} 行表头缺少必填列：${missingLabels.join('、')}（标准表头：${ACCOUNT_TRADE_CSV_HEADER_LINE}）`,
        },
      ],
    }
  }

  const dataRows = rawRows.slice(1)
  if (dataRows.length === 0) {
    return {
      rows: [],
      detectedHeaders,
      errors: [{ rowNumber: headerRow.rowNumber, message: '表头下方暂无交易数据行' }],
    }
  }

  const errors: TradeCsvParseError[] = []
  if (dataRows.length > MAX_ACCOUNT_TRADE_CSV_ROWS) {
    errors.push({
      rowNumber: dataRows[MAX_ACCOUNT_TRADE_CSV_ROWS].rowNumber,
      message: `账户级单次最多导入 ${MAX_ACCOUNT_TRADE_CSV_ROWS} 笔交易，当前共 ${dataRows.length} 笔，请分批导入`,
    })
    return { rows: [], detectedHeaders, errors }
  }

  const rows: AccountTradeImportRowPayload[] = []

  /** 按列键读取当前数据行的去首尾空白文本。 */
  const cellOf = (cells: string[], key: CanonicalColumnKey): string => {
    const idx = columnIndex.get(key)
    if (idx === undefined || idx >= cells.length) return ''
    return (cells[idx] ?? '').trim()
  }

  for (const rawRow of dataRows) {
    const { rowNumber, cells } = rawRow
    const rowErrors: string[] = []

    const rawSymbol = cellOf(cells, 'symbol')
    if (!rawSymbol) {
      rowErrors.push('证券代码不能为空（示例：600519、SH:600519、OF:005827、US:AAPL）')
    }
    const rawMarket = cellOf(cells, 'market')
    const rawSecurityName = cellOf(cells, 'securityName')

    const rawTime = cellOf(cells, 'executedAt')
    const executedAt = parseTradeCsvDateTime(rawTime)
    if (!executedAt) {
      rowErrors.push(`成交时间「${rawTime || '空'}」格式无效（示例：2026-01-05 10:30:00）`)
    }

    const rawSide = cellOf(cells, 'side')
    const side = parseTradeCsvSide(rawSide)
    if (!side) {
      rowErrors.push(`买卖方向「${rawSide || '空'}」无效（支持：买入/卖出/BUY/SELL）`)
    }

    const rawPrice = cellOf(cells, 'price')
    const price = parseDecimalString(rawPrice, false)
    if (!price) {
      rowErrors.push(`成交价格「${rawPrice || '空'}」必须为大于 0 的数字`)
    }

    const rawQty = cellOf(cells, 'qty')
    const qty = parseDecimalString(rawQty, false)
    if (!qty) {
      rowErrors.push(`成交数量「${rawQty || '空'}」必须为大于 0 的数字`)
    } else {
      const explicitMarket = extractExplicitMarket(rawSymbol, rawMarket)
      if (explicitMarket && EXPLICIT_CN_STOCK_MARKETS.has(explicitMarket) && !isIntegralDecimalString(qty)) {
        rowErrors.push(`成交数量「${rawQty}」须为正整数（A 股不支持小数股数）`)
      }
    }

    const parseOptionalFee = (key: CanonicalColumnKey, label: string): string | null => {
      const raw = cellOf(cells, key)
      if (!raw) return null
      const parsed = parseDecimalString(raw, true)
      if (parsed === null) {
        rowErrors.push(`${label}「${raw}」必须为大于等于 0 的数字`)
        return null
      }
      return parsed
    }

    const commission = parseOptionalFee('commission', '佣金')
    const stampDuty = parseOptionalFee('stampDuty', '印花税')
    const transferFee = parseOptionalFee('transferFee', '过户费')
    const otherFee = parseOptionalFee('otherFee', '其他费用')
    const memo = cellOf(cells, 'memo') || null

    if (rowErrors.length > 0) {
      errors.push({
        rowNumber,
        message: `第 ${rowNumber} 行：${rowErrors.join('；')}`,
      })
      continue
    }

    rows.push({
      rowNumber,
      symbol: rawSymbol.toUpperCase(),
      market: rawMarket ? rawMarket.toUpperCase() : null,
      securityName: rawSecurityName || null,
      executedAt: executedAt!,
      side: side!,
      price: price!,
      qty: qty!,
      commission,
      stampDuty,
      transferFee,
      otherFee,
      memo,
    })
  }

  return { rows, errors, detectedHeaders }
}

/** 按账户币种生成跨多标的账户级 CSV 示例文本（包含买卖交替，便于直接试算体验）。 */
export function buildSampleAccountTradeCsv(options: { currency?: Currency } = {}): string {
  if (options.currency === 'USD') {
    return [
      ACCOUNT_TRADE_CSV_HEADER_LINE,
      'US:AAPL,2026-01-05 22:30:00,BUY,180.50,10,首批建仓',
      'US:NVDA,2026-01-06 22:35:00,BUY,125.00,8.5,算力配置',
      'US:AAPL,2026-01-12 23:00:00,SELL,195.00,4,阶段止盈',
    ].join('\n')
  }
  return [
    ACCOUNT_TRADE_CSV_HEADER_LINE,
    'SH:600519,2026-01-05 10:15:00,买入,1500.00,100,首批建仓',
    'SZ:300750,2026-01-06 10:30:00,买入,210.00,200,新建标的自动建档',
    'SH:600519,2026-01-12 14:20:00,卖出,1580.00,100,波段止盈（自动算费）',
    'OF:005827,2026-01-15 15:00:00,买入,1.8500,540.54,场外基金定投',
  ].join('\n')
}

/** 触发浏览器下载带 UTF-8 BOM 的账户级 CSV 模板文件，保留中英文账户名且过滤非法路径字符。 */
export function downloadAccountTradeCsvTemplate(accountName: string, content: string): void {
  if (typeof window === 'undefined' || typeof document === 'undefined') return
  const safeName = accountName.trim().replace(/[\\/:*?"<>|\s]+/g, '_') || 'account'
  const blob = new Blob([`\uFEFF${content}\n`], { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${safeName}_account_trades_template.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}
