# 技术设计文档：A股图表叠加沪深300指数对比线

## 1. 架构总览与模块边界

本特性遵循项目「行情仅作只读派生展示、绝不污染账务与公共证券主表」原则，采用**独立基准行情接口 + 前端按周期缓存 + 双图表按视图特性独立叠加**的架构：

```mermaid
flowchart LR
    subgraph Backend["后端（只读基准通道）"]
        API["api/v1/market.py\n/market/benchmark/intraday\n/market/benchmark/chart"]
        IS["IntradayService\n(内存缓存 2.5s)"]
        CS["ChartDataService\n(内存 LRU 缓存)"]
        SIP["SecurityInfoProvider\n(跳过长桥 -> 东财/腾讯)"]
        CDP["ChartDataProvider\n(跳过长桥 -> 东财)"]
        API --> IS --> SIP
        API --> CS --> CDP
    end

    subgraph Frontend["前端（详情图表层）"]
        PREF["stores/preferences.ts\nshowBenchmarkOverlay (默认 true)"]
        CACHE["utils/benchmarkCache.ts\n前端分时/K线基准缓存"]
        UTIL["utils/benchmark.ts\n周期对齐 & 皮尔逊相关系数 r"]
        PANEL["SecurityDetailPanel.vue\nA股判定 / 开关 / 并发加载 / 定时刷新"]
        INTRA["IntradayChart.vue\nSVG 同涨跌幅轴叠加"]
        KLINE["KlineChart.vue\nLightweight Charts 独立隐藏轴叠加"]
        API --> CACHE --> PANEL
        PREF --> PANEL
        PANEL --> INTRA
        PANEL --> KLINE
        UTIL --> INTRA
        UTIL --> KLINE
    end
```

### 关键边界约束
1. **零数据库变更**：不新增表、不改动 `securities` 或 `security_chart_cache`，基准数据仅走后端内存缓存（全站仅 `SH:000300` × 1 份分时 + 4 份 K 线，内存占用可忽略）。
2. **长桥通道完全隔离**：基准指数跳过 `longbridge` 通道，直走东财（分时回退腾讯），规避长桥对 A 股指数权限限制及异常触发 `self._ctx = None` 重建连接的风险。
3. **前端解耦缓存**：独立接口使前端在左侧快速切换多只 A 股时直接命中前端缓存，零冗余网络请求。

---

## 2. 后端接口与服务契约

### 2.1 基准白名单
在 `backend/app/api/v1/market.py` 定义白名单常量：
```python
_SUPPORTED_BENCHMARK_SYMBOLS = frozenset({"SH:000300"})
```
请求传入非白名单 `symbol` 时通过 `ValidationError` / FastAPI 校验返回 `422`。

### 2.2 新增只读接口

1. **`GET /api/v1/market/benchmark/intraday`**
   - 查询参数：`symbol: str = Query(default="SH:000300")`
   - 鉴权：`Depends(get_current_user)`
   - 响应结构（与 `IntradayRead` 保持同构，便于前端类型复用）：
     ```json
     {
       "symbol": "SH:000300",
       "name": "沪深300",
       "currency": "CNY",
       "tradingDate": "2026-12-03",
       "seriesKind": "intraday",
       "points": [{ "time": "2026-12-03T09:30:00+08:00", "price": "3920.150000" }],
       "quote": {
         "symbol": "SH:000300",
         "market": "SH",
         "currency": "CNY",
         "lastPrice": "3935.420000",
         "prevClose": "3902.100000",
         "changePct": "0.853900",
         "sourceTime": "2026-12-03T14:59:00+08:00",
         "fetchedAt": "2026-12-03T14:59:05+08:00",
         "provider": "eastmoney-intraday",
         "isStale": false,
         "marketSession": "regular"
       },
       "provider": "eastmoney-intraday",
       "fetchedAt": "2026-12-03T14:59:05+08:00",
       "isStale": false,
       "error": null
     }
     ```
   - `mock` 模式：当 `settings.quote_provider == "mock"` 时不访问公网，直接返回 `points: []`、`quote: null`、`provider: "mock"`、`isStale: true`、`error: "当前为模拟行情模式，暂无基准指数数据"`。

2. **`GET /api/v1/market/benchmark/chart`**
   - 查询参数：`symbol: str = Query(default="SH:000300")`、`period: ChartPeriod = Query(...)`（`day | week | month | quarter`）
   - 鉴权：`Depends(get_current_user)`
   - 响应结构（与 `SecurityChartRead` 保持同构，附带 `name: "沪深300"`）。

