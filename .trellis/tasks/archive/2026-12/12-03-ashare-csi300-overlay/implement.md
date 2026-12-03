# 实施计划：A股图表叠加沪深300指数对比线

## 1. 有序实施清单

### 阶段一：后端基准行情通道与接口
- [x] **1.1 分时基准隔离支持**（`backend/app/market_data/security_info.py`）
  - 为 `SecurityInfoProvider.intraday()` 与 `IntradayService.read()` 增加 `allow_longbridge: bool = True` 参数，基准请求直走东财并保留腾讯分时回退。
- [x] **1.2 K 线基准只读缓存通道**（`backend/app/market_data/chart.py`）
  - 为 `ChartDataProvider.fetch_kline()` 增加 `allow_longbridge: bool = True` 参数。
  - 在 `ChartDataService` 新增 `read_symbol(symbol, period, *, allow_longbridge=True)`，复用单飞锁、内存 LRU、休市零请求判定、盘中 TTL 与 30s 失败冷却，不依赖 `Security` 表。
- [x] **1.3 新增基准只读 API**（`backend/app/api/v1/market.py`）
  - 新增 `GET /api/v1/market/benchmark/intraday` 与 `GET /api/v1/market/benchmark/chart`。
  - 增加白名单校验（`SH:000300`，非法返回 422）与 `mock` 模式零公网拦截。
- [x] **1.4 后端自动化测试**
  - 补充单元测试（`backend/tests/unit/test_benchmark_market_data.py`）与集成测试（`backend/tests/integration/test_chart_api.py`）：覆盖白名单 422、跳过长桥走东财/腾讯、内存缓存复用、休市零上游请求及 `mock` 模式零公网请求。

### 阶段二：前端类型、偏好与核心计算工具
- [x] **2.1 类型、API 客户端与偏好开关**
  - `frontend/src/api/types.ts`：扩展 `BenchmarkIntradayRead` / `BenchmarkChartRead`（兼容 `IntradayRead` / `SecurityChartRead`）。
  - `frontend/src/api/client.ts`：新增 `api.benchmarkIntraday` 与 `api.benchmarkChart`。
  - `frontend/src/stores/preferences.ts`：新增默认 `true` 的 `showBenchmarkOverlay`（持久化键 `wing-trade:showBenchmarkOverlay`）与 `toggleShowBenchmarkOverlay`。
- [x] **2.2 对齐、相关性与前端缓存纯函数**
  - 新建 `frontend/src/utils/benchmark.ts`：实现 `supportsAshareBenchmark`、`toPeriodBucketKey`、`alignBenchmarkBars`、`calculatePearsonCorrelation`、`calculateIntradayCorrelation`、`formatCorrelationSummary`、`computeExcessPct`。
  - 新建 `frontend/src/utils/benchmarkCache.ts`：实现分时/K 线前端单飞缓存与静默降级封装。

### 阶段三：双图表叠加与详情面板集成
- [x] **3.1 分时图叠加改造**（`frontend/src/components/IntradayChart.vue`）
  - 接收 `benchmark`、`benchmarkLabel`、`showBenchmark`；
  - 同涨跌幅比例尺重算纵轴与 `0.00%` 基准线，叠加松石青虚线折线；
  - 补充顶部紧凑图例（沪深300点位/涨跌/日内相关性）与悬浮 Tooltip 双行 + 相对超额涨跌。
- [x] **3.2 K 线图叠加与动态相关性改造**（`frontend/src/components/KlineChart.vue`）
  - 接收 `benchmarkBars`、`benchmarkLabel`、`showBenchmark`；
  - 新增独立隐藏 `priceScaleId: 'benchmark'` 的虚线 `LineSeries`（`scaleMargins` 与主蜡烛一致）；
  - 订阅 `subscribeVisibleLogicalRangeChange` 实时计算可视区收益率相关系数 `r`，在顶部图例栏与悬浮 Tooltip 展示大盘点位、涨跌幅、相对超额与 `r`；确保销毁时清理订阅。
- [x] **3.3 详情面板集成与双端适配**（`frontend/src/components/SecurityDetailPanel.vue`）
  - 桌面端与移动端仅对 A 股（非 `SH:000300`）展示「叠加沪深300」开关；
  - 分时/K 线切换、切股与开关切换时协同加载基准数据并做好代次防护与盘中定时刷新清理；
  - 保持移动端 390px 零横向溢出。

### 阶段四：测试与质量验收
- [x] **4.1 前端单元测试**（`frontend/e2e/benchmark.unit.spec.ts`）
  - 覆盖 A 股判定（SH/SZ/BJ/US/OF/SH:000300）、停牌过滤与周/月/季周期桶对齐、收益率皮尔逊相关系数（正/负/弱/常数零方差/样本不足）及超额涨跌计算。
- [x] **4.2 前端 E2E 测试**（`frontend/e2e/benchmark_overlay.spec.ts`）
  - 已编写完整 mocked E2E 用例（注：当前机器未安装 Chromium 浏览器二进制，需安装后执行）。
- [x] **4.3 质量检查与文档同步**
  - 已执行后端单测/集成测试、`ruff`、`mypy` 及前端 `type-check`、`build`、全量单元测试；
  - 已将基准接口与叠加契约沉淀到 `.trellis/spec/backend/market-data-guidelines.md` 与 `.trellis/spec/frontend/portfolio-detail-guidelines.md`。

---

## 2. 验证命令

```bash
# 后端测试、代码规范与类型检查
cd backend && uv run pytest
cd backend && uv run ruff check app tests
cd backend && uv run mypy app

# 前端类型检查、构建与单元/E2E 测试
cd frontend && pnpm run type-check
cd frontend && pnpm run build
cd frontend && pnpm run test:e2e
```

---

## 3. 高关注文件与回滚点

- **高关注文件**：
  - `backend/app/market_data/security_info.py`（确保既有 `intraday()` 默认行为与长桥路径不受影响）
  - `backend/app/market_data/chart.py`（确保既有 `ChartDataService.read()` 与 SQLite 持久化路径零退化）
  - `frontend/src/components/IntradayChart.vue`（未叠加时纵轴刻度与原有计算保持完全一致）
  - `frontend/src/components/KlineChart.vue`（保证 Canvas 销毁时正确取消 `subscribeVisibleLogicalRangeChange`，无泄漏）
  - `frontend/src/components/SecurityDetailPanel.vue`（注意移动端头部密度、请求代次与定时器清理）
- **回滚点**：
  - 后端与前端互相独立；若发现线上东财指数接口不稳定，可仅在前端将 `showBenchmarkOverlay` 默认值切回 `false` 或临时隐藏入口，完全不影响个股主图和账务功能。
  - 注意本地工作区已有其他未提交改动（`frontend/src/utils/workspaceRoute.ts`、`frontend/e2e/workspace_route.unit.spec.ts`），提交时严格隔离，不混入无关文件。
