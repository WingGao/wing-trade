# 持仓批次、重建与三级止盈契约

## 1. 适用范围

修改个股批次、卖出匹配、派生账务重建、止盈继承或证券行情接口时必须遵守本契约。金额计算只在后端使用 Decimal，前端保留字符串。

## 2. 签名

- `MatchingService.auto_preview(..., method=MatchingMethod.LOWEST_PRICE)`：按买入价从低到高优先（同价按最近买入优先）顺次扣满。
- `MatchingService.auto_preview(..., method=MatchingMethod.HIGHEST_PRICE)` / `highest_price_preview(...)`：按买入价从高到低优先（同价按最近买入优先）顺次扣满。
- `MatchingService.auto_preview(..., method=MatchingMethod.EQUAL)`：最近优先最小覆盖集合内按容量等量分配。
- `calculate_account_trade_fees(...)` / `resolve_import_trade_fees(...)`（`backend/app/services/account_fees.py`）：纯 Decimal 账户费率自动计算（CNY 非基金个股生效，保留 2 位小数 `ROUND_HALF_UP`，与前端 `accountFees.ts` 同口径），支持 CSV 显式费用字段覆盖。
- `POST /api/v1/securities/{id}/trades/import/preview`（只读内存试算零写库，返回逐行自动费用、卖出配对明细与行级错误）与 `POST /api/v1/securities/{id}/trades/import`（单事务原子写入，`source=IMPORT` + 统一 `import_batch_id`）。
- `DELETE /api/v1/securities/{id}/trades?accountId=&strategyId=&reason=`：单事务按外键安全顺序清空目标账户/标的/策略下的交易、批次、配对、批次止盈目标、批次推送去重记录、周期并清除待刷新标记，同时写入 `SECURITY_TRADES_CLEARED` 审计事件；保留证券、关注、个股止盈率、策略表及其他账户/标的数据。
- `RecalculationService(session, actor=None).rebuild(account_id, security_id, strategy_id)`：调用方拥有单一写事务。
- `ProfitSettingsService.effective_target(session, lot)`：只读解析批次、个股、全局优先级。
- `GET/PUT /api/v1/profit-settings`、`GET/PUT /api/v1/securities/{id}/profit-settings`。
- `POST /api/v1/securities/{id}/recalculate?accountId=&strategyId=`。
- `GET /api/v1/securities/{id}/lots?accountId=&strategyId=&includeClosed=`：返回批次及同范围 `summary`。
- `GET /api/v1/securities/lookup?query=`、`GET /api/v1/securities/{id}/intraday`。
- 模型新增 `ProfitSetting`，迁移 `0002_profit_settings`；全局唯一键 `GLOBAL`，个股唯一键 `SECURITY:{securityId}`。

## 3. 数据契约

