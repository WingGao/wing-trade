# 强化买卖策略联动与到价通知 PRD

## 1. 目标与用户价值

强化「个股买卖策略表（`SecurityStrategyRow`）」与实际交易执行及盘中行情的闭环：
1. **买卖自动关联策略并流转状态**：用户在买入/卖出记账时，系统按**策略价格松耦合匹配**自动推荐对应档位（不绑定策略行 ID，避免后续修改策略价或覆盖导入产生错位），提交成交后一次性自动更新策略档位状态（`PENDING → BOUGHT`、`BOUGHT → COMPLETED`），消除每次成交后手动切状态的遗漏。
2. **策略行快捷执行入口**：在策略表卡片上支持一键从 `PENDING` 行发起买入、从 `BOUGHT` 行发起卖出，自动预填价格、数量并预选对应策略档位。
3. **策略到价企微自动推送**：复用现有企业微信推送引擎（`ProfitAlertEngine`），默认对已开启企微推送的用户自动监控所有未完成策略档位——`PENDING` 触达买入价（现价 ≤ 买入价）推买入提醒、`BOUGHT` 触达卖出价（现价 ≥ 卖出价）推卖出提醒，即使空仓且未加关注列表也能及时收到盘中信号。

## 2. 已确认事实（代码库证据）

- 策略档位模型 `SecurityStrategyRow`（`backend/app/models/ledger.py:82`）按 `user_id + security_id` 跨账户共享，包含 `buy_price`、`buy_qty`、`sell_price`、`sell_qty`、`note`、`status`（`PENDING` / `BOUGHT` / `COMPLETED`），目前与 `Trade` / `Lot` 无关联。
- 买入与卖出接口位于 `backend/app/api/v1/router.py:755`（`POST /api/v1/trades/buy`）和 `backend/app/api/v1/router.py:895`（`POST /api/v1/trades/sell`），分别接收 `BuyTradeRequest` 与 `SellTradeRequest`（`backend/app/api/schemas/trade.py:20-47`）。
- 企微推送引擎 `ProfitAlertEngine`（`backend/app/services/notifications/engine.py:114`）已具备 `MarketDataHub` 行情监听、防抖批量评估、交易时段/基金净值日判定、按北京时间自然日 + 指纹落表去重（`ProfitAlertDelivery`、`BuybackAlertDelivery`）和 Markdown 分批推送能力。
- 行情中心 `MarketDataHub._reload_scope_with_session`（`backend/app/market_data/hub.py:206`）目前仅将 `Lot(status='OPEN')` 与 `WatchlistItem` 纳入持久订阅池，尚未覆盖仅有策略档位的证券；策略行 CRUD/导入/清空接口目前也未触发 `_notify_quote_hub_scope`。
- 前端买入弹窗为 `BuyTradeDialog.vue`、卖出抽屉为 `SellMatchDrawer.vue`、策略表卡片为 `SecurityStrategyCard.vue`，均挂载在 `SecurityDetailPanel.vue`（以及 `DashboardPage.vue` 中的买卖弹窗）。

## 3. 核心需求

### REQ-1：买入时按价格松耦合关联策略并自动更新状态
- **后端**：`POST /api/v1/trades/buy`（`BuyTradeRequest`）支持可选字段 `strategy_row_id: str | None = None`（别名 `strategyRowId`）。
  - 传入时在同一数据库写事务内校验该策略行存在且归属于 `current_user.id + payload.security_id`，若状态为 `PENDING` 则更新为 `BOUGHT`（不在 `Trade` 或 `Lot` 上持久化策略行外键）；若已为 `BOUGHT` / `COMPLETED` 则保持幂等或忽略不报错。
  - 若策略行状态发生变化，事务提交后刷新行情中心订阅范围（`_notify_quote_hub_scope`）。
