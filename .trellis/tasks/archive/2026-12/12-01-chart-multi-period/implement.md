# 实施计划：股价图多周期切换（分时 / 5日 / 日K / 周K / 月K / 季K）

## 实施清单（按顺序执行）

1. **数据库模型与迁移检查**
   - 在 [backend/app/models/ledger.py](file:///media/wing/Bt/WingProjs/wing-trade/backend/app/models/ledger.py) 新增 `SecurityChartCache` ORM 模型（`security_chart_cache` 表），并在 [backend/app/models/__init__.py](file:///media/wing/Bt/WingProjs/wing-trade/backend/app/models/__init__.py) 导出，确认 `prepare_database_schema()` 自动创建新表且不影响现有 `ledger.db` 数据。

2. **长桥适配器多周期 K 线扩展**
   - 在 [backend/app/market_data/longbridge_adapter.py](file:///media/wing/Bt/WingProjs/wing-trade/backend/app/market_data/longbridge_adapter.py) 新增通用 `get_candlesticks(symbol, *, period, count)`（支持 `day`/`week`/`month`/`quarter` 前复权），让 `get_daily_candlesticks` 复用该方法。

3. **多周期行情拉取与持久化缓存服务**
   - 新建 [backend/app/market_data/chart.py](file:///media/wing/Bt/WingProjs/wing-trade/backend/app/market_data/chart.py)：
     - 实现 `ChartBar`、`ChartSnapshot` 数据结构与季 K 聚合工具。
     - 实现 `ChartDataProvider`：5日分时（东财 `ndays=5`）、A 股/美股日/周/月/季 K 线（长桥主源 + 东财/腾讯备源）。
     - 实现 `ChartDataService`：5日内存 LRU 缓存、K 线内存 + SQLite `security_chart_cache` 双层持久化缓存、休市零请求判定、交易时段 TTL 节流、单飞锁与失败降级。
   - 在 [backend/app/api/v1/market.py](file:///media/wing/Bt/WingProjs/wing-trade/backend/app/api/v1/market.py) 注册 `GET /api/v1/securities/{security_id}/chart` 并接入长桥配置绑定（遵循 `QUOTE_PROVIDER=mock` 不访问公网）。

4. **后端单元测试与集成测试**
   - 新增 `backend/tests/unit/test_chart_data.py`：覆盖 5日分时解析、日/周/月/季 K 线多源解析与回退、月 K 聚合季 K、SQLite 持久化命中（休市零上游请求、重启复用）、交易时段 TTL 节流、上游失败降级过期缓存与无效数据过滤。
   - 新增 `backend/tests/integration/test_chart_api.py`：覆盖 `GET /api/v1/securities/{id}/chart` 鉴权、参数校验、多周期响应格式与 SQLite 持久化端到端验证。

5. **前端依赖、类型、API 与纯函数工具**
   - 在 `frontend/` 安装专业金融图表依赖 `lightweight-charts`。
   - 更新 [frontend/src/api/types.ts](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/api/types.ts) 与 [frontend/src/api/client.ts](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/api/client.ts)，新增 `ChartPeriod`、`ChartBar`、`SecurityChartRead` 与 `api.securityChart(securityId, period)`。
   - 新建 [frontend/src/utils/kline.ts](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/utils/kline.ts)：实现 MA5/MA10/MA20 计算、成交量格式化与 `mergeQuoteIntoKlineBars`（SSE 实时价更新末根 K 线）。

6. **前端图表组件与详情面板集成**
   - 扩展 [frontend/src/components/IntradayChart.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/components/IntradayChart.vue)：支持 `five_day` 均匀序号横轴、日界虚线分割与 `MM-DD HH:mm` 悬浮提示。
   - 新建 [frontend/src/components/KlineChart.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/components/KlineChart.vue)：基于 `lightweight-charts` 渲染红涨绿跌蜡烛图 + MA5/10/20 + 成交量副图 + 缩放/拖拽 + 中文悬浮卡片与 `ResizeObserver` 自适应。
   - 更新 [frontend/src/components/SecurityDetailPanel.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/components/SecurityDetailPanel.vue)：桌面端与移动端接入 `分时 | 5日 | 日K | 周K | 月K | 季K` 切换、代次防竞态、场外基金保持原样、K 线态下暂停 3s 轮询并复用 SSE 实时更新末根。

7. **前端测试、类型校验与构建验证**
   - 新增 `frontend/e2e/kline.unit.spec.ts`（MA 计算与 SSE 末根合并单测）及 `frontend/e2e/chart_multi_period.spec.ts`（mocked E2E 覆盖桌面端与移动端 6 周期切换、5日分时、K 线悬停、切换证券防串台及移动端零横向溢出）。

## 验证命令

```bash
# 后端测试
cd backend && uv run pytest tests/unit/test_chart_data.py tests/integration/test_chart_api.py
cd backend && uv run pytest

# 前端类型检查、构建与 E2E
cd frontend && npm run build
cd frontend && npx playwright test e2e/kline.unit.spec.ts e2e/chart_multi_period.spec.ts
```

## 风险文件与回滚点

- [backend/app/models/ledger.py](file:///media/wing/Bt/WingProjs/wing-trade/backend/app/models/ledger.py)：只追加 `SecurityChartCache`，绝不改动已有表列与迁移逻辑。
- [backend/app/api/v1/market.py](file:///media/wing/Bt/WingProjs/wing-trade/backend/app/api/v1/market.py)：保持 `/intraday` 路径签名与行为 100% 不变。
- [frontend/src/components/SecurityDetailPanel.vue](file:///media/wing/Bt/WingProjs/wing-trade/frontend/src/components/SecurityDetailPanel.vue)：注意轮询定时器生命周期与请求代次，防止切周期或切股票引发竞态或残留轮询。
