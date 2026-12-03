<script setup lang="ts">
import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  LineSeries,
  LineStyle,
  createChart,
  type CandlestickData,
  type HistogramData,
  type IChartApi,
  type ISeriesApi,
  type LineData,
  type LogicalRange,
  type MouseEventParams,
  type Time,
} from 'lightweight-charts'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { ChartBar, Currency, RemoteChartPeriod } from '../api/types'
import {
  CSI300_LABEL,
  alignBenchmarkBars,
  calculateKlineCorrelation,
  formatCorrelationSummary,
} from '../utils/benchmark'
import { formatDecimal, formatMoney, formatSignedPercent, trendClass } from '../utils/format'
import { calculateMovingAverage, formatVolume } from '../utils/kline'

const UP_COLOR = '#e34d3c'
const DOWN_COLOR = '#199868'
const UP_VOLUME_COLOR = 'rgba(227, 77, 60, 0.38)'
const DOWN_VOLUME_COLOR = 'rgba(25, 152, 104, 0.38)'
const MA5_COLOR = '#f59e0b'
const MA10_COLOR = '#3b82f6'
const MA20_COLOR = '#a855f7'
const BENCHMARK_COLOR = '#0d9488'

const props = withDefaults(
  defineProps<{
    bars: ChartBar[]
    currency?: Currency
    period: RemoteChartPeriod
    compact?: boolean
    loading?: boolean
    benchmarkBars?: ChartBar[]
    benchmarkLabel?: string
    showBenchmark?: boolean
  }>(),
  {
    currency: 'CNY',
    compact: false,
    loading: false,
    benchmarkBars: () => [],
    benchmarkLabel: CSI300_LABEL,
    showBenchmark: false,
  },
)

const wrapperRef = ref<HTMLDivElement | null>(null)
const canvasHostRef = ref<HTMLDivElement | null>(null)
const hoveredDate = ref<string | null>(null)
const tooltipPoint = ref<{ x: number; y: number } | null>(null)
const visibleRange = ref<{ from: number; to: number } | null>(null)

let chart: IChartApi | null = null
let candleSeries: ISeriesApi<'Candlestick'> | null = null
let volumeSeries: ISeriesApi<'Histogram'> | null = null
let ma5Series: ISeriesApi<'Line'> | null = null
let ma10Series: ISeriesApi<'Line'> | null = null
let ma20Series: ISeriesApi<'Line'> | null = null
let benchmarkSeries: ISeriesApi<'Line'> | null = null
let resizeObserver: ResizeObserver | null = null
let lastSignature = ''

const chartHeight = computed(() => (props.compact ? 236 : 304))

/** 构建日期到原始精确 K 线的索引表，保证悬浮展示直接使用后端精度。 */
const barByDate = computed(() => {
  const map = new Map<string, ChartBar>()
  for (const bar of props.bars) {
    map.set(bar.date, bar)
  }
  return map
})

/** 计算 MA5/MA10/MA20 均线序列及按日期索引表。 */
const maSeriesData = computed(() => {
  const ma5 = calculateMovingAverage(props.bars, 5)
  const ma10 = calculateMovingAverage(props.bars, 10)
  const ma20 = calculateMovingAverage(props.bars, 20)
  return {
    ma5,
    ma10,
    ma20,
    ma5Map: new Map(ma5.map((item) => [item.time, item.value])),
    ma10Map: new Map(ma10.map((item) => [item.time, item.value])),
    ma20Map: new Map(ma20.map((item) => [item.time, item.value])),
  }
})

/** 当前顶部图例聚焦的 K 线（悬停时取悬停根，否则取最新一根）。 */
const legendBar = computed<ChartBar | null>(() => {
  if (hoveredDate.value) {
    return barByDate.value.get(hoveredDate.value) ?? null
  }
  return props.bars.length ? props.bars[props.bars.length - 1]! : null
})

/** 当前悬停中的 K 线（用于显示悬浮详情卡片）。 */
const activeBar = computed<ChartBar | null>(() => {
  if (!hoveredDate.value) return null
  return barByDate.value.get(hoveredDate.value) ?? null
})

/** 顶部 MA5/MA10/MA20 展示文本。 */
const legendMa = computed(() => {
  const date = legendBar.value?.date
  if (!date) return { ma5: '—', ma10: '—', ma20: '—' }
  const fmt = (value: number | undefined) => (value !== undefined ? formatDecimal(String(value), 3) : '—')
  return {
    ma5: fmt(maSeriesData.value.ma5Map.get(date)),
    ma10: fmt(maSeriesData.value.ma10Map.get(date)),
    ma20: fmt(maSeriesData.value.ma20Map.get(date)),
  }
})