- **前端**：`BuyTradeDialog.vue` 打开时拉取当前标的的策略档位，筛选 `status === 'PENDING'` 的档位供选择：
  - 用户输入买入价时，按价格偏差自动预选最接近的 `PENDING` 档位：**偏差在 ±5% 以内自动预选**，超出 ±5% 则默认「不更新策略」；用户始终可手动改选任意 `PENDING` 档位或选择「不更新策略」。
  - 若从策略表点击某行「买入」进入弹窗，直接预填该行买入价、买入数量并锁定预选该档位（用户手动改选后尊重用户选择）。
  - 提交成功后刷新持仓与策略表展示。

### REQ-2：卖出时按价格松耦合关联策略并自动更新状态（支持多选）
- **后端**：`POST /api/v1/trades/sell`（`SellTradeRequest`）支持可选字段 `strategy_row_ids: list[str] | None = None`（别名 `strategyRowIds`）。
  - 传入时在同一数据库写事务内去重并校验所有策略行归属于 `current_user.id + payload.security_id`，将其中状态为 `BOUGHT`（或 `PENDING`？仅将 `BOUGHT` 设为 `COMPLETED`，若已 `COMPLETED` 则幂等跳过）更新为 `COMPLETED`。
  - 事务提交后刷新行情中心订阅范围（`_notify_quote_hub_scope`）。
- **前端**：`SellMatchDrawer.vue` 打开时拉取当前标的的 `status === 'BOUGHT'` 策略档位，提供**多选**选择器（默认可为空，表示不更新策略）：
  - 自动预选规则：
    1. 优先用当前输入的卖出价匹配 `BOUGHT` 档位的 `sellPrice`，若最小偏差在 **±5% 以内**自动预选最接近的一档；
    2. 对于未填写 `sellPrice` 的 `BOUGHT` 档位，兜底用当前待卖批次（手动勾选批次，或自动预览匹配批次）的买入价匹配其 `buyPrice`（偏差 ±5% 以内自动预选）。
    3. 用户手动调整过策略选择后，不再因价格输入变动强行覆盖用户选择。
  - 若从策略表点击某行「卖出」进入抽屉，直接预填该行卖出价、卖出数量并预选该档位。
  - 提交成功后刷新持仓与策略表展示。

### REQ-3：策略表卡片快捷买卖入口
- 在 `SecurityStrategyCard.vue` 的每行操作区增加快捷按钮：
  - `PENDING` 行提供「买入」按钮：触发事件打开当前标的的 `BuyTradeDialog`，自动预填该行的 `buyPrice`、`buyQty` 并预选该 `strategyRowId`。
  - `BOUGHT` 行提供「卖出」按钮（当存在可卖持仓时可用，或打开 `SellMatchDrawer`）：触发事件打开 `SellMatchDrawer`，自动预填该行的 `sellPrice`、`sellQty` 并预选该 `strategyRowId`。

### REQ-4：策略到价企业微信推送提醒（买卖双推、默认开启）
- **默认开启**：用户只要在企微通知设置中开启了 `NotificationChannel(enabled=True)`，其名下所有符合触发条件的策略档位默认自动参与监控与推送，无需逐行手动开启。
- **触发条件**：
  - **策略买入提醒**：`status == 'PENDING'` 且 `buy_price` 非空且 `last_price <= buy_price`；
  - **策略卖出提醒**：`status == 'BOUGHT'` 且 `sell_price` 非空且 `last_price >= sell_price`；
  - 复用 `ProfitAlertEngine._is_triggerable_snapshot`（交易时段/有效非过期行情/场外基金净值日规则）。
- **行情订阅覆盖**：
  - `MarketDataHub._reload_scope_with_session` 将存在待监控策略行（`PENDING` 且有 `buy_price`，或 `BOUGHT` 且有 `sell_price`）的 `security_id`（及其场外基金代理标的）纳入持久订阅池。
  - 策略行新增、编辑、导入、删除、清空以及买卖触发状态变更后，均调用 `_notify_quote_hub_scope(session)` 刷新订阅范围。
- **幂等去重**：
  - 新增持久化表 `strategy_alert_deliveries`（模型 `StrategyAlertDelivery`），按 `(user_id, strategy_row_id, alert_side, target_signature, trigger_date, channel_type)` 唯一约束去重：同一档位、同一方向、同一目标价（`target_signature` 包含方向与 6 位小数目标价）在同一北京时间自然日仅推送一次；若盘中修改策略价且再次触发，因指纹变化允许重新推送。
