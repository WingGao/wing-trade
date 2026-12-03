# 持仓详情与止盈交互契约

## 1. 适用范围

适用于 Dashboard 市值/证券查找、个股详情图表/批次、三级止盈和交易流水。沿用页面既有风格，账务计算归后端。

## 2. 签名

- `api.lookupSecurities`：外部候选可能没有本地 ID，选择时才创建本地证券。
- `api.intraday`、`api.lots`、`api.recalculate`、`api.profitSetting`、`api.saveProfitSetting`：以 src/api/client.ts 当前签名为准。
- `IntradayChart.vue` 显示真实时序，支持全绘图区指针吸附（二分查找最近横坐标点）、0% 基准线、右侧涨跌幅刻度与悬浮提示卡片；`LotTable.vue` 发出批次行 `setTarget`（设置止盈）与 `sell`（携带 `LotSellPayload: { qty, matches }`，打开卖出抽屉并自动进入手动关联预选）事件。
- `App.vue` 顶栏全局账户切换器调用 `handleAccountChange(accountId)`，停留在 `/security/...` 时按涨幅降序跳转目标账户第一个活动持仓详情（无持仓回 `/dashboard`）。
- `formatQuantity` 整数展示，`formatMoney(..., digits)` 支持股价三位；`percentInputToRate`/`rateToPercentInput` 精确转换字符串。
- `utils/recalculate.ts` 的 `refreshPosition(scope, options)` 统一重算确认、防重、请求与失败分层；`isPositionRefreshing(scope)` 供两处入口绑定加载状态。
- `useLedgerStore().invalidateDashboard()` 使写前请求代次失效并停止复用旧在途读取；随后重新读取服务端快照。

## 3. 契约

- 止盈输入10%提交 `targetReturnPct:'0.1'`；后端浮盈返回10时直接显示10%。禁止将两种单位共用格式器。
- 首次加载和每3秒轮询串行读取 intraday，再读同价 lots。页面隐藏/卸载清计时器，切证券/账户推进代次，旧响应不能更新当前页面。
- 行情失败保留上一份真实参考并标记过期；批次浮盈只显示后端数值，已结清显示破折号；不能 Number 重算账务。
- 日内分时图与近期净值图支持整块图表区域悬停/点按吸附最近 X 轴数据点（无需精确指向折线点），展示十字准星、高亮点与悬浮提示（时间、价格/净值、相对 0% 基准的涨跌百分比，靠近边界自动防溢出）。0% 基准线优先取服务端 `quote.prevClose`（缺失或基金净值曲线时回退为首点价格），并将基准价纳入纵轴范围确保 0% 基准线恒可见；右侧展示对应涨跌幅刻度并在靠近 `0.00%` 时自动避让。
- 个股详情页在匹配同币种账户后同步全局活跃账户并按目标账户拉取活动仓位缓存，活动仓位列表仅展示与当前账户（加载前与当前币种）一致的快照。停留在个股详情页通过顶栏切换全局账户时，按活动仓位排序（涨幅降序、无有效行情置后）自动跳转到目标账户第一个持仓详情（携带 `accountId` 与 `strategyId`），无持仓时跳回 `/dashboard`，并以请求序号防止连续切换竞态。
- 个股详情使用 `LotsRead.summary` 展示总持股数、持仓成本、已实现收益和总浮盈；页面不自行相加、换算收益率或用格式化值回写。切换账户/证券或批次加载失败时清空汇总，异步响应继续按范围与代次校验。
- 总浮盈为 null 时显示破折号：仍有剩余持仓时提示“暂无有效行情”，无剩余持仓时提示“暂无持仓”；有参考值但行情过期时保留数值并提示“参考浮盈 · 行情已过期”。`includeClosed` 只控制批次和结清明细，不改变汇总。
- 个股按市场和代码同时识别，匹配币种账户；重算确认绑定发起时的个股和账户，确认后状态变化必须放弃旧操作。
- 股数展示整数，不改变接口原始数量字符串；当前价3位，持仓总价值与 valuationStatus 一致，部分覆盖不可显示部分总值。
- 批次默认按买入股价从低到高排序（支持表头/移动端排序条切换价格升/降序与买入日期升/降序），短 ID 悬浮全值；桌面端将数量与含费单价合并为「股数/份额 / 单位成本」、成本与现值合并为「成本 / 现值」、浮盈收益率与止盈目标合并为「浮盈 / 止盈目标」（一列多行，浮盈保留涨跌色），并在独立「操作」列（及移动端卡片头部）提供持有中批次的「卖出」与「设置」按钮。点击「卖出」通过 `SellMatchDrawer` 的 `initialQty` 以纯字符串规范化方式（去除小数末尾冗余零）预填该批次 `remainingQty`，顶部「卖出配对」入口打开时清空预填值；清空显式止盈目标恢复继承，不保存投影副本。
- 开启“显示已结清”时，批次表下的“已结清买卖明细”表默认展示 `closedTradeDetails` 全部行，不要求逐批展开，也不增加逐批请求。显示批次短ID、买卖方向、成交时间、原始成交价、本批数量、含费买入金额/卖出净回款和卖出已实现盈亏；原始整笔成交量辅助标注。卖出主数量及金额必须使用服务端本批分摊，不复制整笔成交。关闭开关隐藏，切证券/账户清理旧明细，异步响应复用现有代次防护。
- 卖出显式 EQUAL，确认携带预览中的明确 lotId/matchedQty，输入变化立即失效。
- trades 主显示代码和名称，内部 ID 仅辅助 title；排序时间倒序。
- 有效买卖流水可编辑时间、数量、价格、四项费用和备注；账户、证券、策略和方向只读。表单用原始字符串和时间精度预填，未变字段不经展示格式器重写；PATCH 带原 revision，仅提交变化字段。取消不写、失败保留输入；保存成功后的列表读取失败不能误报保存失败。长表单在常见桌面高度保留可见的保存/取消操作，表单体内部滚动。
- SQLite 回读后的既有 `executedAt` 可能是无时区 ISO 字符串，服务端约定其含义为 UTC。编辑表单在输入边界为这种原始值补 `Z`，预填和“是否修改”必须使用同一基准；仅改备注时不提交时间，不能经 `Date.toISOString()` 截断微秒。用户实际更改时间时仍须提供时区，不扩大本次兼容到其他展示格式器。
- 持久化 `needsRefresh` 来自服务端；活动仓位受影响行与个股详情显示待核算提示及“刷新持仓”。Dashboard 顶层 `pendingRefreshScopes` 为无活动行的历史个股提供入口，不受隐藏已结清影响；账户汇总也提示尚待核算。
- 重算范围必须同时捕获账户、证券、策略；首页使用 Dashboard 快照账户与行策略，跳详情保留范围。确认期间切换或离页则放弃旧操作，同范围从打开确认起即防重。
- 成功重算后失效写前 GET 并重读，不能本地无条件设 `needsRefresh=false`；新编辑可能已经再次置真。重算失败与成功后的页面读取失败分别反馈；行情刷新/轮询不得清除账务标记。
- 编辑数量或价格后提示核对显式止盈计划，复用已有保留语义，不在前端擅自重估目标价或计划量。

## 4. 校验与状态矩阵

