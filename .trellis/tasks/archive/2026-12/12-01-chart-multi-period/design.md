# 技术设计：股价图多周期切换与分层持久化缓存

## 1. 架构与边界

延续项目既有原则：**行情图表数据属于只读派生展示数据，任何上游拉取或缓存异常均不得阻塞或改写账务事实**。

整体分层如下：
- **数据库层（SQLite）**：新增派生缓存表 `security_chart_cache`（[backend/app/models/ledger.py](file:///media/wing/Bt/WingProjs/wing-trade/backend/app/models/ledger.py)），由启动期 `prepare_database_schema(engine)` 自动建表（仅 `CREATE TABLE IF NOT EXISTS`，不破坏已有 `ledger.db` 数据）。
- **行情采集层**：新增 [backend/app/market_data/chart.py](file:///media/wing/Bt/WingProjs/wing-trade/backend/app/market_data/chart.py)，封装 `ChartDataProvider`（5日分时 + 日/周/月/季前复权 K 线多源拉取与回退）和 `ChartDataService`（进程内存 + SQLite 持久化双层缓存、单飞防重与失败降级）。
- **API 路由层**：在 [backend/app/api/v1/market.py](file:///media/wing/Bt/WingProjs/wing-trade/backend/app/api/v1/market.py) 新增 `GET /api/v1/securities/{security_id}/chart?period=5d|day|week|month|quarter`；保留既有 `GET /api/v1/securities/{security_id}/intraday` 完全向后兼容（`分时` 与场外基金继续走 `/intraday`）。
- **前端渲染层**：
  - 引入专业轻量级金融图表库 **`lightweight-charts`**（TradingView 出品，约 45KB gzip，零额外依赖、原生 TypeScript、Canvas 高清渲染、自带缩放/平移/移动端手势）。
  - 新增 K 线组件 [KlineChart.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/components/KlineChart.vue)，封装 `lightweight-charts` 实例生命周期（`ResizeObserver` 自适应宽、红涨绿跌 `CandlestickSeries`、底部 `HistogramSeries` 成交量副图、`LineSeries` MA5/10/20 与自定义中文十字准星悬浮卡片）。
  - 扩展 [IntradayChart.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/components/IntradayChart.vue) 支持 `5日` 分时（保持既有分时 0% 基准线、右侧涨跌幅刻度与场外基金净值零回归，新增日界分割线与 `MM-DD HH:mm` 悬浮时间）。
  - 新增纯函数工具 [frontend/src/utils/kline.ts](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/utils/kline.ts) 处理 MA 计算与 SSE 实时报价合并到末根 K 线。
  - 更新 [SecurityDetailPanel.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/components/SecurityDetailPanel.vue) 接入 6 个周期 Tab、按需加载、请求代次防串台与移动端紧凑适配。

## 2. 接口与数据契约

### 2.1 新增接口：`GET /api/v1/securities/{security_id}/chart`

Query 参数：
- `period`: `Literal["5d", "day", "week", "month", "quarter"]`（必填）

响应结构（camelCase，所有价格/涨跌幅均为 `Decimal` 字符串，成交量为整数字符串或整数）：

1. **`period=5d`**（返回分时结构，与 `IntradayRead` 同构，便于复用 `IntradayChart.vue`）：
```json
{
  "symbol": "SH:600519",
  "currency": "CNY",
  "period": "5d",
  "seriesKind": "five_day",
  "tradingDate": "2026-12-01",
  "prevClose": "1480.000000",
  "points": [
    { "time": "2026-11-25T09:31:00+08:00", "price": "1482.500000", "tradingDate": "2026-11-25" }
  ],
  "bars": [],
  "provider": "eastmoney-5d",
  "fetchedAt": "2026-12-01T13:45:00+08:00",
  "isStale": false,
  "error": null
}
```

2. **`period=day|week|month|quarter`**（返回 K 线结构）：
```json
{
  "symbol": "SH:600519",
  "currency": "CNY",
  "period": "day",
  "seriesKind": "kline",
  "adjust": "qfq",
  "asOfDate": "2026-12-01",
  "points": [],
  "bars": [
    {
      "date": "2026-12-01",
      "open": "1490.000000",
      "high": "1512.000000",
      "low": "1485.000000",
      "close": "1508.500000",
      "volume": "2345600",
      "prevClose": "1488.000000",
      "changePct": "1.38",
      "amplitudePct": "1.81"
    }
  ],
  "provider": "longbridge-kline",
  "fetchedAt": "2026-12-01T13:45:00+08:00",
  "isStale": false,
  "error": null
}
```

校验与边界：
- 场外基金（`OF`）请求 `/chart` 返回 `seriesKind: "kline"`（或 `"five_day"`）空列表与明确提示，前端对 `OF` 不展示这 6 个股票周期 Tab，避免误请求。
- 所有 `Decimal` 解析拒绝 `NaN`/`Infinity`/非正数价格；过滤 `high < low` 或无效日期行。

### 2.2 上游数据源路由与回退策略

| 周期 | 目标根数 | 主源（长桥启用时） | 主源/备源（A股 SH/SZ/BJ） | 主源/备源（美股 US） |
|---|---|---|---|---|
| `5d` | 近 5 交易日分钟点 | 东财 `trends2/get?ndays=5`（长桥无 5 日分时接口） | 东财 `trends2/get?ndays=5&iscr=0` | 东财 `trends2/get?ndays=5&iscr=1` |
| `day` | 120 根（前复权） | 长桥 `Period.Day` (`ForwardAdjust`) | 东财 `kline/get?klt=101&fqt=1&lmt=120` | 腾讯 `usfqkline/get` (`day,qfq`) → 东财 `klt=101&fqt=1` |
| `week` | 80 根（前复权） | 长桥 `Period.Week` (`ForwardAdjust`) | 东财 `kline/get?klt=102&fqt=1&lmt=80` | 腾讯 `usfqkline/get` (`week,qfq`) → 东财 `klt=102&fqt=1` |
| `month` | 60 根（前复权） | 长桥 `Period.Month` (`ForwardAdjust`) | 东财 `kline/get?klt=103&fqt=1&lmt=60` | 腾讯 `usfqkline/get` (`month,qfq`) → 东财 `klt=103&fqt=1` |
| `quarter` | 32 根（前复权） | 长桥 `Period.Quarter`（若 SDK 不支持则按 `Month` 聚合） | 东财 `kline/get?klt=104&fqt=1&lmt=32` | 东财 `klt=104&fqt=1` → 腾讯 `month` 聚合季 K |

注：
- **季 K 聚合兜底**（纯确定性规则）：按 `(year, (month - 1) // 3 + 1)` 分组，取该季首月 `open`、全季最大 `high`、全季最小 `low`、末月 `close`、全季 `sum(volume)`，日期记为该季末月 K 线日期。
- 长桥 `LongbridgeQuoteProvider` 扩展通用方法 `get_candlesticks(symbol, *, period, count)`（`get_daily_candlesticks` 直接复用之，保持完全兼容）。

## 3. 分层缓存与 SQLite 持久化设计

### 3.1 数据库表：`security_chart_cache`

```python
class SecurityChartCache(Base):
    """证券历史 K 线持久化缓存表（日/周/月/季前复权），用于跨重启复用与离线降级。"""

    __tablename__ = "security_chart_cache"
    __table_args__ = (
        UniqueConstraint("security_id", "period", "adjust", name="uq_security_chart_cache_key"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    security_id: Mapped[str] = mapped_column(
        ForeignKey("securities.id", ondelete="CASCADE"), nullable=False
    )
    period: Mapped[str] = mapped_column(String(16), nullable=False)       # day | week | month | quarter
    adjust: Mapped[str] = mapped_column(String(16), nullable=False, default="qfq")
    as_of_date: Mapped[str] = mapped_column(String(10), nullable=False)   # 末根 K 线日期 YYYY-MM-DD
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)       # 紧凑 JSON 数组（bars）
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
```

### 3.2 新鲜度与刷新策略

| 周期 | 缓存层级 | 交易时段 TTL | 休市命中条件 | 上游失败行为 |
|---|---|---|---|---|
| `intraday`（分时） | 内存 LRU | 2.5s（SSE 在线时零轮询） | 当日同日缓存 | 返回旧缓存 + `isStale=true` |
| `5d`（5日分时） | 内存 LRU（上限 64） | 60s | 缓存已覆盖最新已收盘交易日（或上次尝试在冷却期内） | 返回旧缓存 + `isStale=true` |
| `day`（日K） | 内存 LRU + SQLite | 60s | 休市且 `as_of_date >= expected_closed_date` → **零上游请求** | 返回 SQLite 持久化缓存 + `isStale=true` |
| `week` / `month` / `quarter` | 内存 LRU + SQLite | 300s（5 分钟） | 休市且 `as_of_date >= expected_closed_date` → **零上游请求** | 返回 SQLite 持久化缓存 + `isStale=true` |

并发与防护：
- 进程内按 `(canonical, period)` 使用 `asyncio.Lock`（或分键单飞锁）避免同一证券同周期并发穿透上游。
- 失败冷却：同一 `(canonical, period)` 失败后 30 秒内不重复打上游，直接返回过期缓存（如有）或错误说明。
- `QUOTE_PROVIDER=mock` 时不发起公网请求。

## 4. 前端渲染与交互设计

### 4.1 `KlineChart.vue`（基于 `lightweight-charts`）
- 容器与自适应：使用 `ResizeObserver` 监听外层容器宽度并调用 `chart.applyOptions({ width })`，桌面端高度约 `300px`、移动端约 `240px`，组件卸载时调用 `chart.remove()` 释放 Canvas 与监听。
- 图层与配色：
  - 主图：`CandlestickSeries`，红涨绿跌配色（`upColor / borderUpColor / wickUpColor` 使用全局涨红，`downColor / borderDownColor / wickDownColor` 使用全局跌绿），右侧价格轴 `scaleMargins: { top: 0.08, bottom: 0.28 }` 为底部成交量留出清晰区间。
  - 均线：三条 `LineSeries` 绘制 **MA5 / MA10 / MA20**（关闭右侧价格标签与十字准星圆点干扰），顶部单行图例随 `subscribeCrosshairMove` 实时联动显示当前 K 线或末根 K 线 MA 值。
  - 成交量副图：`HistogramSeries` 挂独立隐藏价格轴（`priceScaleId: 'volume'`，`scaleMargins: { top: 0.78, bottom: 0 }`），柱色与对应 K 线红涨绿跌一致。
- 交互与悬浮详情：
  - 内置鼠标滚轮缩放、左右拖拽平移、移动端触摸缩放与平移；切换周期或标的时自动 `timeScale().fitContent()`。
  - 监听 `chart.subscribeCrosshairMove` 按日期反查后端原始精确 `ChartBar`，在图内渲染防溢出中文悬浮详情卡（日期、开、高、低、收、涨跌幅、振幅、成交量），确保展示精度与后端 `Decimal` 字符串一致。

### 4.2 SSE 实时报价合入末根 K 线（`utils/kline.ts`）
- 纯函数 `mergeQuoteIntoKlineBars(bars, quote, period)`：
  - 仅当 `bars.length > 0`、`quote` 有效且 `quote.lastPrice > 0`、`!quote.isStale` 时生效。
  - 若 `quote.sourceTime` 所属交易日等于末根 K 线 `date`（或周/月/季 K 线处于同一周/月/季），用 `lastPrice` 更新末根的 `close`，并同步扩展 `high = max(high, lastPrice)`、`low = min(low, lastPrice)`，重算 `changePct` 与 `amplitudePct`。
  - 不修改 `open` 与 `volume`，不修改历史已收盘 K 线。

### 4.3 `IntradayChart.vue` 的 `5日` 分时扩展
- 当 `data.seriesKind === 'five_day'` 时：
  - 横坐标改为按数据点序号均匀分布（避免隔夜和周末非交易时段拉出巨大空白断层，与同花顺 5 日分时一致！）。
  - 在相邻两点 `tradingDate` 变化处绘制竖直虚线分割线，并在每个交易日区间中点展示 `MM-DD` 日期标签。
  - 悬浮提示时间展示 `MM-DD HH:mm`。
  - 0% 基准价优先使用接口返回的 `prevClose`（首日前收盘价），缺失时回退首点价格。

## 5. 兼容性与回滚策略

- **向后兼容**：既有 `GET /api/v1/securities/{id}/intraday` 路径与返回字段完全不变；所有既有单测与 E2E 零破坏。
- **数据库安全**：仅新增 `security_chart_cache` 表，不修改任何账务表；回滚时只需移除新路由/前端 Tab，多余缓存表不影响任何业务读写。
- **性能与风险点**：
  - 东财 `trends2/get?ndays=5` 单次约 1200 条记录（~120KB），远低于 2MB 响应上限；SVG 折线仅生成一个 `<polyline>` 路径，渲染流畅。
  - 长桥 SDK 枚举 `Period.Quarter` 需做 `getattr` 兼容判断，若运行环境 SDK 版本缺失则自动退化为拉取 `Period.Month` 并在后端聚合为季 K。