- **消息渲染**：
  - 在 `backend/app/services/notifications/formatter.py` 新增策略提醒 Markdown 渲染函数，严格遵循 `.trellis/spec/backend/wecom-notifications.md` 红涨（`warning`）绿跌（`info`）灰平（`comment`）契约，清晰展示标的名称/代码、触发方向（策略买入 / 策略卖出）、最新价（或估算净值及 `[盘中估算]` 标签）、目标策略价及偏离百分比、计划数量与备注。

## 4. 验收标准

1. **买入联动**：在 `BuyTradeDialog` 输入与某 `PENDING` 档位 `buyPrice` 偏差 ≤ 5% 的买入价时，界面自动预选该档位；偏差 > 5% 时默认不选中。提交买入后，成交与批次正常创建，选中策略行状态变为 `BOUGHT`，策略表立即刷新，且 `Trade` / `Lot` 表无策略行外键绑定。
2. **卖出联动**：在 `SellMatchDrawer` 输入与 `BOUGHT` 档位 `sellPrice` 偏差 ≤ 5% 的卖出价（或无 `sellPrice` 时批次买入价与 `buyPrice` 偏差 ≤ 5%）时，界面自动预选对应档位；支持多选多个 `BOUGHT` 档位，提交卖出后所选档位状态全部变为 `COMPLETED`，策略表立即刷新。
3. **跨用户越权隔离**：调用 `POST /api/v1/trades/buy` 或 `/trades/sell` 传入他人或非当前标的的 `strategyRowId(s)` 时，后端拒绝请求（404/400）并整体回滚，不产生交易记录。
4. **快捷买卖入口**：在 `SecurityStrategyCard` 点击 `PENDING` 行的「买入」或 `BOUGHT` 行的「卖出」，正确打开对应弹窗并预填价格、数量及预选策略行。
5. **策略到价推送**：
   - `PENDING` 档位现价 ≤ `buy_price` 时触发企微「策略买入提醒」，同一价格同日不重复推送；修改 `buy_price` 后若仍触发则允许同日再次推送。
   - `BOUGHT` 档位现价 ≥ `sell_price` 时触发企微「策略卖出提醒」，同日同价去重；`COMPLETED` 档位不触发推送。
   - 空仓且未加入关注列表但存在有效策略档位的标的，能被 `MarketDataHub` 纳入订阅池并正常触发推送。
   - 企微 Markdown 渲染遵循红涨绿跌灰平规范并通过单元测试。
6. **数据库兼容与质量门禁**：Alembic 新迁移脚本支持 `upgrade head` / `downgrade base`，不修改或清空本地 `ledger.db`；后端 pytest + ruff、前端 typecheck + build + 相关单测全部通过。

## 5. 范围之外

- 不在 `Trade` 或 `Lot` 表建立与 `SecurityStrategyRow.id` 的外键关联。
- 交易作废（void）不自动回退策略档位状态（因无 ID 强绑定，用户可按需手动调整）。
- 不新增单行级别的独立推送开关（默认开启，跟随用户企微通知总开关）。
- 不改变现有「批次止盈推送」与「关注列表买回价推送」的原有逻辑。

## 6. 关键决策记录

| 决策项 | 结论 |
|---|---|
| 买卖与策略关联模式 | 半自动推荐 + 按策略价格松耦合匹配，不持久化绑定 `strategy_row_id` |
| 自动预选容差与方向 | 偏差 ±5% 以内自动预选；买入单选 `PENDING`，卖出多选 `BOUGHT`（优先匹配 `sellPrice`，无 `sellPrice` 时兜底用批次买入价匹配 `buyPrice`） |
| 策略到价通知范围 | `PENDING`（现价 ≤ 买价）与 `BOUGHT`（现价 ≥ 卖价）买卖双推，默认开启 |
| 快捷操作 | 策略表每行增加快捷「买入 / 卖出」按钮，一键预填弹窗并预选档位 |