| 条件 | 界面行为 |
|---|---|
| lookup 外部失败 | 显示失败信息，仍可选择本地候选 |
| 日内 points 为空 | 空态，禁止伪造折线 |
| 指针在股价图区域内移动 | 自动吸附最近横坐标点，显示十字准星与时间/价格/涨跌幅提示，3 秒刷新不丢失悬停位置 |
| 全天高开或低开偏离昨收 | 纵轴纳入基准价，0% 基准虚线与 `0.00%` 标签始终在绘图区内可见 |
| 停留在个股页切换顶栏账户 | 跳转到目标账户涨幅排序后的第一个活动持仓详情；目标账户无持仓时跳转 `/dashboard` |
| 请求期间切股/账户/离页 | 旧代次响应丢弃，不重新安排轮询 |
| 个股汇总请求失败或切换范围 | 立即清空旧汇总，迟到响应不能写入 |
| `summary.unrealizedPnl=null` 且仍有持仓 | 总浮盈显示破折号并提示暂无有效行情 |
| `summary.unrealizedPnl=null` 且无剩余持仓 | 总浮盈显示破折号并提示暂无持仓 |
| 汇总有值但行情过期 | 保留服务端参考值并显示过期说明 |
| 切换显示已结清 | 四项汇总值不变，只切换批次和明细 |
| 继承目标没有批次记录 | 显示来源和估计价，不发 createTarget |
| 止盈输入无效 | 显示错误，不提交浮点或NaN |
| 重算确认框期间换证券 | 不发送旧确认到新证券 |
| 开启显示已结清 | 自动显示全部原始买入与全部有效卖出，时间倒序 |
| 关闭开关或切换证券/账户 | 隐藏或更换对应明细，不能残留其他范围记录 |
| 编辑后取消、保存失败或版本冲突 | 不误报成功，取消不写，失败保留输入并说明原因 |
| 无活动批次但范围待刷新 | 活动仓位区域及详情仍可刷新 |
| 重算失败 | 保留服务端待刷新提示和原投影，允许更正后重试 |
| 重算成功、后续 GET 失败 | 说明重算已完成但页面读取失败，不声称重算回滚 |
| 写前 GET 晚于写后返回 | 丢弃旧响应，不覆盖新状态与数值 |
| 旧 executedAt 无时区且只修改备注 | 允许保存；按 UTC 提示原时间，PATCH 不含 executedAt |
| 重算后 GET 在途时切换已结清条件 | 丢弃旧条件响应并立即按最新条件读取，不取消 POST、不误报读取失败 |

## 5. 正常、边界与错误示例

- 正常：全局10%，某股20%，批次无覆盖，列表显示“继承个股20%”；清空个股后显示全局10%。
- 汇总：部分卖出后只显示剩余数量/成本与全部有效卖出收益，总浮盈直接显示后端值；开关结清前后四项一致。
- 边界：零浮盈显示0.00及0.00%，缺失显示破折号，两者不同。
- 错误：setInterval 叠加3秒请求；表单预填继承值并将其直接保存为覆盖。
- 编辑：原价格 `10.123456`、原数量 `1.2345` 保持原始精度；只改备注不把时间截为分钟或把费用清零。
- 刷新：同股不同账户/策略各有状态，刷新 A 范围不操作 B；快速记账账户不能充当当前看板账户。

## 6. 必须测试

mocked Playwright 覆盖外部查名和失败、本地 ID创建、市值/三位股价/整数数量、倒序/短 ID/浮盈、三级止盈精确率与清空、3秒刷新/隐藏/离页/切路由、重算确认和代码名称。保留旧预览过期回归。运行 type-check、build、E2E；截图仅用mock数据，不向真实账本插入测试交易。

持仓汇总还须覆盖四项标签和值、结清开关前后数值不变、服务端过期行情参考值、缺行情破折号、无剩余持仓破折号与提示区分、涨跌色；切换账户/证券的迟到响应不得留下旧汇总。

结清明细覆盖开关默认全部可见/关闭隐藏、多次部分卖出最终结清、多个闭仓批次、跨批本批配对量与分摊金额、原始整笔量辅助显示、时间倒序及切股/账户后不残留旧记录。

编辑与刷新 mock E2E 覆盖完整精度、取消/失败、版本冲突、两处提示、空仓可见入口、行情刷新不清标记、确认取消和防重、账户/策略透传、切范围与迟到 GET、重算后 GET 在途切换已结清条件、重算成功后读取失败以及显式止盈提醒。时间 fixture 同时包含带 `Z`/偏移量和真实数据库回读的无时区微秒形式，不能全部使用人工规整后的理想响应；不向真实账本写入测试数据。

## 7. 错误与正确写法

```ts
// 错误：把10%作为小数率10发到服务端。
// targetReturnPct: form.targetReturnPct

// 正确：纯字符串移位，10变成0.1，避免浮点精度损失。
const targetReturnPct = percentInputToRate(form.targetReturnPct)
```

```ts
// 错误：直接使用格式化后的展示价覆盖原始事实，或凭重算响应自行清持久状态。
// patch.price = formatDecimal(trade.price, 3)
// scope.needsRefresh = false

// 正确：只比较并提交原始输入字段；重算后通过服务端读取确定最终标记。
// if (form.price !== trade.price) patch.price = form.price
// invalidateDashboard()
// await reload()
```

```ts
// 错误：前端把批次数量/金额相加，并把缺失行情兜底为0。
// const totalPnl = lots.reduce((sum, lot) => sum + Number(lot.unrealizedPnl ?? 0), 0)

// 正确：原子保存服务端汇总，只负责格式化与空值/过期状态展示。
holdingSummary.value = result.summary
```

## 8. 个股详情页 SSE 实时推送增量契约

- 进入/切换证券详情页后，通过 `quotesStore.watchSymbol('MARKET:CODE')` 登记临时订阅，离页或切换时自动释放。
- 通过 `projectLotsWithQuote(lots, holdingSummary, currentQuote)` 仅对 `status === 'OPEN'` 且有剩余数量的批次与总浮盈执行 `BigInt` 精确十进制实时派生，已结清批次与账务事实保持不变。
- 通过 `mergeQuoteIntoIntraday(intraday, liveQuote)` 对非 `nav` 曲线按分钟桶替换末点或追加新点（迟到旧包不倒退曲线）。
- 当 `quotesStore.isLive === true` 时关闭 3 秒 `intraday` 定时轮询并显示「实时推送」状态；SSE 不可用进入 `offline` 时平滑恢复 3 秒降级轮询。

## 9. 持仓批次按买入价格合并契约

### 9.1 适用范围

适用于个股详情（独立页与 PC 首页右栏内嵌详情）的「持仓批次」列表（`SecurityDetailPanel.vue`、`LotTable.vue`、`utils/lotMerge.ts`、`stores/preferences.ts`），以及后端 `GET /api/v1/securities/{id}/lots` 返回的 `purchasePrice` 字段。

### 9.2 签名

