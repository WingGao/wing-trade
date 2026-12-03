# 持仓批次关联策略与按策略止盈提醒

## 目标

在个股详情页「持仓批次」的行操作中支持关联当前个股的买卖策略档位（`SecurityStrategyRow`）；批次关联策略后，该批次的止盈目标展示与后台企微止盈提醒不再走原有收益率继承体系，而是按照所关联策略档位执行。

## 已确认的现状事实（来自代码库）

1. **个股买卖策略表**（`backend/app/models/ledger.py:100` `SecurityStrategyRow`）：
   - 按 `(user_id, security_id)` 跨账户共享，字段包含 `buy_price`、`buy_qty`、`sell_price`、`sell_qty`、`note`、`status`（`PENDING` / `BOUGHT` / `COMPLETED`）。
   - `POST /api/v1/trades/buy`（`backend/app/api/v1/router.py:822`）当前仅在传入 `strategyRowId` 时将该策略行状态由 `PENDING` 流转为 `BOUGHT`，未在 `Lot` 或 `Trade` 上持久化关联关系。
2. **持仓批次模型与重算**（`backend/app/models/ledger.py:230` `Lot`、`backend/app/services/recalculate.py:58`）：
   - `Lot` 当前无 `strategy_row_id` 字段。
   - `RecalculationService.rebuild` 重建持仓时会按 `buy_trade_id` 保留原有 `lot.id` 与显式 `ProfitTarget`，若新增批次关联字段需在重算时一并保留。
3. **止盈目标投影与企微推送引擎**：
   - 只读投影 `ProfitSettingsService.effective_target`（`backend/app/services/profit_settings.py:29`）与推送评估 `ProfitAlertEngine._evaluate_lot_targets`（`backend/app/services/notifications/engine.py:740`）当前按 `LOT > SECURITY > GLOBAL` 三层优先级计算止盈目标价并发送「止盈提醒」卡片（`TakeProfitAlertItem`）。
   - 同时，`ProfitAlertEngine._collect_strategy_dispatch_jobs`（`backend/app/services/notifications/engine.py:586`）会针对所有 `BOUGHT` 且有 `sell_price` 的策略行独立发送「策略到价提醒（`[策略卖出]`）」卡片（`StrategyAlertItem`）。
4. **前端持仓批次表**（`frontend/src/components/LotTable.vue`、`frontend/src/utils/lotMerge.ts`）：
   - 桌面端与移动端均展示持仓批次；未合并行及合并行展开后的子批次在 `OPEN` 状态下提供 `卖出`、`设置` 操作；合并父行提供 `卖出`、`明细` 操作。

## 需求（草稿，待澄清收敛）

- 持仓批次行操作新增「关联策略」入口，支持选择当前标的下的策略档位进行关联，并支持更换或解除关联。
- 批次关联策略后，前端批次列表清晰展示已关联的策略档位与按策略生效的止盈目标。
- 批次关联策略后，后台止盈提醒按所关联策略执行。

## 验收标准（待收敛）

- [ ] 待所有产品决策收敛后补齐可测试验收标准。

## 待确认问题（阻塞规划）

1. **关联策略后的止盈提醒推送方式与优先级**：已关联批次触发策略卖出价时，采用「批次止盈提醒按策略价推送并抑制同策略行重复 `[策略卖出]`」「跳过批次止盈仅由原策略提醒推送」还是「两者都推」？关联策略是否优先于批次独立设置，以及策略未填卖出价时是否不回退？
2. **关联范围与联动规则**：
   - 可关联的策略状态范围（是否支持关联 `PENDING`/`BOUGHT`，关联 `PENDING` 时是否自动流转为 `BOUGHT`）及多批次能否共用同一策略档位。
   - 通过「录入买入」选中策略档位时，是否同步自动把新生成批次关联到该策略档位；卖出关联了策略的批次时是否自动预选对应策略档位。
   - 按买入价合并的父行是否支持批量关联策略，还是仅单批次 / 展开子批次操作。