/** 按个股日期主轴与周期桶对齐后的基准指数序列及按日期索引表。 */
const alignedBenchmark = computed(() => {
  if (!props.showBenchmark || !props.bars.length || !props.benchmarkBars.length) {
    return { points: [], byStockDate: new Map() }
  }
  return alignBenchmarkBars(props.bars, props.benchmarkBars, props.period)
})

/** 当前顶部图例聚焦的基准指数点（悬停取悬停根，否则取最新对齐根）。 */
const legendBenchmark = computed(() => {
  if (!alignedBenchmark.value.points.length) return null
  const date = legendBar.value?.date
  if (date) {
    const matched = alignedBenchmark.value.byStockDate.get(date)
    if (matched) return matched
  }
  const lastPoint = alignedBenchmark.value.points[alignedBenchmark.value.points.length - 1]
  return lastPoint ? alignedBenchmark.value.byStockDate.get(lastPoint.time) ?? null : null
})

/** 当前悬停 K 线对应的基准指数点（用于悬浮详情卡片）。 */
const activeBenchmark = computed(() => {
  const date = activeBar.value?.date
  if (!date) return null
  return alignedBenchmark.value.byStockDate.get(date) ?? null
})

/** 基于当前可视区间动态计算的个股与基准周期收益率皮尔逊相关系数摘要。 */
const correlationSummary = computed(() => {
  if (!alignedBenchmark.value.points.length) return null
  const from = visibleRange.value ? visibleRange.value.from : 0
  const to = visibleRange.value ? visibleRange.value.to : props.bars.length - 1
  const r = calculateKlineCorrelation(props.bars, alignedBenchmark.value.byStockDate, from, to)
  return formatCorrelationSummary(r)
})

/** 监听时间轴可视逻辑区间变化，实时更新当前视野内的相关性指标。 */
function handleVisibleRangeChange(range: LogicalRange | null): void {
  if (!range) {
    visibleRange.value = null
    return
  }
  visibleRange.value = { from: range.from, to: range.to }
}

/** 悬浮卡片的定位样式，靠近右边界时自动翻转到十字准星左侧避免溢出。 */
const tooltipStyle = computed<Record<string, string>>((): Record<string, string> => {
  if (!tooltipPoint.value || !wrapperRef.value) return {}
  const width = wrapperRef.value.clientWidth || 320
  const alignLeft = tooltipPoint.value.x > width * 0.58
  return {
    left: `${Math.max(8, Math.min(tooltipPoint.value.x, width - 8))}px`,
    top: '36px',
    transform: alignLeft ? 'translateX(calc(-100% - 12px))' : 'translateX(12px)',
  }
})

/** 将 Lightweight Charts 的 Time 对象转换为 YYYY-MM-DD 字符串。 */
function resolveTimeKey(time: Time | undefined): string | null {
  if (typeof time === 'string') return time
  if (time && typeof time === 'object' && 'year' in time && 'month' in time && 'day' in time) {
    const mm = String(time.month).padStart(2, '0')
    const dd = String(time.day).padStart(2, '0')
    return `${time.year}-${mm}-${dd}`
  }
  return null
}

/** 格式化 K 线价格字段（3 位小数）。 */
function formatBarPrice(raw: string | null | undefined): string {
  if (!raw) return '—'
  return formatMoney(raw, props.currency, 3)
}

/** 处理十字准星移动事件，同步更新悬浮 K 线与提示框坐标。 */
function handleCrosshairMove(param: MouseEventParams<Time>): void {
  if (!param.point || !param.time || param.point.x < 0 || param.point.y < 0) {
    hoveredDate.value = null
    tooltipPoint.value = null
    return
  }
  const dateKey = resolveTimeKey(param.time)
  if (!dateKey || !barByDate.value.has(dateKey)) {
    hoveredDate.value = null
    tooltipPoint.value = null
    return
  }
  hoveredDate.value = dateKey
  tooltipPoint.value = { x: param.point.x, y: param.point.y }
}