- `usePreferencesStore().mergeLotsByPrice`：布尔偏好，默认 `true`，持久化于 `localStorage` 键 `wing-trade:mergeLotsByPrice`；提供 `toggleMergeLotsByPrice()`。
- `LotSortField = 'price' | 'executedAt'`、`LotSortOrder = 'ascending' | 'descending'`、`buildLotDisplayRows(lots: Lot[], mergeByPrice: boolean, sortField: LotSortField = 'price', sortOrder: LotSortOrder = 'ascending'): LotDisplayRow[]`、`resolveLotBuyPrice(lot: Lot): string`（位于 `frontend/src/utils/lotMerge.ts`）。
- `LotTable.vue`：新增可选 prop `mergeByPrice?: boolean`（默认 `true`）；默认按 `sortField = 'price'`、`sortOrder = 'ascending'`（股价从低到高）排序，桌面端提供「单位成本 / 买入日期」可点击列头，移动端多于 1 行时显示紧凑排序条；`sell` 事件发出 `LotSellPayload`，`setTarget` 仍仅针对具体单条 `Lot` 发出。
- `SecurityDetailPanel.vue`：桌面端批次标题栏提供「按买入价合并」开关，移动端提供「按价合并」开关，透传 `:merge-by-price="preferences.mergeLotsByPrice"`。

### 9.3 契约

- **默认合并与分组键**：默认开启按买入价格合并；分组键为 `status + 规范化 6 位小数买入价`（优先使用后端返回的原始买入成交价 `lot.purchasePrice`，旧数据或缺失时回退 `lot.unitCost`）。`OPEN` 与 `CLOSED` 批次绝不混并。
- **精确聚合口径**：合并行使用 `BigInt` 精确十进制累加 `originalQty`、`originalCost`、`remainingQty`、`remainingCost` 与 `unrealizedPnl`（任一子批缺浮盈时合并行浮盈为 `null`），并按 `ROUND_HALF_UP` 计算加权含费均价（持有中用 `remainingCost / remainingQty`，已结清用 `originalCost / originalQty`）与合并收益率；严禁使用 JS `Number` 浮点累加。
- **单批无额外包装与默认股价升序**：分组内仅 1 笔批次时直接按原单批展示（`isMerged=false`，无合并标签与展开箭头）；列表无论合并或平铺模式，默认均使用 `BigInt` 精确十进制按买入股价（`buyPrice`）**从低到高**排序（无效价格始终置后；同价时持有中 `OPEN` 优先于已结清 `CLOSED`，再按买入时间倒序与 `id` 倒序）；点击「单位成本 / 买入日期」列头（移动端为排序条）可在价格升/降序与买入日期降/升序间切换；合并组内部子批次始终保持买入时间倒序，父行显示最近买入日期。
- **交互与展开**：
  - 桌面端通过 `el-table` 树形行（`row-key="rowKey"`、`tree-props="{ children: 'children' }"`）展示合并组，点击「合并 N 批」标签、「明细」按钮或展开箭头可展开查看原始子批次并对其独立设置止盈或单独卖出。
  - 移动端在卡片头部展示「合并 N 批 ▾/▴」按钮，点击在卡片内展开/收起子批次列表，且保持 390px 视口零横向溢出。
  - 点击合并行「卖出」将合并组总剩余数量预填至 `SellMatchDrawer`；显式批次止盈仍绑定单条 `lotId`，合并行不伪造虚拟 `lotId`，当子批含显式止盈时提示「含 N 批独立设置（展开查看）」，无显式覆盖且上级来源与收益率一致时展示继承规则。

### 9.4 校验与状态矩阵

| 条件 | 界面行为 |
|---|---|
| 首次进入或未存储偏好 | `mergeLotsByPrice=true`，默认按买入价格合并 |
| 两笔 `OPEN` 批次买入价相同、手续费不同（`unitCost` 不同） | 按 `purchasePrice` 合并为 1 行，展示买入价与加权含费均价 |
| `OPEN` 与 `CLOSED` 批次买入价相同且开启「显示已结清」 | 按状态隔离，分别展示，不混并 |
| 某买入价仅有 1 笔批次 | 按原单批行展示，保留短 ID 与「卖出 / 设置」按钮 |
| 点击合并行「卖出」 | 卖出抽屉预填合并总 `remainingQty` |
| 点击合并行「明细」/ 展开按钮 | 展开原始子批次，每条子批次可单独「卖出」或「设置」止盈 |
| 关闭「按买入价合并」开关 | 恢复全部批次按当前排序（默认股价从低到高）平铺展示，并持久化偏好 |
| 点击「股数/份额 / 单位成本」或「买入日期」排序表头 | 同一列正反切换，切换至价格列默认升序、切换至日期列默认降序 |

### 9.5 正常、边界与错误示例

- 正常：以 `10.000` 买入两笔（200 股含费均价 `10.025`、100 股含费均价 `10.050`），默认合并为 1 行（`合并 2 批`、剩 `300`、成本 `3,010.00`、买入价 `10.000`、含费均价 `10.033`）。
- 边界：同价多笔持有中批次均继承全局 `15%` 但因手续费差异导致各自目标估计价略不同时，合并行展示继承来源与 `15.00%`，不误显示其中某一批的目标估计价。
- 错误：直接按 `unitCost` 分组导致同价不同手续费的买入无法合并；或把 `OPEN` 与 `CLOSED` 批次合并导致数量和状态失真。

### 9.6 必须测试

- 单元测试（`frontend/e2e/lot_sort_and_xueqiu.unit.spec.ts`）覆盖 `buildLotDisplayRows` 的默认股价升序（合并与平铺一致）、同价持有中优先、合并组子批时间倒序、高精度小数比较及价格降序/日期排序切换。
- Playwright E2E（`frontend/e2e/lot_merge_by_price.spec.ts`）覆盖桌面端默认合并与低价优先排序、合并行卖出预填总数量、展开子批次、显示已结清不混并、关闭开关平铺，以及移动端卡片展开与零横向溢出。

### 9.7 错误与正确写法

```ts
// 错误：按含费单价 unitCost 分组并用 Number 浮点相加。
// const key = lot.unitCost
// const qty = group.reduce((s, l) => s + Number(l.remainingQty), 0)

// 正确：按状态 + 原始买入价（缺失回退 unitCost）分组，并使用 BigInt 精确十进制累加。
const buyPrice = resolveLotBuyPrice(lot)
const groupKey = `${lot.status}|${buyPrice}`
```

## 10. 买卖策略网格价格百分比展示与开关契约

### 10.1 适用范围

适用于个股详情（独立页与 PC 首页右栏内嵌详情）中的买卖策略网格组件（`SecurityStrategyCard.vue`、`utils/strategyPercent.ts`、`stores/preferences.ts`）。

### 10.2 签名

- `usePreferencesStore().showStrategyPercent`：布尔偏好，默认 `true`，持久化于 `localStorage` 键 `wing-trade:showStrategyPercent`；提供 `toggleShowStrategyPercent()`。
- `calcRelativePercent(targetPrice, basePrice): string | null`、`calcBuyVsCurrentPercent(buyPrice, currentPrice): string | null`、`calcSellVsBuyPercent(sellPrice, buyPrice): string | null`（位于 `frontend/src/utils/strategyPercent.ts`）。
- `SecurityStrategyCard.vue`：桌面端工具栏提供「显示百分比」开关，移动端头部操作栏提供「百分比」开关，均绑定 `preferences.showStrategyPercent`。

### 10.3 契约

