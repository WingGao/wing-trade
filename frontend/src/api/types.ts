export type Currency = 'CNY' | 'USD'

export type FeeChargeSide = 'BOTH' | 'BUY' | 'SELL'

export type UserRole = 'ADMIN' | 'USER'

export type UserStatus = 'INVITED' | 'ACTIVE' | 'DISABLED'

export interface AuthUser {
  id: string
  email: string
  displayName?: string | null
  role: UserRole
  status: UserStatus
  isDefaultAdmin: boolean
  lastLoginAt?: string | null
  createdAt: string
}

export interface RequestCodeRead {
  sent: boolean
  expiresInSeconds: number
  cooldownSeconds: number
}

export interface AuthMeRead {
  user: AuthUser
}

export interface InviteUserRead {
  user: AuthUser
  inviteEmailSent: boolean
}

export type MatchingMethod = 'FIFO' | 'LIFO' | 'EQUAL' | 'LOWEST_PRICE' | 'HIGHEST_PRICE' | 'MANUAL'

export type TradeImportMatchingMethod = 'LOWEST_PRICE' | 'HIGHEST_PRICE'

export type DashboardMode = 'cache' | 'auto' | 'manual'

export type MarketSessionPhase = 'pre' | 'regular' | 'post' | 'closed'

export type ValuationStatus = 'fresh' | 'stale' | 'partial' | 'unavailable' | 'empty'

export type QuoteStreamState = 'idle' | 'connecting' | 'live' | 'reconnecting' | 'offline'

export interface Account {
  id: string
  name: string
  currency: Currency
  broker?: string | null
  commissionRate?: string
  commissionMin?: string
  commissionSide?: FeeChargeSide
  stampDutyRate?: string
  stampDutySide?: FeeChargeSide
}

export interface AccountFeeRatePayload {
  commissionRate?: string
  commissionMin?: string
  commissionSide?: FeeChargeSide
  stampDutyRate?: string
  stampDutySide?: FeeChargeSide
}

export interface AccountCreatePayload extends AccountFeeRatePayload {
  name: string
  currency: Currency
  broker?: string | null
}

export interface AccountUpdatePayload extends AccountFeeRatePayload {
  name?: string
  broker?: string | null
}

export interface Security {
  id: string
  market: string
  symbol: string
  name?: string | null
  securityType?: string
  status?: string
  currency?: Currency
  proxySymbol?: string | null
  proxyName?: string | null
  trackingRatio?: string | null
}

export interface SecurityCandidate extends Omit<Security, 'id'> {
  id?: string
}

export interface ProfitSetting {
  targetReturnPct: string
  calculationBasis: 'NET' | 'GROSS'
  alertEnabled: boolean
}

export interface EffectiveTarget extends ProfitSetting {
  source: 'LOT' | 'SECURITY' | 'GLOBAL'
  id?: string
  plannedSellQty?: string
  targetPriceEstimate: string | null
}

export type ChartPeriod = 'intraday' | 'day' | 'week' | 'month' | 'quarter'
export type RemoteChartPeriod = Exclude<ChartPeriod, 'intraday'>

export interface IntradayRead {
  symbol: string
  currency: Currency
  tradingDate: string
  seriesKind?: 'intraday' | 'estimated_intraday' | 'nav'
  points: Array<{ time: string; price: string }>
  quote: Quote | null
  provider: string
  fetchedAt: string | null
  isStale: boolean
  error: string | null
}

export interface ChartBar {
  date: string
  open: string
  high: string
  low: string
  close: string
  volume: string
  prevClose: string | null
  changePct: string | null
  amplitudePct: string | null
}

export interface SecurityChartRead {
  symbol: string
  currency: Currency
  period: RemoteChartPeriod
  seriesKind: 'kline'
  adjust: string | null
  tradingDate: string | null
  asOfDate: string | null
  bars: ChartBar[]
  provider: string
  fetchedAt: string | null
  isStale: boolean
  error: string | null
}

export interface BenchmarkIntradayRead extends IntradayRead {
  name?: string | null
}

export interface BenchmarkChartRead extends SecurityChartRead {
  name?: string | null
}