/** 初始化 Lightweight Charts 实例与蜡烛/成交量/均线图层。 */
function initChart(): void {
  const host = canvasHostRef.value
  if (!host || chart) return
  const initialWidth = Math.max(host.clientWidth || 320, 200)
  chart = createChart(host, {
    width: initialWidth,
    height: chartHeight.value,
    layout: {
      background: { type: ColorType.Solid, color: '#ffffff' },
      textColor: '#64748b',
      fontSize: 11,
      attributionLogo: false,
    },
    grid: {
      vertLines: { color: '#f1f5f9' },
      horzLines: { color: '#eef2f6' },
    },
    crosshair: {
      mode: CrosshairMode.Normal,
      vertLine: { color: '#94a3b8', width: 1, style: 2, labelBackgroundColor: '#334155' },
      horzLine: { color: '#cbd5e1', width: 1, style: 2, labelBackgroundColor: '#334155' },
    },
    rightPriceScale: {
      borderColor: '#e2e8f0',
      scaleMargins: { top: 0.08, bottom: 0.28 },
    },
    timeScale: {
      borderColor: '#e2e8f0',
      timeVisible: false,
      rightOffset: 2,
      minBarSpacing: 3,
    },
    handleScroll: {
      mouseWheel: true,
      pressedMouseMove: true,
      horzTouchDrag: true,
      vertTouchDrag: false,
    },
    handleScale: {
      axisPressedMouseMove: true,
      mouseWheel: true,
      pinch: true,
    },
  })

  candleSeries = chart.addSeries(CandlestickSeries, {
    upColor: UP_COLOR,
    downColor: DOWN_COLOR,
    borderUpColor: UP_COLOR,
    borderDownColor: DOWN_COLOR,
    wickUpColor: UP_COLOR,
    wickDownColor: DOWN_COLOR,
    priceFormat: { type: 'price', precision: 3, minMove: 0.001 },
  })

  volumeSeries = chart.addSeries(HistogramSeries, {
    priceFormat: { type: 'volume' },
    priceScaleId: 'volume',
    lastValueVisible: false,
    priceLineVisible: false,
  })
  chart.priceScale('volume').applyOptions({
    scaleMargins: { top: 0.78, bottom: 0 },
    visible: false,
  })

  const maBaseOptions = {
    lineWidth: 1 as const,
    priceLineVisible: false,
    lastValueVisible: false,
    crosshairMarkerVisible: false,
  }
  ma5Series = chart.addSeries(LineSeries, { ...maBaseOptions, color: MA5_COLOR })
  ma10Series = chart.addSeries(LineSeries, { ...maBaseOptions, color: MA10_COLOR })
  ma20Series = chart.addSeries(LineSeries, { ...maBaseOptions, color: MA20_COLOR })

  benchmarkSeries = chart.addSeries(LineSeries, {
    priceScaleId: 'benchmark',
    color: BENCHMARK_COLOR,
    lineWidth: 2,
    lineStyle: LineStyle.Dashed,
    priceLineVisible: false,
    lastValueVisible: false,
    crosshairMarkerVisible: true,
    crosshairMarkerRadius: 3,
    priceFormat: { type: 'price', precision: 2, minMove: 0.01 },
  })
  chart.priceScale('benchmark').applyOptions({
    visible: false,
    autoScale: true,
    scaleMargins: { top: 0.08, bottom: 0.28 },
  })

  chart.subscribeCrosshairMove(handleCrosshairMove)
  chart.timeScale().subscribeVisibleLogicalRangeChange(handleVisibleRangeChange)

  if (typeof ResizeObserver !== 'undefined') {
    resizeObserver = new ResizeObserver((entries) => {
      const entry = entries[0]
      if (!entry || !chart) return
      const nextWidth = Math.floor(entry.contentRect.width)
      if (nextWidth > 0) {
        chart.applyOptions({ width: nextWidth, height: chartHeight.value })
      }
    })
    resizeObserver.observe(host)
  }
}

