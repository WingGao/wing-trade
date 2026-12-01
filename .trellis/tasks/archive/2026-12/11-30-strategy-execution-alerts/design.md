# 强化买卖策略联动与到价通知 技术设计（Design）

## 1. 架构与边界

本次改造横跨后端账务接口、策略服务、行情订阅中心、通知引擎及前端详情/交易交互，遵循现有分层边界：

- **账务写接口层**（`backend/app/api/v1/router.py`、`backend/app/api/schemas/trade.py`）：接收可选的 `strategy_row_id`（买入）与 `strategy_row_ids`（卖出），在 `begin_write` / `finish_write` 同一事务中先执行 `TradeLedgerService.buy/sell`，再调用 `StrategyPlanService` 完成归属校验与状态流转；任一步失败整体回滚。不污染 `TradeLedgerService` 的纯账务核心模型。
- **策略服务层**（`backend/app/services/strategy_plan.py`）：新增幂等状态流转辅助方法 `mark_row_bought(user_id, security_id, row_id)` 与 `mark_rows_completed(user_id, security_id, row_ids)`，确保严格的用户+标的越权隔离。
- **行情订阅层**（`backend/app/market_data/hub.py`）：在 `_reload_scope_with_session` 中合并查询需要监控的策略标的（含场外基金代理标的），并在策略行写接口及买卖联动变更后调用 `_notify_quote_hub_scope(session)`。
- **通知与去重层**（`backend/app/models/notification.py`、`backend/app/services/notifications/engine.py`、`formatter.py`）：新增 `StrategyAlertDelivery` 持久化去重表、Alembic 迁移、策略评估与派发流程以及企微 Markdown 渲染器。
- **前端匹配与交互层**（`frontend/src/utils/strategyMatch.ts`、`BuyTradeDialog.vue`、`SellMatchDrawer.vue`、`SecurityStrategyCard.vue`、`SecurityDetailPanel.vue`）：沉淀纯函数按价格匹配策略行（可独立单元测试），在买卖弹窗中接入自动预选与手动选择，并在策略表卡片与详情面板间打通快捷买卖与提交后刷新联动。

## 2. 数据模型与迁移

### 2.1 新增表 `strategy_alert_deliveries`

在 `backend/app/models/notification.py` 新增 ORM 模型 `StrategyAlertDelivery`（并在 `backend/app/models/__init__.py` 导出）：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | `String(36)` PK | UUID |
| `user_id` | `String(36)` FK → `users.id` CASCADE | 用户 ID |
| `security_id` | `String(36)` FK → `securities.id` CASCADE | 证券 ID |
| `strategy_row_id` | `String(36)` FK → `security_strategy_rows.id` CASCADE | 策略档位 ID（删除行级联清理送达记录） |
| `alert_side` | `String(16)` | `'BUY'` 或 `'SELL'` |
| `target_signature` | `String(128)` | 指纹，如 `STRATEGY:BUY:10.500000` / `STRATEGY:SELL:12.000000` |
| `trigger_date` | `String(10)` | 北京时间自然日 `YYYY-MM-DD` |
| `channel_type` | `String(32)` | 如 `wecom_webhook` |
| `triggered_price` | `ExactDecimal(6)` | 触发时的行情价/估算净值 |
| `target_price` | `ExactDecimal(6)` | 触发时的策略目标价 |
| `is_estimated` | `Boolean` | 是否盘中估算净值 |
| `sent_at` | `DateTime(timezone=True)` | UTC 送达时间 |

约束与索引：
- `UniqueConstraint("user_id", "strategy_row_id", "alert_side", "target_signature", "trigger_date", "channel_type", name="uq_strategy_alert_deliveries_dedup")`
- `Index("ix_strategy_alert_deliveries_user_date", "user_id", "trigger_date")`

### 2.2 Alembic 迁移

新增独立 Alembic revision（基于当前 `head`），只执行 `create_table("strategy_alert_deliveries", ...)` 及索引创建，`downgrade()` 删除该表。不修改历史迁移，不改动现有 `trades`、`lots`、`security_strategy_rows` 表结构，对本地 `ledger.db` 100% 向前兼容无损。

## 3. API 契约变更

### 3.1 `POST /api/v1/trades/buy`