export interface Quote {
  symbol: string
  securityId?: string | null
  lastPrice?: string | null
  prevClose?: string | null
  changePct?: string | null
  sourceTime?: string | null
  fetchedAt?: string | null
  provider?: string | null
  isStale: boolean
  market?: string | null
  currency?: Currency | null
  marketSession?: MarketSessionPhase | null
  isEstimated?: boolean
  officialNav?: string | null
  officialNavDate?: string | null
  proxySymbol?: string | null
  proxyName?: string | null
  proxyChangePct?: string | null
  trackingRatio?: string | null
}

export interface Position {
  securityId: string
  market?: string | null
  symbol?: string | null
  name?: string | null
  securityType?: string | null
  currency?: Currency | null
  strategyId: string
  remainingQty: string
  remainingCost: string
  averageCost: string
  realizedPnl: string
  unrealizedPnl?: string | null
  strategyBreakevenPrice?: string | null
  fundsRecoveredSurplus?: string | null
}

export interface Lot {
  id: string
  buyTradeId: string
  accountId: string
  securityId: string
  strategyId: string
  cycleId: string
  originalQty: string
  originalCost: string
  remainingQty: string
  remainingCost: string
  unitCost: string
  purchasePrice?: string | null
  executedAt: string
  status: string
  targets?: ProfitTarget[]
  unrealizedPnl?: string | null
  unrealizedReturnPct?: string | null
  effectiveTarget?: EffectiveTarget | null
}

export interface LotsSummary {
  remainingQty: string
  remainingCost: string
  realizedPnl: string
  unrealizedPnl: string | null
  lastSellPrice?: string | null
  lastSellExecutedAt?: string | null
  vsLastSellPct?: string | null
}

export interface LotsRead {
  lots: Lot[]
  closedLotCount: number
  realizedPnl: string
  summary: LotsSummary
  quote?: Quote | null
  currency?: Currency
  closedTradeDetails?: SettledTradeDetail[]
  accountId?: string
  strategyId?: string
  needsRefresh?: boolean
}

export interface SettledTradeDetail {
  lotId: string
  tradeId: string
  side: 'BUY' | 'SELL'
  executedAt: string
  qty: string
  originalTradeQty: string
  price: string
  cashAmount: string
  realizedPnl: string | null
}

export interface ProfitTarget {
  id: string
  lotId: string
  targetReturnPct: string
  plannedSellQty: string
  calculationBasis: string
  targetPriceEstimate?: string | null
  alertEnabled: boolean
  status: string
  triggeredAt?: string | null
  createdAt?: string
}

export interface TradeMatchItem {
  id: string
  sellTradeId: string
  lotId: string
  matchedQty: string
  allocatedBuyCost: string
  allocatedSellNet: string
  realizedPnl: string
  matchingMethod: MatchingMethod
  createdAt: string
}

export interface Trade {
  id: string
  accountId: string
  securityId: string
  strategyId: string
  side: 'BUY' | 'SELL'
  executedAt: string
  qty: string
  price: string
  grossAmount: string
  feesTotal: string
  commission: string
  stampDuty: string
  transferFee: string
  otherFee: string
  revision: number
  status: string
  clientRequestId?: string | null
  memo?: string | null
  currency?: Currency
  market?: string | null
  symbol?: string | null
  name?: string | null
  securityType?: string | null
  matches?: TradeMatchItem[]
}

export interface TradeUpdate {
  revision: number
  executedAt?: string
  qty?: string
  price?: string
  commission?: string
  stampDuty?: string
  transferFee?: string
  otherFee?: string
  memo?: string | null
  reason?: string
  matches?: Array<{ lotId: string; matchedQty: string }>
}

export interface TradeUpdateRead {
  trade: Trade
  needsRefresh: boolean
}

export interface PositionRefreshScope {
  accountId: string
  securityId: string
  strategyId?: string
  market?: string | null
  symbol?: string | null
  name?: string | null
  securityType?: string | null
}

export interface RecalculationRead {
  rebuiltLots: number
  rebuiltMatches: number
  needsRefresh?: boolean
}

export interface AnalyticsSummary {
  currency?: Currency
  totalBuyCashOut: string
  totalSellCashIn: string
  realizedPnl: string
  unrealizedPnl?: string | null
  remainingQty: string
  remainingCost: string
}

export interface LowestPriceGroup {
  purchasePrice: string
  lotCount: number
  remainingQty: string
  remainingCost: string
  unrealizedPnl: string | null
  unrealizedReturnPct: string | null
}