### 2.3 后端服务层改动

1. **`backend/app/market_data/security_info.py`**
   - `SecurityInfoProvider.intraday(self, symbol: str, *, allow_longbridge: bool = True) -> IntradaySnapshot`：增加 `allow_longbridge` 可选参数（默认 `True` 保持既有调用完全兼容）；当 `allow_longbridge=False` 时跳过 `_intraday_longbridge`，直接走东财分时并在网络异常时回退腾讯分时 `_cn_intraday_tencent`。
   - `IntradayService.read(self, symbol: str, *, allow_longbridge: bool = True) -> IntradaySnapshot`：透传 `allow_longbridge` 至 `provider.intraday`，并复用现有 `_cache` 与单飞锁。
   - 当 `IntradayService` 在 `settings.quote_provider == "mock"` 场景下被基准接口调用时，由路由层提前拦截返回 mock 空态（不污染缓存、不访问公网）。

2. **`backend/app/market_data/chart.py`**
   - `ChartDataProvider.fetch_kline(self, symbol: str, period: ChartPeriod, *, allow_longbridge: bool = True) -> ChartSnapshot`：增加 `allow_longbridge` 参数，基准指数设为 `False` 直接走东财 `kline/get`。
   - `ChartDataService.read_symbol(self, canonical_symbol_str: str, period: ChartPeriod, *, allow_longbridge: bool = True) -> ChartSnapshot`：
     - 新增不依赖 `Session` 与 `Security` ORM 对象的读取方法；
     - 复用 `_lock_for((canonical, period))`、`_memory` LRU 缓存、`_is_kline_fresh`（休市覆盖最新收盘日零上游请求，盘中按日K 60s / 周月季K 5min TTL）、`network_enabled`（`mock` 模式禁网）与 `_failed_at` 30s 失败冷却；
     - 不读写 `security_chart_cache` 表，避免外键约束与写入虚拟证券。

---

## 3. 前端算法与视觉设计

### 3.1 纯函数工具模块 `frontend/src/utils/benchmark.ts`

集中承载所有可单测的对齐与统计计算，严禁在 Vue 模板中散落计算：

1. **A 股基准适用判定 `supportsAshareBenchmark(target)`**：
   - `market` 属于 `SH | SZ | BJ`（忽略大小写），且规范代码不等于 `SH:000300`。
   - `OF` 与 `US` 均返回 `false`。

2. **K 线周期桶键 `toPeriodBucketKey(dateStr: string, period: RemoteChartPeriod): string`**：
   - `day`：`YYYY-MM-DD`
   - `week`：该日期所在自然周周一的 `YYYY-MM-DD`（与 `utils/kline.ts` 一致，基于 UTC 日历避免时区漂移）
   - `month`：`YYYY-MM`
   - `quarter`：`YYYY-Q{1..4}`

3. **K 线主从对齐 `alignBenchmarkBars(stockBars: ChartBar[], benchmarkBars: ChartBar[], period: RemoteChartPeriod)`**：
   - 先将 `benchmarkBars` 按 `toPeriodBucketKey(bar.date, period)` 建立映射（同桶取最后一条）；
   - 遍历 `stockBars`，仅在同桶命中时产出对齐项：
     ```ts
     export interface AlignedBenchmarkBar {
       time: string           // 严格使用个股 bar.date，避免破坏横轴与停牌断层
       benchmarkDate: string  // 指数原始日期
       close: number          // 指数收盘点位（用于 LineSeries 绘图）
       rawClose: string       // 指数收盘字符串（用于格式化）
       changePct: number | null      // 指数该周期涨跌幅 %
       rawChangePct: string | null
       excessPct: string | null      // 个股涨跌幅 - 指数涨跌幅（保留 2 位小数）
     }
     ```
   - 同时返回 `byStockDate: Map<string, AlignedBenchmarkBar>` 供图例与悬浮 Tooltip `O(1)` 查询。

