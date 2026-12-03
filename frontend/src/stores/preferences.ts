import { defineStore } from 'pinia'
import { ref, watch } from 'vue'

const SHOW_WATCHLIST_STORAGE_KEY = 'wing-trade:showWatchlist'
const MERGE_LOTS_BY_PRICE_STORAGE_KEY = 'wing-trade:mergeLotsByPrice'
const SHOW_STRATEGY_PERCENT_STORAGE_KEY = 'wing-trade:showStrategyPercent'
const GRAYSCALE_MODE_STORAGE_KEY = 'wing-trade:grayscaleMode'
const SHOW_DETAIL_CHART_STORAGE_KEY = 'wing-trade:showDetailChart'
const SHOW_BENCHMARK_OVERLAY_STORAGE_KEY = 'wing-trade:showBenchmarkOverlay'

/** 将全局黑白模式样式类同步到文档根元素，避免挂在 body 上影响 fixed 定位。 */
function applyGrayscaleClass(enabled: boolean): void {
  if (typeof document === 'undefined' || !document.documentElement) {
    return
  }
  document.documentElement.classList.toggle('is-grayscale', enabled)
}

/** 从本地存储读取布尔偏好，缺失或不可用时回退默认值。 */
function readStoredBoolean(key: string, fallback: boolean): boolean {
  if (typeof window === 'undefined' || typeof window.localStorage === 'undefined') {
    return fallback
  }
  try {
    const raw = window.localStorage.getItem(key)
    if (raw === 'true') return true
    if (raw === 'false') return false
    return fallback
  } catch {
    return fallback
  }
}

/** 将布尔偏好写入本地存储，忽略隐私模式下的存储异常。 */
function writeStoredBoolean(key: string, value: boolean): void {
  if (typeof window === 'undefined' || typeof window.localStorage === 'undefined') {
    return
  }
  try {
    window.localStorage.setItem(key, value ? 'true' : 'false')
  } catch {
    // 忽略本地存储写入异常
  }
}

export const usePreferencesStore = defineStore('preferences', () => {
  const includeClosed = ref(false)
  const showWatchlist = ref(readStoredBoolean(SHOW_WATCHLIST_STORAGE_KEY, true))
  const mergeLotsByPrice = ref(readStoredBoolean(MERGE_LOTS_BY_PRICE_STORAGE_KEY, true))
  const showStrategyPercent = ref(readStoredBoolean(SHOW_STRATEGY_PERCENT_STORAGE_KEY, true))
  const grayscaleMode = ref(readStoredBoolean(GRAYSCALE_MODE_STORAGE_KEY, false))
  const showDetailChart = ref(readStoredBoolean(SHOW_DETAIL_CHART_STORAGE_KEY, true))
  const showBenchmarkOverlay = ref(readStoredBoolean(SHOW_BENCHMARK_OVERLAY_STORAGE_KEY, true))
  const redUp = ref(true)

  /** 切换是否显示历史已结清仓位。 */
  const toggleClosed = () => {
    includeClosed.value = !includeClosed.value
  }

  /** 切换是否在活动仓位“全部”标签中混入已关注的空仓标的。 */
  const toggleWatchlist = () => {
    showWatchlist.value = !showWatchlist.value
  }

  /** 切换持仓批次是否按买入价格合并展示。 */
  const toggleMergeLotsByPrice = () => {
    mergeLotsByPrice.value = !mergeLotsByPrice.value
  }

  /** 切换买卖策略网格是否显示买入价/卖出价相对百分比。 */
  const toggleShowStrategyPercent = () => {
    showStrategyPercent.value = !showStrategyPercent.value
  }

  /** 切换全局页面黑白（灰度）滤镜模式。 */
  const toggleGrayscaleMode = () => {
    grayscaleMode.value = !grayscaleMode.value
  }

  /** 切换桌面端详情页趋势图卡片的展开或收起状态。 */
  const toggleShowDetailChart = () => {
    showDetailChart.value = !showDetailChart.value
  }

  /** 切换 A 股图表是否叠加沪深300指数对比线。 */
  const toggleShowBenchmarkOverlay = () => {
    showBenchmarkOverlay.value = !showBenchmarkOverlay.value
  }

  watch(showWatchlist, (next) => {
    writeStoredBoolean(SHOW_WATCHLIST_STORAGE_KEY, next)
  })

  watch(mergeLotsByPrice, (next) => {
    writeStoredBoolean(MERGE_LOTS_BY_PRICE_STORAGE_KEY, next)
  })

  watch(showStrategyPercent, (next) => {
    writeStoredBoolean(SHOW_STRATEGY_PERCENT_STORAGE_KEY, next)
  })

  watch(
    grayscaleMode,
    (next) => {
      writeStoredBoolean(GRAYSCALE_MODE_STORAGE_KEY, next)
      applyGrayscaleClass(next)
    },
    { immediate: true },
  )

  watch(showDetailChart, (next) => {
    writeStoredBoolean(SHOW_DETAIL_CHART_STORAGE_KEY, next)
  })

  watch(showBenchmarkOverlay, (next) => {
    writeStoredBoolean(SHOW_BENCHMARK_OVERLAY_STORAGE_KEY, next)
  })

  return {
    includeClosed,
    showWatchlist,
    mergeLotsByPrice,
    showStrategyPercent,
    grayscaleMode,
    showDetailChart,
    showBenchmarkOverlay,
    redUp,
    toggleClosed,
    toggleWatchlist,
    toggleMergeLotsByPrice,
    toggleShowStrategyPercent,
    toggleGrayscaleMode,
    toggleShowDetailChart,
    toggleShowBenchmarkOverlay,
  }
})