- **计算口径**：
  - 买入价相对现价：`((buyPrice - currentPrice) / currentPrice) * 100`，展示文案为 `较现价 ±X.XX%`（负值表示买入价低于现价，需回调触达）。
  - 卖出价相对买入价：`((sellPrice - buyPrice) / buyPrice) * 100`，展示文案为 `较买价 ±X.XX%`（正值表示该档网格预期价差涨幅）。
- **格式化与颜色**：统一复用 `formatSignedPercent` 与 `trendClass`（全局红涨绿跌 `.up` / `.down` / `.neutral`）；绝对值小于 `1e-9` 的极小数归一化为 `'0'`，避免出现 `-0.00%`。
- **空值与开关行为**：任一参与计算的价格为空或非正数时返回 `null` 且不渲染百分比副行；当 `showStrategyPercent` 为 `false` 时隐藏全部百分比展示，仅保留纯价格。

### 10.4 校验与状态矩阵

| 条件 | 界面行为 |
|---|---|
| 首次进入或未存储偏好 | `showStrategyPercent=true`，默认显示百分比 |
| 买入价低于现价（如 9.50 vs 10.00） | 买入价下方显示绿色 `较现价 -5.00%` |
| 买入价高于现价（如 10.50 vs 10.00） | 买入价下方显示红色 `较现价 +5.00%` |
| 卖出价高于买入价（如 11.50 vs 10.00） | 卖出价下方显示红色 `较买价 +15.00%` |
| 实时现价缺失（`quote.lastPrice` 为空） | 不渲染「较现价」副行，不影响「较买价」展示 |
| 仅填卖出价未填买入价 | 不渲染「较买价」副行，不产生 `NaN`/`Infinity` |
| 关闭「显示百分比」/「百分比」开关 | 桌面端与移动端均隐藏百分比副行，并持久化偏好 |

### 10.5 正常、边界与错误示例

- 正常：现价 `10.00`、买入价 `9.50`、卖出价 `11.50`，展示 `较现价 -5.00%` 与 `较买价 +15.00%`。
- 边界：基金 4 位净值（`1.1234` → `1.2345`）正确输出 `+9.89%`；买入价等于现价时输出中性 `0.00%`。
- 错误：在模板内直接写 `(Number(row.sellPrice) - Number(row.buyPrice)) / Number(row.buyPrice)` 且未校验 `base <= 0`，导致单边档位显示 `Infinity%` 或 `NaN%`。

### 10.6 必须测试

- 单元测试（`frontend/e2e/strategy_percent.unit.spec.ts`）覆盖买入价 vs 现价（低/高/等）、卖出价 vs 买入价（高/低/四位净值）以及缺失/非正价格返回 `null` 的边界场景。

### 10.7 错误与正确写法

```ts
// 错误：未判空或未校验正数直接相除，单边策略行会产生 NaN/Infinity。
// const pct = ((Number(row.sellPrice) - Number(row.buyPrice)) / Number(row.buyPrice)) * 100

// 正确：通过纯函数统一解析正数、处理极小零值并返回可安全判空的百分比字符串。
const buyPct = calcBuyVsCurrentPercent(row.buyPrice, currentPriceNum.value)
const sellPct = calcSellVsBuyPercent(row.sellPrice, row.buyPrice)
```

## 11. 个股详情页回本卖出测算与匹配策略契约

### 11.1 适用范围

适用于个股详情（独立页与 PC 首页右栏内嵌详情）的「回本卖出」纯只读测算功能（`BreakevenSellDialog.vue`、`utils/breakevenSell.ts`、`SecurityDetailPanel.vue`）。仅做盘中减仓与解套参考，不触发服务端卖出记账。

### 11.2 签名

- `BreakevenSellStrategy = 'HIGHEST_LOSS_FIRST' | 'MAX_QTY'`（位于 `frontend/src/utils/breakevenSell.ts`）。
- `calculateBreakevenSell(options: BreakevenSellOptions): BreakevenSellResult`：
  - `options.strategy?: BreakevenSellStrategy`（工具函数默认 `'MAX_QTY'` 保持向后兼容）。
  - `result.strategy: BreakevenSellStrategy`（回显本次测算采用的策略）。
- `BreakevenSellDialog.vue`：弹窗内维护 `strategy = ref<BreakevenSellStrategy>('HIGHEST_LOSS_FIRST')`，通过「匹配策略」分段按钮实时切换「优先消高价」与「优先多卖」。

### 11.3 契约

- **容差与组合约束**：在模拟卖出价下将持有中批次按 `price - unitCost` 分为盈利批、平本批与亏损批，在 `[-toleranceRate, +toleranceRate]`（默认 `±1%`）盈亏率容差内求解同时包含盈利批与亏损批的可行组合；若全仓合计本身已在容差内则直接返回全仓清仓方案。
- **双策略匹配规则（全仓偏亏时生效）**：
  - `HIGHEST_LOSS_FIRST`（**优先消高价**，弹窗默认）：全取盈利批与平本批，亏损批按 `unitCost` **降序**（山顶高价批优先）贪心匹配；在 A 股 100 股离散步长下若最高价批单手超容差则顺延尝试次高价批，局部微调优先按高价亏损批字典序最大化核销数量；明细表中亏损批同步按成本降序展示。
  - `MAX_QTY`（**优先多卖**）：全取盈利批与平本批，亏损批按 `unitCost` **升序**（浅亏批优先）贪心匹配，最大化可卖总数量与回笼资金；明细表中亏损批按成本升序展示。
- **全仓偏盈行为**：全取所有亏损批与平本批，盈利批按成本降序（浅盈优先）填充；两种策略在此场景下结果一致。
- **市场步长**：A 股（`allowDecimalQty = false`）按 `lotStep = 100` 股取整，单批允许全额卖出含零股；美股与场外基金（`allowDecimalQty = true`）支持最多 4 位小数部分卖出。

### 11.4 校验与状态矩阵

| 条件 | 界面/算法行为 |
|---|---|
| 无 `OPEN` 批次 | `status = 'NO_OPEN_LOTS'`，提示无持仓批次 |
| 模拟卖出价为空或 `<= 0` | `status = 'INVALID_PRICE'`，提示输入有效模拟价 |
| 模拟价下全盈利 / 全亏损 | 分别返回 `NO_LOSS_LOTS` / `NO_PROFIT_LOTS`，展示整体浮盈率说明 |
| 离散步长下无法落入 `±1%` | 返回 `NO_SOLUTION`，提示微调模拟卖出价 |
| 全仓偏亏且切换「优先消高价 / 优先多卖」 | 实时重算并更新可卖数量、回笼金额、剩余持仓均价与配对明细顺序 |

### 11.5 正常、边界与错误示例

- 正常：现价 `10.00`，持仓 `100@8`、`200@11`、`100@12`；「优先消高价」配 `100@8 + 100@12`（卖 200 股，剩余均价 `11.00`）；「优先多卖」配 `100@8 + 200@11`（卖 300 股，剩余均价 `12.00`）。
- 边界：A 股 100 股步长下，最高价亏损批单手亏损过大导致无法在 `±1%` 内配平时，「优先消高价」不得直接判无解，应顺延匹配次高价亏损批。
- 错误：在「优先消高价」模式中仅以最低剩余均价作为全局比较指标，会导致算法倾向少卖低价盈利批而非核销高价亏损批。