/** 将最新 K 线、成交量、均线与基准指数数据同步写入图表面板，切标的或切周期时自动适配视野。 */
function syncSeriesData(): void {
  if (!chart || !candleSeries || !volumeSeries || !ma5Series || !ma10Series || !ma20Series || !benchmarkSeries) return
  if (!props.bars.length) {
    candleSeries.setData([])
    volumeSeries.setData([])
    ma5Series.setData([])
    ma10Series.setData([])
    ma20Series.setData([])
    benchmarkSeries.setData([])
    hoveredDate.value = null
    tooltipPoint.value = null
    visibleRange.value = null
    lastSignature = ''
    return
  }

  const candles: CandlestickData<Time>[] = []
  const volumes: HistogramData<Time>[] = []
  for (const bar of props.bars) {
    const open = Number(bar.open)
    const high = Number(bar.high)
    const low = Number(bar.low)
    const close = Number(bar.close)
    const vol = Number(bar.volume)
    if (!Number.isFinite(open) || !Number.isFinite(high) || !Number.isFinite(low) || !Number.isFinite(close)) {
      continue
    }
    const isUp = close >= open
    candles.push({ time: bar.date, open, high, low, close })
    volumes.push({
      time: bar.date,
      value: Number.isFinite(vol) && vol > 0 ? vol : 0,
      color: isUp ? UP_VOLUME_COLOR : DOWN_VOLUME_COLOR,
    })
  }

  candleSeries.setData(candles)
  volumeSeries.setData(volumes)
  ma5Series.setData(maSeriesData.value.ma5 as LineData<Time>[])
  ma10Series.setData(maSeriesData.value.ma10 as LineData<Time>[])
  ma20Series.setData(maSeriesData.value.ma20 as LineData<Time>[])
  benchmarkSeries.setData(alignedBenchmark.value.points as LineData<Time>[])

  const signature = `${props.period}|${props.bars[0]?.date ?? ''}|${props.bars.length}`
  if (signature !== lastSignature) {
    lastSignature = signature
    visibleRange.value = null
    chart.timeScale().fitContent()
  }
}

/** 销毁图表与容器监听，释放 Canvas 资源。 */
function disposeChart(): void {
  if (resizeObserver) {
    resizeObserver.disconnect()
    resizeObserver = null
  }
  if (chart) {
    chart.unsubscribeCrosshairMove(handleCrosshairMove)
    chart.timeScale().unsubscribeVisibleLogicalRangeChange(handleVisibleRangeChange)
    chart.remove()
    chart = null
  }
  candleSeries = null
  volumeSeries = null
  ma5Series = null
  ma10Series = null
  ma20Series = null
  benchmarkSeries = null
}

onMounted(async () => {
  await nextTick()
  if (props.bars.length) {
    initChart()
    syncSeriesData()
  }
})

watch(
  () => [props.bars, props.period, chartHeight.value, props.benchmarkBars, props.showBenchmark] as const,
  async () => {
    if (!props.bars.length) {
      if (chart) syncSeriesData()
      return
    }
    await nextTick()
    if (!chart) {
      initChart()
    } else if (canvasHostRef.value) {
      const nextWidth = Math.floor(canvasHostRef.value.clientWidth)
      if (nextWidth > 0) {
        chart.applyOptions({ width: nextWidth, height: chartHeight.value })
      }
    }
    syncSeriesData()
  },
  { deep: false },
)

onBeforeUnmount(() => {
  disposeChart()
})
</script>

<template>
  <div ref="wrapperRef" class="kline-chart" :class="{ 'is-compact': compact }" v-loading="loading">
    <div v-if="bars.length" class="kline-legend">
      <div class="kline-ma-list">
        <span class="ma-item ma5">MA5 {{ legendMa.ma5 }}</span>
        <span class="ma-item ma10">MA10 {{ legendMa.ma10 }}</span>
        <span class="ma-item ma20">MA20 {{ legendMa.ma20 }}</span>
        <span v-if="legendBenchmark" class="ma-item benchmark" data-testid="kline-benchmark-legend">
          <i class="benchmark-dash" />
          {{ benchmarkLabel }} {{ formatDecimal(legendBenchmark.rawClose, 2) }}
          <span v-if="legendBenchmark.rawChangePct !== null" :class="trendClass(legendBenchmark.rawChangePct)">
            ({{ formatSignedPercent(legendBenchmark.rawChangePct) }})
          </span>
        </span>
        <span
          v-if="correlationSummary"
          :class="['kline-corr-badge', `is-${correlationSummary.tone}`]"
          data-testid="kline-correlation-badge"
          :title="`当前可视区间收益率皮尔逊相关系数（${correlationSummary.level}）`"
        >
          相关 r={{ correlationSummary.text }}<template v-if="correlationSummary.value !== null"> · {{ correlationSummary.level }}</template>
        </span>
      </div>
      <span class="kline-adjust-tag">前复权 · 滚轮/手势可缩放</span>
    </div>

    <div
      v-show="bars.length > 0"
      ref="canvasHostRef"
      class="kline-canvas-host"
      :style="{ height: `${chartHeight}px` }"
      role="img"
      aria-label="前复权 K 线蜡烛图"
    />

    <div
      v-if="activeBar"
      class="kline-tooltip"
      :style="tooltipStyle"
      role="status"
      aria-live="polite"
    >
      <div class="kline-tooltip-date">{{ activeBar.date }}</div>
      <div class="kline-tooltip-grid">
        <span class="kline-label">开</span><span class="kline-val">{{ formatBarPrice(activeBar.open) }}</span>
        <span class="kline-label">收</span><span class="kline-val" :class="trendClass(activeBar.changePct)">{{ formatBarPrice(activeBar.close) }}</span>
        <span class="kline-label">高</span><span class="kline-val">{{ formatBarPrice(activeBar.high) }}</span>
        <span class="kline-label">低</span><span class="kline-val">{{ formatBarPrice(activeBar.low) }}</span>
        <span class="kline-label">涨跌</span><span class="kline-val" :class="trendClass(activeBar.changePct)">{{ formatSignedPercent(activeBar.changePct) }}</span>
        <span class="kline-label">振幅</span><span class="kline-val">{{ activeBar.amplitudePct ? `${activeBar.amplitudePct}%` : '—' }}</span>
        <span class="kline-label">成交量</span><span class="kline-val">{{ formatVolume(activeBar.volume) }}</span>
        <template v-if="activeBenchmark">
          <span class="kline-label">{{ benchmarkLabel }}</span>
          <span class="kline-val benchmark">{{ formatDecimal(activeBenchmark.rawClose, 2) }}</span>
          <span class="kline-label">指数涨跌</span>
          <span class="kline-val" :class="trendClass(activeBenchmark.rawChangePct)">{{ formatSignedPercent(activeBenchmark.rawChangePct) }}</span>
          <span class="kline-label">相对大盘</span>
          <span class="kline-val" :class="trendClass(activeBenchmark.excessPct)">{{ formatSignedPercent(activeBenchmark.excessPct) }}</span>
        </template>
      </div>
    </div>

    <div v-if="!bars.length && !loading" class="kline-empty">暂无该周期 K 线数据</div>
  </div>