4. **皮尔逊相关系数 `calculatePearsonCorrelation(xs: number[], ys: number[], minSamples = 5): number | null`**：
   - 仅采用有限数值配对；样本数 `< minSamples` 返回 `null`；
   - 计算均值与离差平方和，若任一序列方差为 0（例如全停牌或全平盘，分母 `<= 1e-12`）返回 `null`；
   - 结果钳位至 `[-1, 1]`，避免浮点误差出现 `1.0000001`。
   - **K 线相关性口径**：使用已对齐区间内每根 K 线的**周期涨跌幅 `changePct`**（个股 `bar.changePct` 与沪深300 `aligned.changePct`）配对计算；若 `changePct` 缺失则按相邻收盘价计算 `(c[i] - c[i-1]) / c[i-1] * 100`。
   - **分时相关性口径**：按分钟桶对齐个股与沪深300分时点，计算相邻对齐分钟间的**分钟收益率**配对，样本数 `>= 10` 时返回日内相关性 `r`。
   - 提供语义化辅助 `formatCorrelationLabel(r: number | null)`：例如 `+0.78 强正相关` / `+0.45 中度正相关` / `+0.12 弱相关` / `-0.52 负相关` / `—`。

### 3.2 K 线图叠加设计（`KlineChart.vue`）

- **新增 Props**：
  - `benchmarkBars?: ChartBar[]`
  - `benchmarkLabel?: string`（默认 `'沪深300'`）
  - `showBenchmark?: boolean`（默认 `false`）
- **Series 与独立比例尺配置**：
  - 在 `initChart()` 新增 `benchmarkSeries = chart.addSeries(LineSeries, { ... })`：
    - `priceScaleId: 'benchmark'`
    - `color: '#0284c7'`（与红/绿蜡烛、黄 MA5、蓝 MA10 `#3b82f6`、紫 MA20 区分开；或采用青色 `#0d9488` / 深石板蓝 `#475569` 虚线——建议用 **`#0d9488`（松石青）** + `lineWidth: 2` + `lineStyle: LineStyle.Dashed`，在白底上既清晰又与 `#3b82f6` MA10 零混淆）
    - `priceLineVisible: false`、`lastValueVisible: false`、`crosshairMarkerVisible: true`、`crosshairMarkerRadius: 3`
  - 配置隐藏比例尺：
    ```ts
    chart.priceScale('benchmark').applyOptions({
      visible: false,
      autoScale: true,
      scaleMargins: { top: 0.08, bottom: 0.28 },
    })
    ```
    （`scaleMargins` 与 `rightPriceScale` 完全一致，避免压入底部 `0.78~1.0` 的成交量柱区。）
- **可视区动态相关性**：
  - 订阅 `chart.timeScale().subscribeVisibleLogicalRangeChange(handleVisibleRangeChange)`（组件卸载时 `unsubscribeVisibleLogicalRangeChange` 防止内存泄漏）；
  - 根据当前可视索引范围 `[Math.max(0, Math.floor(from)), Math.min(bars.length - 1, Math.ceil(to))]` 截取对应个股与已对齐沪深300涨跌幅对，实时重算相关系数 `r`；初始尚未触发 range 事件时按全量可视 bars 计算。
- **图例与悬浮卡片**：
  - 顶部 `.kline-legend` 在 `showBenchmark && alignedBenchmark.points.length` 时追加：
    - 虚线色标 + `沪深300 点位 (涨跌幅)` + `相关 r (+0.76 · 强正相关)`（悬停时切为悬停根，否则显示最新根与当前可视区 `r`）。
  - 悬浮 `.kline-tooltip` 在有对应基准点时增加两行：
    - `沪深300`：`3920.15 (+0.85%)`
    - `相对大盘`：`+1.40%`（带红涨绿跌色）。

### 3.3 分时图叠加设计（`IntradayChart.vue`）

- **新增 Props**：
  - `benchmark?: IntradayRead | null`
  - `benchmarkLabel?: string`（默认 `'沪深300'`）
  - `showBenchmark?: boolean`（默认 `false`）
