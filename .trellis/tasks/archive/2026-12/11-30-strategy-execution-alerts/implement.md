# 强化买卖策略联动与到价通知 实施计划（Implement）

## 1. 有序实施清单

### 阶段一：数据库模型与 Alembic 迁移
1. 在 `backend/app/models/notification.py` 新增 `StrategyAlertDelivery` 模型，并在 `backend/app/models/__init__.py` 导出。
2. 生成并编写新的 Alembic 迁移脚本（创建 `strategy_alert_deliveries` 表与唯一约束/索引），验证 `alembic upgrade head` 与 `downgrade`（在临时 SQLite 测试库验证，绝不触碰本地 `ledger.db`）。

### 阶段二：后端策略联动与行情订阅扩展
3. 在 `backend/app/services/strategy_plan.py` 新增 `mark_row_bought` 与 `mark_rows_completed` 方法（含完整中文 docstring 注释与用户/标的越权校验）。
4. 在 `backend/app/api/schemas/trade.py` 为 `BuyTradeRequest` 新增 `strategy_row_id`（alias `strategyRowId`），为 `SellTradeRequest` 新增 `strategy_row_ids`（alias `strategyRowIds`）。
5. 在 `backend/app/api/v1/router.py` 的 `record_buy`、`record_sell` 中接入同事务策略状态流转；在策略行增删改导入清空接口提交后调用 `_notify_quote_hub_scope(session)`。
6. 在 `backend/app/market_data/hub.py` 的 `_reload_scope_with_session` 中纳入待监控策略行对应的证券及其场外基金代理标的。

### 阶段三：后端策略到价企微推送
7. 在 `backend/app/services/notifications/formatter.py` 新增 `StrategyAlertItem` 与 `build_strategy_alert_markdown_batches`，严格遵循红涨绿跌灰平契约，并在 `backend/app/services/notifications/__init__.py` 导出。
8. 在 `backend/app/services/notifications/engine.py` 新增 `build_strategy_target_signature`、`_StrategyDispatchJob`、`_collect_strategy_dispatch_jobs`、`_record_strategy_deliveries`，并在 `evaluate_and_dispatch` 中接入策略到价派发。

### 阶段四：后端自动化测试
9. 新增/扩展测试：
   - 买入/卖出策略联动集成测试（正常流转、多选卖出、越权 404 回滚、幂等性）。
   - 策略到价推送集成测试（`PENDING` 买入触发、`BOUGHT` 卖出触发、`COMPLETED` 不触发、同日去重、改价重推、空仓无自选标的纳入订阅池）。
   - 企微 Markdown 策略消息着色与分批单元测试。

### 阶段五：前端价格匹配工具与界面联动
10. 新增 `frontend/src/utils/strategyMatch.ts`（`findBestBuyStrategyRow`、`findBestSellStrategyRows` 等纯函数及注释）与对应单元测试 `frontend/e2e/strategy_match.unit.spec.ts`。
11. 更新 `frontend/src/components/BuyTradeDialog.vue`：支持 `initialPrice`、`initialQty`、`initialStrategyRowId`，接入 `PENDING` 策略行按价格 ±5% 自动预选与手动选择。
12. 更新 `frontend/src/components/SellMatchDrawer.vue`：支持 `initialPrice`、`initialStrategyRowId`，接入 `BOUGHT` 策略行按卖出价/批次买入价 ±5% 自动预选与多选。
13. 更新 `frontend/src/components/SecurityStrategyCard.vue` 与 `frontend/src/components/SecurityDetailPanel.vue`：增加每行「买入 / 卖出」快捷按钮、暴露 `reload()` 并在买卖提交后自动刷新策略表。

### 阶段六：全量质量校验
14. 运行后端 lint + pytest、前端 typecheck + build + 单元测试，确认全部通过。

## 2. 验证命令

```bash
# 后端代码检查与测试
cd backend && uv run ruff check app tests
cd backend && uv run pytest tests/unit/test_wecom_notifications.py tests/unit/test_quote_hub.py tests/integration/test_strategy_plan_api.py tests/integration/test_strategy_execution_alerts.py tests/integration/test_profit_alert_notifications.py tests/integration/test_buyback_alert_notifications.py

# 前端类型检查、单测与构建
cd frontend && npm run typecheck
cd frontend && npx playwright test e2e/strategy_match.unit.spec.ts e2e/strategy_percent.unit.spec.ts
cd frontend && npm run build
```

## 3. 风险文件与注意事项

- `backend/app/api/v1/router.py`：买卖路由处于 `begin_write` / `finish_write` 事务内，策略状态校验失败必须让外层 `except` 触发回滚，避免交易已落库而策略未更新或越权写入。
- `backend/app/services/notifications/engine.py`：SQLite `ExactDecimal` 以文本存储，价格比较必须在 Python 层用 `Decimal` 完成，严禁在 SQL `WHERE` 中直接对价格列做大小比较。
- `ledger.db`：严禁删除或清空本地 `ledger.db` 数据，所有测试均使用独立临时测试数据库。
- 代码注释：所有新增和修改的方法均须编写中文注释/docstring。