</template>

<style scoped>
.kline-chart {
  position: relative;
  width: 100%;
  min-height: 220px;
  overflow: hidden;
}
.kline-chart.is-compact {
  min-height: 180px;
}
.kline-legend {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  padding: 2px 0 6px;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
}
.kline-ma-list {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.ma-item { font-weight: 600; }
.ma5 { color: #d97706; }
.ma10 { color: #2563eb; }
.ma20 { color: #9333ea; }
.ma-item.benchmark {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: #0f766e;
}
.ma-item.benchmark .up { color: #e34d3c; }
.ma-item.benchmark .down { color: #199868; }
.ma-item.benchmark .neutral { color: #657287; }
.benchmark-dash {
  display: inline-block;
  width: 12px;
  height: 0;
  border-top: 2px dashed #0d9488;
}
.kline-corr-badge {
  padding: 1px 6px;
  border-radius: 4px;
  background: #f1f5f9;
  color: #475569;
  font-weight: 600;
}
.kline-corr-badge.is-positive { background: #ecfdf5; color: #047857; }
.kline-corr-badge.is-negative { background: #fef2f2; color: #b91c1c; }
.kline-val.benchmark { color: #0f766e; }
.kline-adjust-tag {
  color: #8290a3;
  font-size: 11px;
}
.kline-canvas-host {
  width: 100%;
  touch-action: pan-y;
}
.kline-tooltip {
  position: absolute;
  z-index: 6;
  pointer-events: none;
  padding: 7px 10px;
  border-radius: 6px;
  border: 1px solid #dbe2ec;
  background: rgba(255, 255, 255, 0.96);
  box-shadow: 0 4px 14px rgba(24, 34, 48, 0.14);
  font-size: 11px;
  line-height: 1.45;
  white-space: nowrap;
}
.kline-tooltip-date {
  font-weight: 600;
  color: #334155;
  margin-bottom: 4px;
  font-variant-numeric: tabular-nums;
}
.kline-tooltip-grid {
  display: grid;
  grid-template-columns: auto auto auto auto;
  column-gap: 8px;
  row-gap: 2px;
  font-variant-numeric: tabular-nums;
}
.kline-label { color: #64748b; }
.kline-val { font-weight: 600; color: #182230; text-align: right; }
.kline-val.up { color: #e34d3c; }
.kline-val.down { color: #199868; }
.kline-val.neutral { color: #657287; }
.kline-empty {
  min-height: 200px;
  display: grid;
  place-items: center;
  color: #8290a3;
  font-size: 13px;
}
@media (max-width: 768px) {
  .kline-adjust-tag { display: none; }
  .kline-empty { min-height: 160px; font-size: 12px; }
}
</style>