export interface DashboardPosition extends Position {
  quote: Quote | null
  unrealizedReturnPct: string | null
  lowestPriceGroup: LowestPriceGroup | null
  lastSellPrice?: string | null
  lastSellExecutedAt?: string | null
  vsLastSellPct?: string | null
  avgAmplitude20d?: string | null
  avgAmplitudeDays?: number | null
  avgAmplitudeAsOf?: string | null
  needsRefresh?: boolean
  /** 前端视图层混入关注信息时的扩展元数据。 */
  isWatchlist?: boolean
  isWatchlistOnly?: boolean
  targetBuyPrice?: string | null
  alertEnabled?: boolean
  watchlistNote?: string | null
  vsTargetBuyPct?: string | null
  hitBuyTarget?: boolean
}

export interface WatchlistItem {
  id: string
  accountId: string
  securityId: string
  strategyId: string
  market: string
  symbol: string
  name?: string | null
  securityType?: string | null
  currency?: Currency | null
  sortOrder: number
  targetBuyPrice?: string | null
  alertEnabled: boolean
  note?: string | null
  hasOpenPosition: boolean
  realizedPnl: string
  lastSellPrice?: string | null
  lastSellExecutedAt?: string | null
  vsLastSellPct?: string | null
  vsTargetBuyPct?: string | null
  hitBuyTarget: boolean
  avgAmplitude20d?: string | null
  avgAmplitudeDays?: number | null
  avgAmplitudeAsOf?: string | null
  quote: Quote | null
  security?: Security | null
  createdAt?: string | null
  updatedAt?: string | null
}

export interface WatchlistUpsertPayload {
  securityId: string
  accountId?: string
  sortOrder?: number
  targetBuyPrice?: string | null
  alertEnabled?: boolean
  note?: string | null
}

export interface WatchlistUpdatePayload {
  sortOrder?: number
  targetBuyPrice?: string | null
  alertEnabled?: boolean
  note?: string | null
}

export interface DashboardSummary extends AnalyticsSummary {
  marketValue: string | null
  currency: Currency
  unrealizedPnl: string | null
  unrealizedReturnPct: string | null
  valuationStatus: ValuationStatus
  totalOpenPositions: number
  quotedOpenPositions: number
  staleOpenPositions: number
}

export interface DashboardRead {
  accountId: string
  currency: Currency
  asOf: string
  marketSessionOpen: boolean
  marketSession?: MarketSessionPhase
  pollAfterSeconds: number
  positions: DashboardPosition[]
  summary: DashboardSummary
  quotes: Quote[]
  pendingRefreshScopes?: PositionRefreshScope[]
}

export interface SellPreviewMatch {
  lotId: string
  buyTradeId: string
  buyExecutedAt: string
  buyPrice: string
  buyQty: string
  availableQty: string
  matchedQty: string
  allocatedBuyCost: string
  allocatedSellNet: string
  realizedPnl: string
  matchingMethod: MatchingMethod
}

export interface SellPreview {
  currency: Currency
  executedAt: string
  qty: string
  price: string
  grossAmount: string
  feesTotal: string
  cashIn: string
  realizedPnl: string
  matches: SellPreviewMatch[]
}

export interface TradeImportRowPayload {
  rowNumber: number
  executedAt: string
  side: 'BUY' | 'SELL'
  price: string
  qty: string
  commission?: string | null
  stampDuty?: string | null
  transferFee?: string | null
  otherFee?: string | null
  memo?: string | null
}

export interface TradeImportRequestPayload {
  accountId?: string
  strategyId?: string
  matchingMethod: TradeImportMatchingMethod
  rows: TradeImportRowPayload[]
}

export interface TradeImportPreviewError {
  rowNumber: number
  code: string
  message: string
}

export interface TradeImportPreviewMatch {
  lotId: string
  sourceRowNumber: number | null
  buyExecutedAt: string
  buyPrice: string
  matchedQty: string
  allocatedBuyCost: string
  allocatedSellNet: string
  realizedPnl: string
  matchingMethod: MatchingMethod
}

export interface TradeImportPreviewItem {
  rowNumber: number
  orderIndex: number
  executedAt: string
  side: 'BUY' | 'SELL'
  qty: string
  price: string
  grossAmount: string
  commission: string
  stampDuty: string
  transferFee: string
  otherFee: string
  feesTotal: string
  commissionAuto: boolean
  stampDutyAuto: boolean
  memo?: string | null
  realizedPnl: string | null
  matches: TradeImportPreviewMatch[]
}