### 11.6 必须测试

- 单元测试（`frontend/e2e/breakeven_sell.unit.spec.ts`）覆盖全仓偏亏下的「优先消高价」与「优先多卖」对比、A 股最高价批单手超容差顺延匹配、小数市场高价优先部分卖出、全仓偏盈、全仓直接命中、离散局部微调与五类边界状态。

### 11.7 错误与正确写法

```ts
// 错误：优先消高价模式只排序贪心，离散微调比较仍沿用 totalQty 优先，导致微调覆盖高价批核销结果。
// best = pickBetterSolution(best, candidate)

// 正确：传入按成本降序排列的高价亏损批 ID 列表，按高价核销字典序优先比较后再比较总数量与接近 0%。
best = pickBetterSolution(best, candidate, priorityLossLotIds)
```

## 12. 卖出配对最低优先与手动关联买入批次契约

### 12.1 适用范围

适用于卖出配对工作台（`SellMatchDrawer.vue`）、手动关联纯逻辑工具（`utils/manualSellMatch.ts`）以及个股详情页持仓批次卖出入口（`LotTable.vue`、`SecurityDetailPanel.vue`）。后端通过 `POST /api/v1/trades/sell/preview` 与 `POST /api/v1/trades/sell` 支持 `LOWEST_PRICE` / `EQUAL` 与显式 `matches`。

### 12.2 签名

- `ManualSellMatchItem = { lotId: string; matchedQty: string }`、`SellMatchMode = 'LOWEST_PRICE' | 'HIGHEST_PRICE' | 'EQUAL' | 'MANUAL'`（位于 `frontend/src/utils/manualSellMatch.ts`）。
- `LotTable.vue`：`sell` 事件发出 `LotSellPayload = { qty: string; matches: ManualSellMatchItem[] }`；单批次行传该批次，同价合并组传组内全部 `OPEN` 子批次。
- `SellMatchDrawer.vue`：可选 prop `initialMatches?: ManualSellMatchItem[]`；有非空 `initialMatches` 打开时自动进入 `MANUAL` 模式并预选对应批次，否则默认进入 `LOWEST_PRICE`（最低优先）模式。

### 12.3 契约

- **模式切换与防呆**：支持「最低优先 / 最高优先 / 自动等量配对 / 手动关联批次」四种模式切换，默认「最低优先」（按买入价从低到高、同价按最近买入优先顺次扣满）；「最高优先」按买入价从高到低、同价按最近买入优先顺次扣满；将 `mode` 与手动勾选指纹（`serializeManualSelectionsKey`）纳入 `PreviewInput.key`，任意模式切换、批次勾选、单批数量、总卖出量、价格、时间或费用变化均立即失效旧预览并禁用「确认卖出」。
- **精确十进制校验**：手动模式合计、差额与总量匹配校验全部使用 `BigInt` 4 位定点数（`QTY_SCALE = 4`），禁止使用 JS `Number` 相加（避免 `0.1 + 0.2 !== 0.3`）；A 股（`allowDecimalQty = false`）限制单批数量为整数，基金/美股支持最多 4 位小数。
- **快捷交互与自动转手动**：首次勾选批次默认填入该批可用量，输入数量自动勾选；提供单行「填满」、「同步为卖出数量」、「清空选择」；在自动预览（`LOWEST_PRICE` 或 `EQUAL`）结果区提供「转为手动调整」按钮，将自动配对结果直接带入手动模式微调。
- **重算边界提示**：手动模式明确提示「重新计算时将尽量保留已关联批次，若关联失效则按最低优先重新配对」。
- **移动端适配**：桌面端使用紧凑表格，移动端（`isMobile`）使用 `.m-manual-list` 卡片列表，保持零横向溢出。

### 12.4 校验与状态矩阵

| 条件 | 界面行为 |
|---|---|
| 顶部「卖出配对」入口打开 | 默认 `LOWEST_PRICE`（最低优先）模式，清空手动预选 |
| `LotTable` 单批或合并组点击「卖出」 | 自动切至 `MANUAL` 模式并预选对应批次与可用量，同步预填总卖出量 |
| 手动模式未选批次 / 单批超可用量 / 总量不匹配 | 前端 `ElMessage.warning` 拦截提示，不发无效预览请求 |
| 所选批次买入时间晚于当前填写卖出时间 | 批次行显示「晚于卖出时间」提示标签，最终校验以服务端为准 |
| 自动预览后点击「转为手动调整」 | 切至 `MANUAL` 模式并保留自动配对批次与数量，旧预览失效待重新预览 |

### 12.5 正常、边界与错误示例

- 正常：选中两批分别填 `0.1` 与 `0.2`，总卖出量 `0.3`，`BigInt` 定点校验精确通过并向 `/trades/sell/preview` 发送 `matches`。
- 边界：同价合并组含 2 笔 `OPEN` 批次（200 + 100），点击合并行「卖出」直接进入手动模式并勾选这 2 批（200、100）且总量为 `300`。
- 错误：用 `Number` 累加 `0.1 + 0.2` 与 `0.3` 做严格相等比较导致合法小数配对被误拦截；或切换模式后未失效旧 `preview` 导致提交错误批次。

### 12.6 必须测试

- 单元测试（`frontend/e2e/manual_sell_match.unit.spec.ts`）覆盖 4 位定点数解析/格式化、`filterSellableLots`、精确小数相加与非法拦截、预选与自动转手动截断、未来批次检测及选择指纹变化。

### 12.7 错误与正确写法

```ts
// 错误：仅把表单主字段纳入预览快照 key，修改手动勾选批次后仍可点击「确认卖出」。
// const key = JSON.stringify([form.qty, form.price, form.executedAt])

// 正确：将 matchMode 与手动勾选指纹纳入 PreviewInput.key，任一变更自动失效旧预览。
const manualKey = mode === 'MANUAL' ? serializeManualSelectionsKey(sellableLots.value, manualSelections.value) : ''
```

## 13. 个股详情页持仓批次下方交易明细列表契约

### 13.1 适用范围

适用于个股详情（独立页与 PC 首页右栏内嵌详情）中位于「持仓批次」下方、「买卖策略」上方的可折叠交易明细卡片（`SecurityTradeListCard.vue`、`SecurityDetailPanel.vue` 与 `api.trades`）。后端复用既有 `GET /api/v1/trades?accountId=...&securityId=...` 接口，不新增后端路由或表结构。

### 13.2 签名

- `api.trades(accountId?: string, securityId?: string): Promise<Trade[]>`（位于 `frontend/src/api/client.ts`）：可选透传 `securityId` 查询参数，向后兼容 `TradesPage.vue` 仅传 `accountId` 的既有调用。
- `SecurityTradeListCard.vue`：
  - Props：`securityId: string`、`accountId?: string`、`currency?: Currency | null`、`isFund?: boolean`、`securityLabel?: string`。
  - Emits：`mutated`（在编辑保存或撤销交易成功后通知父组件同步刷新持仓批次）。
  - Expose：`reload(): Promise<void>`（供父组件在买入、卖出或重算后联动刷新）。

### 13.3 契约