`BuyTradeRequest` 新增可选字段：
```python
strategy_row_id: str | None = Field(default=None, alias="strategyRowId")
```
行为：
- 当 `strategy_row_id` 非空时，在同一写事务内调用 `StrategyPlanService(session).mark_row_bought(current_user.id, payload.security_id, payload.strategy_row_id)`。
- 若该行不存在或不属于当前用户/证券，抛出 `EntityNotFoundError`（404），整笔买入回滚。
- 若该行状态为 `PENDING`，更新为 `BOUGHT`；若已为 `BOUGHT` 或 `COMPLETED`，保持原状态不报错（幂等兼容重试）。
- 若未传或为 `None`，完全保持原有行为不变。

### 3.2 `POST /api/v1/trades/sell`

`SellTradeRequest` 新增可选字段：
```python
strategy_row_ids: list[str] | None = Field(default=None, alias="strategyRowIds")
```
行为：
- 当 `strategy_row_ids` 非空时，去重并过滤空串，在同一写事务内调用 `StrategyPlanService(session).mark_rows_completed(current_user.id, payload.security_id, row_ids)`。
- 校验每个 ID 均存在且归属于当前用户与当前证券，任一越权/缺失抛 `EntityNotFoundError`（404）并回滚卖出事务。
- 对状态为 `BOUGHT` 的行更新为 `COMPLETED`；已为 `COMPLETED` 的行幂等跳过；若传入 `PENDING` 行则拒绝或仅流转 `BOUGHT`（设计上前端只提供 `BOUGHT` 选项，后端允许将 `BOUGHT` 置为 `COMPLETED`，若为 `PENDING` 则抛 `ValidationError` 避免误操作把未买入档直接标记完成）。

## 4. 行情订阅与企微推送设计

### 4.1 行情订阅范围扩展（`MarketDataHub`）

在 `backend/app/market_data/hub.py` 的 `_reload_scope_with_session` 中：
- 查询满足 `(status == 'PENDING' and buy_price is not None) or (status == 'BOUGHT' and sell_price is not None)` 的 `SecurityStrategyRow.security_id` 集合 `strategy_sec_ids`。
- 将 `strategy_sec_ids` 中尚未在 `holding_symbols` / `watch_symbols` 里的证券纳入 `watch_symbols`（或独立的 `strategy_symbols` 合并入 `_base_symbols` 与 `_priority_symbols`），同时把它们的场外基金 `proxy_symbol` 也并入 `proxy_symbols`。
- 在 `backend/app/api/v1/router.py` 的策略行写路由（`import_strategy_rows`、`create_strategy_row`、`update_strategy_row`、`delete_strategy_row`、`clear_strategy_rows`）提交后调用 `_notify_quote_hub_scope(session)`。

### 4.2 策略到价评估与派发（`ProfitAlertEngine`）

在 `ProfitAlertEngine.evaluate_and_dispatch` 中，除现有的「止盈任务」和「买回价任务」外，追加「策略到价任务」：
1. `_collect_strategy_dispatch_jobs(triggerable, now)`：
   - 复用活跃渠道筛选（`NotificationChannel.enabled == True`、非冷却期）。
   - 查询 `user_id in enabled_user_ids`、`security_id in securities_by_id` 且 `status in ('PENDING', 'BOUGHT')` 的 `SecurityStrategyRow`。
   - 匹配条件（Python 层用 `Decimal` 比较，遵循 SQLite `ExactDecimal` 规范）：
     - `PENDING` 且 `buy_price is not None` 且 `snapshot.last_price <= row.buy_price` → `alert_side = "BUY"`, `target_price = row.buy_price`
     - `BOUGHT` 且 `sell_price is not None` 且 `snapshot.last_price >= row.sell_price` → `alert_side = "SELL"`, `target_price = row.sell_price`
   - 生成指纹 `build_strategy_target_signature(alert_side, target_price)` → `f"STRATEGY:{alert_side}:{round_price(target_price):.6f}"`。
   - 查询当日 `StrategyAlertDelivery` 过滤已送达项，按 `(user_id, channel_type, webhook_url)` 聚合成 `_StrategyDispatchJob`。
2. 渲染与发送：
   - 新增 `StrategyAlertItem` 与 `build_strategy_alert_markdown_batches(...)`（`backend/app/services/notifications/formatter.py`）。
   - 标题：`策略到价提醒（共 N 条）`；每条展示：`{security_name}（{canonical_symbol}）`、`[策略买入]`/`[策略卖出]`、`[盘中估算]`（如适用）、最新价/估算净值、策略价及相对策略价偏离百分比（经 `_colorize_trend` 红涨绿跌灰平着色）、计划数量、备注。
   - 发送成功后调用 `_record_strategy_deliveries(...)` 落表，冲突（`IntegrityError`）幂等忽略；失败走与现有止盈/买回推送一致的有限重试与冷却机制。