- 止盈 `targetReturnPct` 是小数率：`0.1` 表示10%；估值 `unrealizedReturnPct` 是百分数：`10` 表示10%。不可混用。
- 设置 PUT 的 `targetReturnPct:null` 删除本层覆盖；GET 返回设置或 null。只对用户明确保存的覆盖持久化；取消的批次目标不占计划量且不阻止继承。
- lot 新增 `purchasePrice`（原始买入成交价 `buy_trade.price`，6 位小数字符串，缺失时为 `null`，由 `list_lots` 通过 `selectinload(Lot.buy_trade)` 预加载，供前端按原始买入价合并同价批次而不受单笔手续费差异影响）、`unrealizedPnl`、`unrealizedReturnPct`、`effectiveTarget`；继承投影包含 `source=LOT|SECURITY|GLOBAL`、收益率、口径、估计价格和提醒开关。已结清批次浮盈和继承目标为空。
- lots 响应的 `summary` 含 `remainingQty`、`remainingCost`、`realizedPnl`、`unrealizedPnl`，均为十进制字符串；仅 `unrealizedPnl` 可为 null。数量与成本只合计 `status=OPEN` 且 `remainingQty>0` 的批次，已实现收益统计同范围全部有效卖出匹配，总浮盈使用同一证券缓存价统一计算。`includeClosed` 只控制 `lots` 与 `closedTradeDetails`，不能改变 `summary`；无行情或无剩余批次时 `unrealizedPnl=null`，不能返回零兜底。
- lots 响应有 `currency` 与 `quote`，顶层 `realizedPnl` 保持兼容，并与 `summary.realizedPnl` 同口径。Dashboard 的 `summary.marketValue` 与当前估值同源，缺价时为空，空仓为零。
- 开启 `includeClosed` 时 lots 响应的 `closedTradeDetails` 返回同一账户/证券/策略内全部有效已结清批次的原始买入及每笔有效卖出配对，关闭时为空数组。每行含 `lotId`、`tradeId`、`side`、`executedAt`、`qty`、`originalTradeQty`、`price`、`cashAmount`、`realizedPnl`；时间UTC、时间倒序，数值十进制字符串。买入现金额是含费原始成本，买入收益为空；卖出数量是本批匹配量、现金额是本批分摊净回款、收益是该匹配已实现收益，`originalTradeQty` 只辅助注明原整笔量。不能把整笔卖出重复归到每个批次，也不能用含费单位成本反推原成交价。读取不写库，作废交易不作为有效成交返回。
- LOWEST_PRICE（最低优先）：按原始买入成交价（缺失回退单位成本）从低到高排序，同价按最近买入时间/创建时间/编号降序，顺次扣满；作为卖出抽屉默认配对方式及重算失效回退规则。
- HIGHEST_PRICE（最高优先）：按原始买入成交价（缺失回退单位成本）从高到低排序，同价按最近买入时间/创建时间/编号降序，顺次扣满；支持手动卖出抽屉、CSV 批量导入以及重算保留既有有效配对。
- 个股交易 CSV 批量导入（`TradeImportService`）：仅支持 `LOWEST_PRICE` / `HIGHEST_PRICE` 与**仅追加模式**（导入行按时间升序、同时间买先卖后、原行号稳定排序；成交时间不得早于当前范围已有最新有效交易，且最新有效交易为卖出时不得在同时间戳插入买入）；预览严格只读不隐式创建 `DEFAULT` 策略，提交任一行失败整批回滚。
- EQUAL：先按最近买入选最小覆盖集合，再按整数尽量均分；容量不足的先扣完，其余继续平分，余股按最近优先。旧小数持仓保留0.0001精度守恒，FIFO/LIFO/LOWEST_PRICE/MANUAL兼容。
- 重建只清理指定账户/证券/策略的派生匹配、批次与周期，不生成新 Trade、不删审计。重放每笔有效卖出时，优先校验并保留原有 `TradeMatch` 关联（含 `MANUAL`、`EQUAL`、`LOWEST_PRICE`、`FIFO`、`LIFO`）并按最新价格/费用重算分摊成本与收益；若原关联因数量、时间、作废或跨周期而无法匹配，则清空该笔旧配对并回退按 `LOWEST_PRICE` 重新配对。保留旧 lot ID 及明确目标，周期锚定事实产生稳定 ID，失败整笔回滚。
- 查名每次显式请求访问外部服务，返回候选及可选本地 ID；不隐式落库。外部失败保留本地结果并返回 error。
- 日内序列只接受真实当日数据；美股上游分钟时间为北京时间，交易日按纽约判断。日内价写共享 QuoteCache，后续 lots 使用同价估值。失败保留同日缓存并标 stale；成功与失败都限频，缓存有界。

## 4. 校验与错误矩阵

| 条件 | 结果 |
|---|---|
| EQUAL 卖出量超过可用量 | INSUFFICIENT_LOT_QTY，事务不变 |
| 重放遇到无买入的卖出 | 整次回滚，原派生数据完整保留 |
| 设置非有限率、非法口径或负收益目标 | VALIDATION_ERROR 422，可序列化上下文 |
| 外部名称服务失败 | 200，候选保留本地库，error 明确失败 |
| 首次日内获取失败 | 200，points为空、quote为空、isStale=true |
| 有同日缓存后失败 | 同日真实曲线保留，isStale=true，不重写获取时间 |
| 外部返回其他证券或前交易日曲线 | 不覆盖该证券当日行情 |
| 关闭显示已结清 | `closedTradeDetails=[]`，不额外返回结清买卖 |
| 开关 `includeClosed` | 只改变批次和结清明细，四项持仓汇总保持不变 |
| 无可用行情或没有剩余批次 | `unrealizedPnl=null`，数量与成本仍按剩余批次汇总 |
| 一笔卖出配对多个批次 | 每批只返回本批匹配量与分摊回款/收益，整笔量单独注明 |