- **默认收起与按需懒加载**：组件初始状态为 `expanded = false`；收起状态下不发起 `GET /api/v1/trades` 请求，避免拖慢个股详情首屏及影响未 mock `/trades` 的既有场景。首次展开或数据失效后展开时按 `accountId + securityId` 拉取交易流水。
- **排序与 10 条分页**：按成交时间 `executedAt` 降序、同时间按 `id` 降序排列；固定每页 10 条（`PAGE_SIZE = 10`）。桌面端使用 `el-pagination`（`layout="total, prev, pager, next"`），移动端使用紧凑「上一页 / 当前页/总页数 / 下一页」翻页条，确保 `360px ~ 430px` 视口零横向溢出。
- **筛选与范围切换防串台**：支持按买卖方向（全部/买入/卖出）筛选并立即重置页码至第 1 页；切换 `accountId` 或 `securityId` 时推进请求代次、清空旧数据并归位页码，迟到响应一律丢弃。
- **写操作双向联动**：复用 `EditTradeDialog` 编辑与 `api.voidTrade` 撤销流水，成功后发出 `mutated` 刷新父级持仓批次；父级发生买入、卖出或重算时调用 `reload()`（已展开则即时重拉，收起则仅标记失效待下次展开加载）。

### 13.4 校验与状态矩阵

| 条件 | 界面行为 |
|---|---|
| 首次进入个股详情页 | 卡片默认收起，`aria-expanded="false"`，不请求 `/api/v1/trades` |
| 点击「展开 ▾」 | 按当前 `accountId` 与 `securityId` 拉取明细，每页展示 10 条 |
| 总条数超过 10 条（如 25 条） | 分 3 页展示（10 / 10 / 5），翻页保持时间倒序 |
| 切换方向筛选或切换证券/账户 | 页码重置为第 1 页；切换证券/账户立即清空旧数据并丢弃在途旧响应 |
| 收起状态下父级完成买入或卖出 | 仅失效缓存标记，不后台发请求；下次展开时加载最新流水 |
| 移动端 `390x844` 展开并翻页 | 紧凑卡片列表 + 底部翻页条，`scrollWidth <= innerWidth` |

### 13.5 正常、边界与错误示例

- 正常：某标的在当前账户有 25 笔成交，首屏收起零请求；展开后第 1 页显示最新 10 笔，第 2 页显示中间 10 笔，第 3 页显示最早 5 笔。
- 边界：当前账户下该标的尚无成交时，展开显示「暂无交易明细」且不渲染分页器；删除/撤销导致当前页超出总页数时自动回退至末页。
- 错误：在组件 `onMounted` 时直接拉取 `/trades`，导致默认收起仍产生多余网络请求并破坏未 mock `/trades` 的详情页测试。

### 13.6 必须测试

- Playwright E2E（`frontend/e2e/security_trade_list.spec.ts`）使用 mocked API 覆盖：桌面端默认收起零请求、展开按 `accountId + securityId` 请求、25 条流水每页 10 条翻页（10 / 10 / 5）与收起隐藏；移动端 `390x844` 展开、翻页与零横向溢出。

### 13.7 错误与正确写法

```ts
// 错误：默认收起时仍在挂载阶段主动发请求，或使用未按 securityId 过滤的全账户流水。
// onMounted(() => { void api.trades(props.accountId) })

// 正确：仅在展开且当前范围尚未加载时按 accountId + securityId 懒加载，并用代次防串台。
function toggleExpanded(): void {
  expanded.value = !expanded.value
  if (expanded.value && !hasLoadedCurrentScope.value) {
    void loadTrades()
  }
}
```

## 14. 编辑卖出流水修改关联买入批次契约

### 14.1 适用范围

适用于个股交易明细卡片（`SecurityTradeListCard.vue`）及全量流水页（`TradesPage.vue`）共用的交易编辑弹窗（`EditTradeDialog.vue`），配合后端 `GET /api/v1/trades` 返回 `matches` 与 `PATCH /api/v1/trades/{id}` 可选提交 `matches`。

### 14.2 签名

- `TradeMatchItem` 与 `Trade.matches?: TradeMatchItem[]`、`TradeUpdate.matches?: Array<{ lotId: string; matchedQty: string }>`（位于 `frontend/src/api/types.ts`）。
- `EditTradeDialog.vue`：当 `trade.side === 'SELL'` 时调用 `api.lots(trade.securityId, true, trade.accountId, trade.strategyId)` 加载全部买入批次（含 `OPEN` 与 `CLOSED`），并按 `trade.matches` 预选当前关联批次。

### 14.3 契约

- **含已结清批次可选**：历史卖出关联的买入批通常已结清，候选列表必须传 `includeClosed=true` 展示该范围全部买入批，并显示「持有中 / 已结清」状态与「剩余 / 原始」数量。
- **仅变更时提交 `matches`**：通过规范化后的 `serializeMatchSelections` 签名与打开时的 `initialMatchSignature` 对比；用户未改动关联批次时 `PATCH` 不携带 `matches` 字段，保持既有纯字段更正语义（若仅改卖出数量且未改关联，重算时自动清空旧配对并回退最低优先）。
- **前端精确校验与防呆**：修改关联批次后提交前使用 `BigInt` 4 位定点数校验至少选 1 批、非未来批次、每批 `<= originalQty`、A 股为整数且总关联量严格等于当前表单卖出数量；提供「同步到成交数量」与「恢复原关联」快捷操作。
- **与重算联动**：保存后后端持久化新 `TradeMatch`（标记 `MANUAL`）并置 `needsRefresh=true`，前端提示用户执行「重新计算」刷新各买入批次剩余量与收益。

### 14.4 校验与状态矩阵

| 条件 | 界面行为 |
|---|---|
| 编辑买入交易 | 不展示关联买入批次区块，`PATCH` 不传 `matches` |
| 编辑卖出交易且未修改关联批次 | 预显原关联批次，提交时 `PATCH` 不携带 `matches` |
| 编辑卖出交易并修改关联批次，总量匹配 | `PATCH` 携带 `matches`，保存后标待刷新，重算保留新关联 |
| 修改关联批次但总量不符 / 选未来批次 / 超原始量 | 弹窗顶部展示错误提示，拦截提交并保留输入 |
| 移动端编辑卖出交易 | 使用紧凑卡片列表展示买入批次，无横向溢出 |

### 14.5 正常、边界与错误示例

- 正常：卖出 `100` 股原关联 `16.5` 批次，编辑时改选 `16.8` 批次并保存，随后点击「重新计算」，`16.5` 批恢复剩余量、`16.8` 批扣减 `100` 股并按新成本重算收益。
- 边界：原关联批次已结清（`remainingQty = 0`），编辑弹窗仍展示该批次并允许调减或改关联至其他买入批。
- 错误：仅拉取 `includeClosed=false` 导致已结清的原关联批次无法显示和编辑；或未修改关联批次也强行传 `matches`，在仅改卖出数量时误拦正常编辑。

### 14.6 必须测试

- 后端集成测试（`backend/tests/integration/test_trade_edit_refresh.py`）覆盖 `GET /trades` 返回 `matches`、等值提交不升版、修改 `matches` 后重算保留并更新余额与收益，以及买入交易/空列表/总量不符/未来批次 422 拦截；前端通过 `vue-tsc --noEmit && vite build` 类型与构建校验。

### 14.7 错误与正确写法

