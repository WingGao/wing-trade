import { api } from '../api/client'
import type { BenchmarkChartRead, BenchmarkIntradayRead, RemoteChartPeriod } from '../api/types'
import { CSI300_SYMBOL } from './benchmark'

interface CacheEntry<T> {
  data: T
  cachedAt: number
}

const INTRADAY_CACHE_TTL_MS = 15_000
const CHART_CACHE_TTL_MS: Record<RemoteChartPeriod, number> = {
  day: 60_000,
  week: 300_000,
  month: 300_000,
  quarter: 300_000,
}

const intradayCache = new Map<string, CacheEntry<BenchmarkIntradayRead>>()
const intradayInFlight = new Map<string, Promise<BenchmarkIntradayRead | null>>()
const chartCache = new Map<string, CacheEntry<BenchmarkChartRead>>()
const chartInFlight = new Map<string, Promise<BenchmarkChartRead | null>>()

/** 读取并缓存基准指数当日分时（支持单飞合并与失败静默降级）。 */
export async function fetchBenchmarkIntradayCached(
  symbol = CSI300_SYMBOL,
  options?: { force?: boolean },
): Promise<BenchmarkIntradayRead | null> {
  const key = symbol.trim().toUpperCase()
  const now = Date.now()
  const cached = intradayCache.get(key)
  if (!options?.force && cached && now - cached.cachedAt < INTRADAY_CACHE_TTL_MS) {
    return cached.data
  }
  const existingFlight = intradayInFlight.get(key)
  if (existingFlight) {
    return existingFlight
  }

  const request = api
    .benchmarkIntraday(key)
    .then((result) => {
      if (result.points.length > 0) {
        intradayCache.set(key, { data: result, cachedAt: Date.now() })
        return result
      }
      return cached?.data ?? null
    })
    .catch(() => cached?.data ?? null)
    .finally(() => {
      intradayInFlight.delete(key)
    })

  intradayInFlight.set(key, request)
  return request
}

/** 读取并缓存基准指数多周期 K 线（支持单飞合并与失败静默降级）。 */
export async function fetchBenchmarkChartCached(
  period: RemoteChartPeriod,
  symbol = CSI300_SYMBOL,
  options?: { force?: boolean },
): Promise<BenchmarkChartRead | null> {
  const normalizedSymbol = symbol.trim().toUpperCase()
  const key = `${normalizedSymbol}|${period}`
  const now = Date.now()
  const ttl = CHART_CACHE_TTL_MS[period]
  const cached = chartCache.get(key)
  if (!options?.force && cached && now - cached.cachedAt < ttl) {
    return cached.data
  }
  const existingFlight = chartInFlight.get(key)
  if (existingFlight) {
    return existingFlight
  }

  const request = api
    .benchmarkChart(period, normalizedSymbol)
    .then((result) => {
      if (result.bars.length > 0) {
        chartCache.set(key, { data: result, cachedAt: Date.now() })
        return result
      }
      return cached?.data ?? null
    })
    .catch(() => cached?.data ?? null)
    .finally(() => {
      chartInFlight.delete(key)
    })

  chartInFlight.set(key, request)
  return request
}

/** 清空前端基准指数内存缓存（供测试隔离或主动重置使用）。 */
export function clearBenchmarkCache(): void {
  intradayCache.clear()
  intradayInFlight.clear()
  chartCache.clear()
  chartInFlight.clear()
}