## 5. 正常、边界与错误示例

- 正常：最近两批各100股，卖150股，等量75+75；差价包含在个股已实现盈亏中。
- 边界：新批2、旧批10，卖6，容量约束分成2+4；总量仍是6。
- 明细：买入100股，先卖40股再卖60股结清，显示1条买入及2条卖出；跨批卖出按各批分摊显示，不复制整笔金额。
- 汇总：旧批全部结清后新批仍剩2股，汇总只计新批剩余数量/成本，但已实现收益包含旧批全部有效卖出；开关结清前后汇总完全一致。
- 缺价：有剩余批次但行情缓存不存在时，剩余数量/成本仍返回，`unrealizedPnl` 必须为 `null`；空仓同样为 `null`。
- 错误：个股 GET 为每个继承批次新建 ProfitTarget；按文本列 SQL `remaining_qty > 0`；重建调用 buy/sell 生成重复事实。

## 6. 必须测试

单测断言等量、余数、容量、范围和数量/金额守恒；集成测试断言预览/确认一致、继承GET零写入、取消目标额度、部分卖出收益、重建重复稳定及跨账户/证券隔离与失败回滚。行情使用固定 transport 覆盖代码市场校验、真实名称、缺价、过期、跨日、美股跨北京时间午夜、有界缓存和失败限频。迁移只能用临时库 upgrade/downgrade，禁止删除清空本地 ledger.db。

已结清明细还须断言1买多卖、多闭仓周期、跨批部分匹配的准确原始成交价/费用分摊、作废排除、账户/证券/策略隔离、开关为空与读取零写入。

持仓汇总集成测试须断言部分卖出后的数量、剩余成本、全部有效卖出收益和浮盈，`includeClosed=true/false` 汇总相同，无行情及无 Open 剩余批次时总浮盈为 null，并兼容顶层 `realizedPnl`。

## 7. 错误与正确写法

```python
# 错误：通过新交易重建，改变事实与幂等键。
# TradeLedgerService(session).buy(...)

# 正确：API begin_write 之后调用派生重放，错误由 API rollback。
result = RecalculationService(session).rebuild(
    account_id=account_id, security_id=security_id, strategy_id=strategy_id
)
```

错误：对 `includeClosed=true` 返回的混合批次直接在浏览器或路由层再次求和，关闭开关后数值随查询变化。

正确：从当前范围全部批次中筛出 Open 且剩余数量大于零的批次，由 `AccountingService.position_metrics` 生成一次 `summary`，再把同一对象附加到两种开关响应。

## 8. 交易编辑与持久化待刷新

### 8.1 适用范围

交易事实编辑、待刷新状态、Dashboard/个股读取及派生重建涉及同一跨层契约。编辑与重算是两个独立请求，不能把重算失败理解为编辑也已回滚。

### 8.2 签名与存储

- `PATCH /api/v1/trades/{tradeId}`：按原 `revision` 更正有效成交，返回 `{trade: TradeRead, needsRefresh: boolean}`。
- `TradeLedgerService.edit_trade(...)`：更新事实、版本、审计和标记；路由拥有写事务，调用服务时不提前提交。
- `PositionRefreshState` / `position_refresh_states` 按 `account_id + security_id + strategy_id` 命名唯一，迁移为 `0003_position_refresh_states`。
- 继续使用既有 `POST /api/v1/securities/{id}/recalculate?accountId=&strategyId=`，不新建重算算法。

### 8.3 请求、响应与事务契约