```ts
// 错误：编辑卖出时只拉取 OPEN 批次，导致已结清的原关联批次消失。
// await api.lots(trade.securityId, false, trade.accountId, trade.strategyId)

// 正确：传 includeClosed=true 拉取完整历史买入批次，并仅在关联签名变化时提交 matches。
await api.lots(trade.securityId, true, trade.accountId, trade.strategyId)
if (trade.side === 'SELL' && matchesModified.value) {
  payload.matches = validated.matches
}
```

## 15. 个股详情页多周期股价图（分时 / 日K / 周K / 月K / 季K）契约

### 15.1 适用范围

适用于个股详情（独立页、PC 首页右栏内嵌与移动端）的股价图区域（`SecurityDetailPanel.vue`、`IntradayChart.vue`、`KlineChart.vue`、`utils/kline.ts` 与 `api.securityChart`）。

### 15.2 契约

- **周期切换与防串台**：股票/ETF/指数支持 `分时 | 日K | 周K | 月K | 季K`（默认 `分时`），切换周期推进 `chartGeneration` 丢弃迟到响应，切换证券重置回 `分时`；场外基金（`OF`）保持既有「盘中估算 / 历史净值」切换，不显示股票 K 线 Tab。
- **轮询与实时联动**：`分时` 保留 SSE 实时合并与离线 3 秒轮询；切换至 `日K / 周K / 月K / 季K` 时停止 3 秒轮询，K 线视图通过 `mergeQuoteIntoKlineBars` 将 SSE 实时有效报价同步更新至末根同周期 K 线的收盘/最高/最低价。
- **渲染组件**：`分时` 沿用 `IntradayChart.vue`；`日K / 周K / 月K / 季K` 由基于 `lightweight-charts` 的 `KlineChart.vue` 渲染红涨绿跌蜡烛、MA5/MA10/MA20 均线与底部成交量副图，支持缩放/平移、`ResizeObserver` 自适应与防溢出中文悬浮详情卡；移动端 390×844 保持 5 列紧凑 Tab 且零横向溢出。

## 16. 个股交易 CSV 批量导入契约

### 16.1 适用范围

适用于个股详情面板（`SecurityDetailPanel.vue`）及总览页快速记账（`DashboardPage.vue`，支持查找尚未创建的外部候选证券自动建档后直接导入）的桌面端与移动端「导入交易」入口、`TradeCsvImportDialog.vue` 弹窗、`utils/tradeCsv.ts` 解析与模板工具，以及 `api.previewImportTrades` / `api.importTrades`。

### 16.2 契约

- **表头与示例**：默认标准表头为 `成交时间,买卖方向,成交价格,成交数量,备注`（兼容常见中英文别名与可选费用覆盖列 `佣金,印花税,过户费,其他费用`）。弹窗内展示必填/可选表头说明与按标的类别（A股/美股/基金）生成的示例 CSV，提供下载 UTF-8 BOM `.csv` 模板、复制示例、填入示例、上传 `.csv` 文件与粘贴文本。
- **匹配策略与费率试算**：整批统一选择「最低优先（默认）」或「最高优先」，通过后端 `preview` 接口试算自动费率（CNY 非基金个股按账户费率计算，CSV 非空费用列优先覆盖，USD/基金默认 0）与卖出配对结果；将 `securityId + accountId + strategyId + matchingMethod + rawCsv` 纳入 `previewSignature`，文本或策略变更后自动失效旧预览（切换策略时若本地无格式错自动重新试算），禁止提交过期试算。
- **移动端适配**：弹窗宽度 `isMobile ? '94vw' : '880px'`，移动端采用 2 列汇总网格与 `.m-import-list` 紧凑卡片，保证 390×844 视口零横向溢出。
- **清空个股交易流水**：`SecurityDetailPanel.vue` 在桌面端「持仓批次」操作栏与移动端操作区提供「清空流水」危险按钮，经 `ElMessageBox.confirm` 二次确认并校验切股/切账户代次后调用 `api.clearSecurityTrades`，清空成功后同步刷新批次、交易明细与总览快照。

## 17. 个股详情页跳转雪球外部行情契约

### 17.1 适用范围

适用于个股详情面板（`SecurityDetailPanel.vue` 桌面端独立页、PC 首页右栏内嵌详情及移动端独立详情）以及外部链接构造工具（`frontend/src/utils/externalLinks.ts`）。

### 17.2 签名

- `buildXueqiuUrl(market?: string | null, symbol?: string | null): string | null`（位于 `frontend/src/utils/externalLinks.ts`）。

### 17.3 契约

- **各市场 URL 规范**：统一规范化 `market` 与 `symbol` 首尾空白并转大写，使用 `encodeURIComponent` 编码路径段：
  - A 股（`SH` / `SZ` / `BJ`）：`https://www.xueqiu.com/S/{MARKET}{SYMBOL}`（例如 `SZ:300342` → `https://www.xueqiu.com/S/SZ300342`、`SH:600519` → `https://www.xueqiu.com/S/SH600519`）；
  - 美股（`US`）：不拼接 `US` 前缀，直接输出 `https://www.xueqiu.com/S/{SYMBOL}`（例如 `US:AAPL` → `https://www.xueqiu.com/S/AAPL`）；
  - 场外开放式基金（`OF`）：自动补 `F` 前缀（已有 `F` 不重复拼接），输出 `https://www.xueqiu.com/S/F{SYMBOL}`（例如 `OF:110011` → `https://www.xueqiu.com/S/F110011`）。
- **双端展示与安全属性**：桌面端通过 `<el-button tag="a" class="xueqiu-link-btn" target="_blank" rel="noopener noreferrer">` 渲染在详情头部工具栏；移动端通过 `<a class="m-xueqiu-link" target="_blank" rel="noopener noreferrer">` 内联展示在标题代码行（`.m-detail-title-row`），无需展开「操作 ▾」即可一键直达且保持 360px~430px 零横向溢出。

### 17.4 校验与状态矩阵

| 条件 | 界面/函数行为 |
|---|---|
| `SZ:300342` / `SH:600519` / `BJ:830799` | 返回 `https://www.xueqiu.com/S/SZ300342` 等，渲染「雪球 ↗」新标签页链接 |
| `US:AAPL`（含小写或空格） | 返回 `https://www.xueqiu.com/S/AAPL`（无 `US` 前缀） |
| `OF:110011` 或 `OF:F110011` | 返回 `https://www.xueqiu.com/S/F110011`（不重复拼 `FF`） |
| `market` 或 `symbol` 为空 | `buildXueqiuUrl` 返回 `null`，界面不渲染无效链接 |

### 17.5 正常、边界与错误示例

- 正常：在 `SZ:300342` 详情页点击「雪球 ↗」，新标签页打开 `https://www.xueqiu.com/S/SZ300342`。
- 边界：在移动端 `390x844` 查看长名称股票时，`.m-detail-title-row` 允许换行且不造成横向溢出。
- 错误：统一按 `MARKET + SYMBOL` 拼接导致美股生成 `https://www.xueqiu.com/S/USAAPL`（雪球 404），或漏写 `rel="noopener noreferrer"`。

### 17.6 必须测试