## 5. 前端价格匹配算法与组件联动设计

### 5.1 纯函数模块 `frontend/src/utils/strategyMatch.ts`

抽离独立纯函数，便于单元测试覆盖所有边界条件：
- `DEFAULT_STRATEGY_MATCH_TOLERANCE = 0.05`（±5%）。
- `calcRelativeDiff(actualPrice: number, targetPrice: number): number` → `Math.abs(actualPrice - targetPrice) / targetPrice`。
- `findBestBuyStrategyRow(rows: StrategyRow[], buyPrice: string | number | null | undefined, tolerance = 0.05): StrategyRow | null`：
  - 筛选 `row.status === 'PENDING'` 且 `row.buyPrice` 为有效正数；
  - 计算 `diff = Math.abs(buyPrice - rowBuyPrice) / rowBuyPrice`；
  - 取 `diff <= tolerance` 中 `diff` 最小者（平局按 `sortOrder` 升序）。
- `findBestSellStrategyRows(rows: StrategyRow[], sellPrice: string | number | null | undefined, lotBuyPrices: Array<string | number>, tolerance = 0.05): string[]`：
  - 筛选 `row.status === 'BOUGHT'`；
  - 优先阶段：在填写了有效 `sellPrice` 的 `BOUGHT` 行中，找与当前 `sellPrice` 偏差 `<= tolerance` 且偏差最小的一行；
  - 兜底阶段：若优先阶段未命中，且存在未填写 `sellPrice` 但填写了 `buyPrice` 的 `BOUGHT` 行，用本次待卖批次的 `lotBuyPrices` 去匹配其 `buyPrice`，取偏差 `<= tolerance` 且最小者；
  - 返回命中的 `row.id` 数组（便于接入多选下拉框）。

### 5.2 前端组件改动

- **`BuyTradeDialog.vue`**：
  - 新增可选 props：`initialPrice?: string`、`initialQty?: string`、`initialStrategyRowId?: string | null`。
  - 打开弹窗时加载 `api.strategyRows(props.securityId)`，过滤 `PENDING` 行供单选下拉框使用（可清空 = 不更新策略）。
  - 监听 `form.price` 变化：若用户尚未手动改选策略行（`userTouchedStrategy === false`），调用 `findBestBuyStrategyRow` 自动预选；若传入了 `initialStrategyRowId` 则初始锁定该行并标记 `userTouchedStrategy = true`。
  - 提交 `api.buy` 时带上 `strategyRowId: selectedStrategyRowId || undefined`。
- **`SellMatchDrawer.vue`**：
  - 新增可选 props：`initialPrice?: string`、`initialStrategyRowId?: string | null`。
  - 打开抽屉时加载 `api.strategyRows(props.securityId)`，过滤 `BOUGHT` 行供**多选**下拉框使用（`multiple`、`clearable`）。
  - 监听 `form.price` 与当前选中/预览批次列表变化：若 `!userTouchedStrategy`，调用 `findBestSellStrategyRows` 自动预选；若传入 `initialStrategyRowId` 则初始预选该行并标记 `userTouchedStrategy = true`。
  - 提交 `api.sell` 时带上 `strategyRowIds: selectedStrategyRowIds.length ? selectedStrategyRowIds : undefined`。
- **`SecurityStrategyCard.vue`**：
  - 新增事件：`emit('quick-buy', row)`、`emit('quick-sell', row)`，以及暴露 `reload()` 方法（`defineExpose({ reload: loadRows })`）供父组件在买卖提交后刷新策略表。
  - 操作区：对 `PENDING` 行增加「买入」按钮；对 `BOUGHT` 行增加「卖出」按钮（若无持仓则禁用或给出提示，通过可选 prop `hasOpenLots?: boolean` 控制，默认 `true`）。
- **`SecurityDetailPanel.vue`**：
  - 响应 `SecurityStrategyCard` 的 `@quick-buy` / `@quick-sell`，带入 `initialPrice`、`initialQty`、`initialStrategyRowId` 打开 `BuyTradeDialog` / `SellMatchDrawer`。
  - 在 `reloadLots(true)`（买卖提交成功回调）时，同步调用 `strategyCardRef.value?.reload()` 刷新策略表。

## 6. 兼容性与回滚说明

- 所有新增 API 字段（`strategyRowId`、`strategyRowIds`）均为可选字段，旧客户端/脚本不传时行为 100% 不变。
- 数据库仅新增独立去重表 `strategy_alert_deliveries`，回滚只需执行 Alembic `downgrade -1` 删表即可，不影响任何现有账务或策略数据。