- `revision` 必填；仅允许变更 `executedAt`、`qty`、`price`、`commission`、`stampDuty`、`transferFee`、`otherFee`、`memo`，另可带审计 `reason`；卖出交易还可选传 `matches`（`[{lotId, matchedQty}]`）修改关联买入批次（需同范围有效买入批、买入时间 ≤ 卖出时间、每批 ≤ 原始买入量且总量等于卖出量，保存后置待刷新并在重算时保留新关联）。
- 未提供字段保留原值；`memo:null` 清空备注，非空账务字段不接受显式 null。账户、证券、策略、方向、来源、幂等键及合计均不可写。
- 数量、价格、费用保持既有 Decimal 规整和有限值校验；时间按 UTC 比较，不能用展示精度或浮点重算事实。
- 标准化后等值提交不追加版本/审计、不改变既有标记；实际修改递增版本并保存前后值审计，与置标记同事务提交或同退。
- 无状态行按未待刷新读取，GET 不建行；状态独立于可被重建的批次和周期。仅改备注也须标记，页面重载和重建数据库会话后仍可读。
- Dashboard 每个 position 带 `needsRefresh`，顶层 `pendingRefreshScopes` 包含当前快照账户所有待刷新范围的 `accountId/securityId/strategyId/market/symbol/name`，不受已结清开关或有无活动行影响。
- lots 响应带当前范围 `accountId/strategyId/needsRefresh`，没有批次也返回。首页按快照账户与行策略操作，省略参数的默认账户/策略不能替代明确范围。
- 重建完整成功后同事务清目标标记；失败保留已提交编辑、旧派生数据、显式止盈和标记。行情读取、新增/撤销均不得误清标记。
- SQLite 的编辑和重算继续在 `BEGIN IMMEDIATE` 写事务中串行；重算之后再发生编辑时标记重新为真，前端不能据旧重算响应自行清除。

### 8.4 校验与错误矩阵

| 条件 | 必须结果 |
|---|---|
| 不存在的交易 | `TRADE_NOT_FOUND` 404，数据库不变 |
| 已撤销交易 | `TRADE_NOT_EDITABLE` 409，不能产生部分审计 |
| 过期 revision | `TRADE_REVISION_CONFLICT` 409，不能覆盖已有事实 |
| 归属/来源/派生字段、非法数值/时间/null | `VALIDATION_ERROR` 422，整个编辑回滚 |
| 保存时状态或审计失败 | 交易、审计、标记同时回滚 |
| 买入交易传 `matches` 或卖出 `matches` 为空/重复/未来批/超原始量/总量不等 | `VALIDATION_ERROR` / 领域校验 422，交易与配对不变 |
| 编辑后历史无前序买入或超卖 | 允许保存合法单笔事实；显式重算失败，旧派生结果和待刷新标记保留 |
| 其他账户/证券/策略重算 | 不改变本范围标记 |

### 8.5 正常、边界与错误示例

- 正常：修改买入价后先看到原持仓及待刷新；主动重算后成本和相关卖出收益更新，仅清目标范围标记。
- 边界：全部批次已结清，编辑历史成交后仍出现在待刷新清单；连续更正多笔后可统一重算。
- 错误：撤销再新增来伪装编辑、GET 建状态行、把标记挂在 Security 或 Lot 上、刷新行情清标记。
- 兼容：显式止盈按既有重算规则恢复，保存的目标价和计划量不自动重估；编辑后的相关界面提醒核对。

### 8.6 必须测试

覆盖 ACTIVE 买卖、不可编辑记录、全部字段及精度、版本冲突、白名单/null、等值提交、前后审计、保存与标记同进同退；临时文件库重建 engine/session 验证持久化；同股多账户/策略、无批次、隐藏已结清及 GET 零写入；重算成功/失败、重复重建、事实更新时间和止盈恢复。迁移升降级仅使用隔离库，断言旧事实和审计逐列不变，禁止操作真实 `ledger.db`。

### 8.7 错误与正确写法

错误：向编辑接口发送只读归属或直接指定计算结果。

```json
{"revision":1,"securityId":"another-security","grossAmount":"100.0000"}
```

正确：只提交发生变化的原始精度字段，由后端重新计算金额并标记待刷新。

```json
{"revision":1,"price":"10.123456","memo":null}
```