- 单元测试（`frontend/e2e/lot_sort_and_xueqiu.unit.spec.ts`）覆盖 `SZ`/`SH`/`BJ`/`US`/`OF`（含 `F` 幂等）与空值边界。
- Playwright E2E（`frontend/e2e/lot_merge_by_price.spec.ts`）断言桌面端 `.detail-head .xueqiu-link-btn` 与移动端 `.m-xueqiu-link` 的 `href` 与 `target="_blank"` 属性。

### 17.7 错误与正确写法

```ts
// 错误：未区分美股与场外基金格式，美股拼上 US 前缀会在雪球 404。
const url = `https://www.xueqiu.com/S/${market}${symbol}`
```

```ts
// 正确：统一通过 buildXueqiuUrl 按市场规则构造并校验空值。
const xueqiuUrl = computed(() =>
  buildXueqiuUrl(security.value?.market ?? normalizedMarket.value, security.value?.symbol ?? normalizedSymbol.value),
)
```

## 18. A 股图表叠加沪深300与相关性展示契约

### 18.1 适用范围

适用于个股详情面板（`SecurityDetailPanel.vue`）、分时图（`IntradayChart.vue`）、多周期 K 线图（`KlineChart.vue`）、基准对齐与相关性工具（`utils/benchmark.ts`）、前端基准缓存（`utils/benchmarkCache.ts`）以及偏好存储（`stores/preferences.ts`）。

### 18.2 签名

- `usePreferencesStore().showBenchmarkOverlay`：布尔偏好，**默认 `true`**，持久化于 `localStorage` 键 `wing-trade:showBenchmarkOverlay`；提供 `toggleShowBenchmarkOverlay()`。
- `api.benchmarkIntraday(symbol = 'SH:000300')`、`api.benchmarkChart(period, symbol = 'SH:000300')`（位于 `frontend/src/api/client.ts`）。
- `supportsAshareBenchmark`、`toPeriodBucketKey`、`alignBenchmarkBars`、`calculatePearsonCorrelation`、`calculateKlineCorrelation`、`calculateIntradayCorrelation`、`computeExcessPct`、`formatCorrelationSummary`（位于 `frontend/src/utils/benchmark.ts`）。
- `fetchBenchmarkIntradayCached`、`fetchBenchmarkChartCached`、`clearBenchmarkCache`（位于 `frontend/src/utils/benchmarkCache.ts`）。

### 18.3 契约

- **适用范围**：仅对 `SH` / `SZ` / `BJ` 市场且自身非 `SH:000300` 的证券展示「叠加沪深300」开关并加载基准数据；美股（`US`）与场外基金（`OF`）不展示开关也不发起基准请求。
- **分时图同涨跌幅叠加**：`IntradayChart.vue` 基于各自昨收（缺失回退首点价）将个股与沪深300换算为相对涨跌幅，共用右侧 `%` 轴与 `0.00%` 基准虚线，纵轴范围合并囊括双方极值；顶部图例显示沪深300点位、涨跌幅与日内分钟收益率相关性 `r`，悬浮 Tooltip 同步显示沪深300点位/涨跌及相对超额涨跌（个股 - 指数）。
- **K 线图独立隐藏轴叠加与动态相关性**：`KlineChart.vue` 对 `日K / 周K / 月K / 季K` 均通过独立隐藏 `priceScaleId: 'benchmark'`（`autoScale: true`、`scaleMargins: { top: 0.08, bottom: 0.28 }` 避开成交量）叠加松石青虚线（`#0d9488`、`LineStyle.Dashed`、`lineWidth: 2`），避免弹性差异将大盘压成直线；严格以个股 `bars` 为主时间轴过滤停牌日，周/月/季 K 按自然周/月/季归桶对齐；监听 `subscribeVisibleLogicalRangeChange` 实时重算当前可视区间周期收益率皮尔逊相关系数 `r`（严禁用价格序列直接算伪相关），并在 `disposeChart()` 时取消订阅防泄漏。
- **前端缓存与静默降级**：通过 `benchmarkCache.ts` 单飞缓存基准数据（切股免重复请求）；分时图开启叠加时仅在页面可见期安排 20 秒低频刷新，切页/切周期/关闭开关/卸载时立即清理定时器；基准接口异常或返回空序列时静默降级，绝不阻断或延迟个股主图渲染，不弹错误告警。
- **双端零溢出**：桌面端开关位于图表周期 Tab 旁，移动端位于周期 Tab 下方独立紧凑行 `.m-benchmark-toggle`，确保 `390x844` 视口零横向溢出。

### 18.4 校验与状态矩阵

| 条件 | 界面/函数行为 |
|---|---|
| 打开 A 股（非 `SH:000300`）详情 | 默认开启叠加，分时与日/周/月/季 K 均显示沪深300虚线与相关性 |
| 打开 `US` 美股、`OF` 基金或 `SH:000300` 本身 | 不渲染叠加开关，不请求基准接口 |
| 关闭「叠加沪深300」并刷新页面 | 即时隐藏基准线与图例，刷新后仍保持关闭 |
| 个股某交易日停牌或周 K 期末早于指数 | 以个股 `bars` 为主轴过滤停牌日，周/月/季 K 按自然周期桶对齐落到个股日期 |
| 缩放/平移 K 线可视区间 | 顶部相关系数 `r` 按可视索引窗口动态重算；样本不足或零方差显示 `—` 不出 `NaN` |
| 基准接口返回 500 或空数组 | 静默隐藏基准线与基准图例，个股主图正常显示且无告警横幅 |

### 18.5 正常、边界与错误示例

- 正常：A 股 8 根日 K 与沪深300同涨同跌，日 K 顶部显示 `相关 r=+1.00 · 强正相关`，关闭开关后立即隐藏。
- 边界：个股周三停牌（周 K 日期 `2026-12-02`）与沪深300（周 K 日期 `2026-12-04`）均归桶到周一 `2026-11-30`，仍成功匹配且时间坐标落在 `2026-12-02`。
- 错误：直接把沪深300全量日期写入 `benchmarkSeries.setData(...)` 导致个股停牌日出现 K 线空白断层；或直接用收盘价而非涨跌幅计算相关性导致趋势伪相关。

### 18.6 必须测试

- 单元测试（`frontend/e2e/benchmark.unit.spec.ts`）：覆盖 A 股白名单市场判断、日/周/月/季周期归桶、停牌过滤与期末偏移匹配、正/负相关与零方差/样本不足边界、可视区切片重算、日内分钟相关性与超额涨跌。
- Playwright E2E（`frontend/e2e/benchmark_overlay.spec.ts`）：覆盖桌面端默认叠加与开关持久化、日K相关性展示、美股/场外基金隐藏、基准失败静默降级，以及移动端 `390x844` 零横向溢出。

### 18.7 错误与正确写法

```ts
// 错误：直接把指数原始日期塞给 Lightweight Charts，停牌日会在个股 K 线中制造断层。
benchmarkSeries.setData(benchmarkBars.map((b) => ({ time: b.date, value: Number(b.close) })))
```

```ts
// 正确：以个股 bars 为主时间轴按周期桶对齐，并按可视区收益率计算皮尔逊相关系数。
const aligned = alignBenchmarkBars(props.bars, props.benchmarkBars, props.period)
benchmarkSeries.setData(aligned.points as LineData<Time>[])
```