- **坐标系与同涨跌幅轴映射**：
  - 保持现有 SVG `viewBox="0 0 900 260"` 与边距不变。
  - 当存在有效 `stockBasePrice`（个股昨收或首点价）与有效 `benchmarkBasePrice`（沪深300昨收或首点价）时：
    - 将每个个股点表示为相对涨跌幅 `stockPct = (price - stockBasePrice) / stockBasePrice`；
    - 将每个沪深300点表示为相对涨跌幅 `benchPct = (benchPrice - benchBasePrice) / benchBasePrice`；
    - 纵轴统一使用涨跌幅区间 `[minPct, maxPct]`（囊括 `0`、所有个股点 `stockPct`、以及在个股时间跨度内/全部沪深300点 `benchPct`，并保留 `15%` 留白）；
    - 左轴刻度通过 `stockBasePrice * (1 + pct)` 反算回个股价格，右轴直接显示 `pct * 100%`，`0.00%` 基准线严格对应 `pct = 0`。
    - 这样**当未开启叠加或基准无数据时，纵轴计算与原有行为数学上 100% 等价**！
  - 横轴时间映射：以个股时间范围 `[firstStamp, lastStamp]` 为 X 轴基准，过滤超出该时间范围之外过远的沪深300点（或按分钟对齐截取至 `[firstStamp, lastStamp]`），避免早晨开盘前或个股停牌导致比例拉伸。
- **交互与展示**：
  - 沪深300折线使用 `stroke="#0d9488"`、`stroke-width="1.6"`、`stroke-dasharray="5 3"`。
  - 指针吸附个股最近点 `activePoint` 后，在沪深300坐标中二分查找同分钟/最近时间点（差值 `<= 2` 分钟内视为有效匹配），高亮基准空心圆点，并在悬浮 Tooltip 新增沪深300点位、涨跌幅及相对超额涨跌行。
  - 图表上方增加紧凑一行图例（仅在开启叠加且有基准数据时展示）：`— 个股`、`-- 沪深300 3920.15 (+0.85%)`、`日内相关 r=...`。

### 3.4 前端缓存与刷新协同（`utils/benchmarkCache.ts` & `SecurityDetailPanel.vue`）

- **`preferences.ts`**：
  - 新增 `SHOW_BENCHMARK_OVERLAY_STORAGE_KEY = 'wing-trade:showBenchmarkOverlay'`；
  - `showBenchmarkOverlay = ref(readStoredBoolean(..., true))`（**默认开启**）及 `toggleShowBenchmarkOverlay()`。
- **`utils/benchmarkCache.ts`**：
  - 模块级轻缓存（按 `symbol` 缓存分时快照、按 `symbol + period` 缓存 K 线快照，带内存过期时间与单飞 Promise 合并）：
    - 分时前端复用窗口：15 秒（交易时段）；
    - K 线前端复用窗口：日K 60 秒、周/月/季K 5 分钟。
  - 切股时直接命中缓存，避免连点 10 只股票发 10 次沪深300请求；任何失败均被吞掉并返回 `null`（静默降级）。
- **`SecurityDetailPanel.vue`**：
  - 计算 `isAshareBenchmarkEligible`（`supportsAshareBenchmark(security)`）。
  - 桌面端图表标题行（周期按钮旁）与移动端图表控制行（周期 Tab 下方或同排紧凑行）渲染「沪深300」开关（`el-switch` 或紧凑 toggle button，保证移动端 390px 零横向溢出）。
  - 在 `refreshMarket()`（分时）与 `loadPeriodChart()`（K 线）时，若 `isAshareBenchmarkEligible && preferences.showBenchmarkOverlay`，并发加载对应周期的沪深300数据；当用户将开关从关切到开时按需立即触发加载。
  - 盘中 SSE 在线导致分时 3 秒轮询关闭时，开启一个独立的 20 秒轻定时器仅在「当前在分时图 + 页面可见 + 开关开启 + A股标的」时刷新沪深300分时，页面隐藏/切走/卸载立即清理，防止定时泄漏。

---

## 4. 风险、权衡与回滚策略

| 风险点 | 缓解措施 |
| :--- | :--- |
| 长桥环境对 `SH:000300` 返回异常并重置长桥上下文 | 基准调用显式 `allow_longbridge=False`，与长桥完全隔离 |
| 停牌日或周/月/季末日不一致导致 K 线错位或断层 | 严格以个股 `bars` 为主时间轴，通过周期桶归并并映射至个股 `bar.date` |
| 基准数据源短暂抖动影响个股看盘 | 基准加载独立 `try/catch` 静默降级，不阻塞个股请求、不覆盖 `marketError` / `periodChartError` |
| 移动端图表头部按钮过多引起横向溢出 | 移动端采用换行/独立紧凑行展示「叠加沪深300」开关与紧凑图例，E2E 实测 `390x844` 断言 `scrollWidth <= innerWidth` |
| 回滚方式 | 新增接口与工具函数均与既有账务和个股行情解耦；如需回滚只需移除基准路由与前端叠加 props/开关，无数据库回滚成本 |