export interface TradeImportPreviewSummary {
  totalCount: number
  buyCount: number
  sellCount: number
  totalFees: string
  realizedPnl: string
  endingQty: string
}

export interface TradeImportPreviewRead {
  canImport: boolean
  accountId: string
  securityId: string
  strategyId: string | null
  currency: Currency
  matchingMethod: TradeImportMatchingMethod
  feeAutoApplicable: boolean
  summary: TradeImportPreviewSummary
  errors: TradeImportPreviewError[]
  items: TradeImportPreviewItem[]
}

export interface TradeImportCommitRead {
  importBatchId: string
  accountId: string
  securityId: string
  strategyId: string
  matchingMethod: TradeImportMatchingMethod
  importedCount: number
  buyCount: number
  sellCount: number
  trades: Trade[]
}

export interface AccountTradeImportRowPayload extends TradeImportRowPayload {
  symbol: string
  market?: string | null
  securityName?: string | null
}

export interface AccountTradeImportRequestPayload {
  strategyId?: string
  matchingMethod: TradeImportMatchingMethod
  rows: AccountTradeImportRowPayload[]
}

export interface AccountTradeImportSecuritySummary {
  securityId: string | null
  market: string
  symbol: string
  name: string
  securityType: string
  isNewSecurity: boolean
  totalCount: number
  buyCount: number
  sellCount: number
  totalFees: string
  realizedPnl: string
  endingQty: string
  errorCount: number
}

export interface AccountTradeImportPreviewItem extends TradeImportPreviewItem {
  securityId: string | null
  market: string
  symbol: string
  securityName: string
  securityType: string
  isNewSecurity: boolean
}

export interface AccountTradeImportPreviewSummary {
  securityCount: number
  newSecurityCount: number
  totalCount: number
  buyCount: number
  sellCount: number
  totalFees: string
  realizedPnl: string
}

export interface AccountTradeImportPreviewRead {
  canImport: boolean
  accountId: string
  strategyId: string | null
  currency: Currency
  matchingMethod: TradeImportMatchingMethod
  feeAutoApplicable: boolean
  summary: AccountTradeImportPreviewSummary
  securities: AccountTradeImportSecuritySummary[]
  errors: TradeImportPreviewError[]
  items: AccountTradeImportPreviewItem[]
}

export interface AccountTradeImportCommitRead {
  importBatchId: string
  accountId: string
  strategyId: string
  matchingMethod: TradeImportMatchingMethod
  securityCount: number
  importedCount: number
  buyCount: number
  sellCount: number
  createdSecurities: Security[]
  trades: Trade[]
}

export interface ClearSecurityTradesRead {
  accountId: string
  securityId: string
  strategyId: string
  deletedTrades: number
  deletedLots: number
  deletedMatches: number
  deletedCycles: number
}

export interface WeComNotificationSetting {
  channelType: string
  enabled: boolean
  configured: boolean
  maskedWebhookUrl: string | null
  updatedAt: string | null
}

export interface WeComNotificationUpdate {
  enabled: boolean
  webhookUrl?: string | null
}

export interface WeComNotificationTestResult {
  ok: boolean
  message: string
}

export type StrategyRowStatus = 'PENDING' | 'BOUGHT' | 'COMPLETED'

export type StrategyImportMode = 'replace' | 'append'

export interface StrategyRow {
  id: string
  securityId: string
  sortOrder: number
  buyPrice: string | null
  buyQty: string | null
  sellPrice: string | null
  sellQty: string | null
  note: string | null
  status: StrategyRowStatus
  createdAt: string
  updatedAt: string
}

export interface StrategyRowInput {
  buyPrice?: string | null
  buyQty?: string | null
  sellPrice?: string | null
  sellQty?: string | null
  note?: string | null
  status?: StrategyRowStatus
}

export interface StrategyRowUpdate {
  buyPrice?: string | null
  buyQty?: string | null
  sellPrice?: string | null
  sellQty?: string | null
  note?: string | null
  status?: StrategyRowStatus
  sortOrder?: number
}

export interface ApiError {
  error?: { code?: string; message?: string; details?: Record<string, unknown> }
}
