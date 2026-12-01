# 股价图多周期切换（分时 / 5日 / 日K / 周K / 月K / 季K）

## 目标与用户价值

在个股详情页（桌面端独立页、首页右侧内嵌详情与移动端详情页）的股价图区域，提供类似同花顺的多周期视图切换（`分时`、`5日`、`日K`、`周K`、`月K`、`季K`），并通过分层缓存与历史 K 线 SQLite 持久化避免重复拉取上游、降低限流与延迟风险，让用户无需切换外部行情软件即可连贯查看分时细节与多周期波段走势。

## 背景与既有基线

- **前端宿主与图表**：[SecurityDetailPanel.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/components/SecurityDetailPanel.vue) 在桌面端和移动端渲染股价图卡片；[IntradayChart.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/components/IntradayChart.vue) 为零第三方图表库依赖的纯 SVG 折线图，已支持全绘图区指针吸附、十字准星、0% 基准线与边界防溢出悬浮提示。
- **后端接口与行情通路**：
  - [market.py](file:///media/wing/Bt/WingProjs/wing-trade/backend/app/api/v1/market.py) 提供 `GET /api/v1/securities/{security_id}/intraday?series=auto|nav`。
  - [security_info.py](file:///media/wing/Bt/WingProjs/wing-trade/backend/app/market_data/security_info.py) 已接入长桥当日分时、东财 `trends2/get`、腾讯分时及东财场外基金历史净值，并由 `IntradayService` 提供内存 LRU 缓存。
  - [amplitude.py](file:///media/wing/Bt/WingProjs/wing-trade/backend/app/market_data/amplitude.py) 与 [longbridge_adapter.py](file:///media/wing/Bt/WingProjs/wing-trade/backend/app/market_data/longbridge_adapter.py) 已接入长桥 `candlesticks()`、东财 `kline/get` 与腾讯美股前复权 K 线，并已有 SQLite 派生缓存表 `security_daily_metrics`（[ledger.py](file:///media/wing/Bt/WingProjs/wing-trade/backend/app/models/ledger.py)）。
- **市场范围**：A 股（`SH`/`SZ`/`BJ`）、美股（`US`）与场外基金（`OF`）。

## 功能需求

### R1. 同花顺风格多周期 Tab 切换（股票 / ETF / 指数）
- 非场外基金证券的股价图标题栏（桌面端与移动端）提供 6 个周期 Tab：`分时`、`5日`、`日K`、`周K`、`月K`、`季K`，默认选中 `分时`。
- 切换周期时使用请求代次防竞态：丢弃迟到响应，切换证券时重置或按当前选中周期安全拉取（绝不把旧证券的图表数据写入新证券）。
- `分时` 完整保留现有行为：SSE 实时推送合并（`mergeQuoteIntoIntraday`）与离线 3 秒轮询降级。
- `5日` / `日K` / `周K` / `月K` / `季K` 不启动 3 秒高频轮询，避免无谓消耗上游配额；在 `日K` / `周K` / `月K` / `季K` 下，若 SSE `liveQuote` 推送更新且为当日有效价格，前端实时更新最后一根 K 线的收盘价、最高价与最低价（纯展示派生，不写库）。

### R2. 5日分时折线图
- 展示近 5 个交易日（含当日）的连续分钟级走势折线图。
- 复用现有纯 SVG 折线图交互体验（全绘图区指针吸附、十字准星、0% 基准线优先取首日昨收价、悬浮提示含 `MM-DD HH:mm` / 价格 / 相对基准涨跌幅），并在交易日切换处绘制纵向日期分割虚线与日期标签。

### R3. 日K / 周K / 月K / 季K 蜡烛图
- 采用**前复权** OHLC K 线数据，支持 A 股（`SH`/`SZ`/`BJ`）与美股（`US`）。
- 引入专业金融图表组件 **`lightweight-charts`（TradingView Lightweight Charts）** 渲染 K 线图：
  - 红涨绿跌实体蜡烛 + 上下影线，支持桌面端滚轮缩放/拖拽平移及移动端手势缩放。
  - 叠加均线 **MA5 / MA10 / MA20**（纯前端基于 K 线收盘价计算，顶部图例随当前十字准星联动显示数值）。
  - 底部成交量柱状副图（红涨绿跌与对应 K 线同步）。
  - 十字准星联动中文悬浮信息卡片（防溢出），展示：日期、开盘价、最高价、最低价、收盘价、涨跌幅（相对前一根收盘价）、振幅与成交量。
  - 桌面端与移动端（360px~430px 视口）均自适应容器宽度且零横向溢出。

### R4. 分层缓存与历史 K 线持久化
- **当日 `分时`**：保持现有进程内存 LRU 缓存（2.5 秒节流 + SSE 增量合并），不落盘。
- **`5日` 分时**：进程内存 LRU 缓存（交易时段 60 秒 TTL；休市且已覆盖最新已收盘交易日时复用缓存，不重复请求上游），失败时保留旧缓存并标 `isStale: true`。
- **`日K` / `周K` / `月K` / `季K`**：**内存 + SQLite 双层持久化缓存**（新建只读派生缓存表 `security_chart_cache`，绝不改动或清空已有账务表与历史数据）：
  - 以 `(security_id, period, adjust)` 为唯一键持久化已拉取的 K 线序列、`as_of_date`、`fetched_at`、`provider`。
  - **休市零上游请求**：缓存 `as_of_date` 已覆盖对应市场最近已收盘交易日且当前休市时，直接命中 SQLite 返回，服务重启后依然生效。
  - **交易时段节流刷新**：交易时段按周期 TTL（日K 60 秒，周/月/季K 5 分钟）节流刷新，刷新成功覆盖更新持久化缓存。
  - **上游失败降级**：上游超时或报错时，若有持久化缓存则原样返回并标注 `isStale: true` 与错误说明；无缓存时返回空序列，严禁伪造 K 线数据。
- `QUOTE_PROVIDER=mock` 模式下严禁访问公网，返回确定性空态或由测试注入的模拟数据。

### R5. 场外基金（OF）兼容处理
- 场外基金无 OHLC 与盘中 K 线，不强行伪造蜡烛图。
- 保留现有的「盘中估算 / 历史净值」切换逻辑；未绑定代理标的时仍展示近期官方单位净值折线图，不受股票多周期 Tab 干扰。

## 非目标（Out of Scope）

- 不实现 MACD、KDJ、RSI、BOLL、画线工具、复权方式切换器或图上直接下单。
- 不实现跨多页无限拖拽历史加载（首期展示同花顺默认舒适可视窗口：日K 最近 120 根、周K 80 根、月K 60 根、季K 32 根，窗口内支持自由缩放与平移）。
- 不修改现有 `ledger.db` 账务表结构或清空任何本地数据。

## 验收标准（Acceptance Criteria）

1. **Tab 切换与默认行为**：打开任一 A 股或美股详情页（独立页、首页右栏内嵌、移动端），默认显示 `分时` 且保留既有实时推送/3秒轮询与悬停体验；点击 `5日`、`日K`、`周K`、`月K`、`季K` 可平滑切换，快切 Tab 或切换证券无数据串台。
2. **5日分时**：正确渲染跨多日分钟折线、日界分割线与日期横轴标签，悬停显示 `MM-DD HH:mm`、价格与涨跌幅。
3. **K 线渲染与交互**：`日K / 周K / 月K / 季K` 正确绘制红涨绿跌前复权蜡烛图、MA5/MA10/MA20 均线与底部成交量副图；悬停任意位置自动吸附最近 K 线并显示完整 OHLC、涨跌幅、振幅、成交量与对应 MA 数值；SSE 实时报价到来时平滑更新末根 K 线。
4. **缓存与持久化生效**：
   - 休市期间二次请求或服务重启后请求同一只标的的日/周/月/季 K 线，直接命中 SQLite `security_chart_cache`，上游请求次数为 0。
   - 交易时段在 TTL 内重复切 Tab 不触发上游请求；上游异常时回退持久化缓存并展示过期提示，不报错白屏。
5. **场外基金无回归**：场外基金详情页保持「盘中估算 / 历史净值」与 4 位净值展示不变，不显示无效的股票 K 线 Tab。
6. **移动端与质量门禁**：移动端 390×844 视口展开图表并切换全部 Tab 时零横向溢出（`scrollWidth <= innerWidth`）；后端单元/集成测试与前端 `vue-tsc --noEmit && vite build` 及 Playwright E2E 全部通过。
