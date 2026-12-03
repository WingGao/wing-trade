# 活动仓位展示与排序契约

## 1. 适用范围

适用于双端共享的活动仓位列表组件 `ActivePositionList.vue`（用于首页 `DashboardPage.vue` PC/移动端以及独立详情页 `SecurityDetailPage.vue` PC 左侧切换栏），以及 PC 端首页右侧联动的 `SecurityDetailPanel.vue`。

## 2. 签名

- `ActivePositionList` 接收 `positions: DashboardPosition[]`、`totalOpenPositions: number`、`currency: Currency | null`、`accountId?: string`、`loading?: boolean`、`showWatchlist?: boolean`（默认 `true`）、`activeKey?: string | null`、`pendingScopes?: PositionRefreshScope[]`、`unlistedScopes?: PositionRefreshScope[]`，发出 `select(position)`、`recalculate(scope)` 与 `update:showWatchlist(value)` 事件（支持 `v-model:show-watchlist` 绑定 `preferences.showWatchlist`）。
- `App.vue` 暴露全局非阻塞刷新提示 `.global-refresh-indicator`（`pointer-events: none`），由 `Boolean(auth.user) && !isPublicRoute && (ledgerStore.loading || watchlistStore.loading)` 驱动。
- 后端 `GET /api/v1/dashboard` 与 `GET /api/v1/securities/{id}/lots`（`summary`）均提供 `lastSellPrice`、`lastSellExecutedAt`、`vsLastSellPct`；口径为当前账户 + 证券 + 策略下全部历史有效卖出（`ACTIVE` `SELL`）的最近一笔（跨持仓周期）。
- `valuation.ts` 的 `projectDashboardWithQuotes()` 与 `projectLotsWithQuote()` 在 SSE 实时推流更新现价时使用 `BigInt` 精确十进制重算 `vsLastSellPct`。

## 3. 契约

- **双端统一三列布局**：左列为 `证券 / 持仓`（代码、名称、数量与加权均价），中列为 `总市值 / 浮盈`（总市值、总浮盈额与浮盈率、低批剩余数量与低批浮盈额），右列带左竖分割线并纵向对齐四行：`现价`（最新价 + 当日涨跌幅，悬停显示报价更新信息 tooltip）、`低批`（最低价批次买入价 + 相对涨跌幅）、`上卖`（上次卖出价 + 相对涨跌幅，无卖出显示 `暂无卖出` 与 `—`）、`20日振`（近 20 个已收盘交易日平均振幅，右对齐无符号中性色两位百分数，无数据或场外基金显示 `—`，悬停提示统计口径与截止日期）。
- **筛选、显示关注与搜索**：顶部提供 `全部 / ★ 关注 / 低批盈利 / 低于上卖 / 浮亏仓位` 五个带数量角标的筛选标签、本地 `代码 / 名称` 搜索框，以及标题栏右侧 `.ap-head-actions` 内的 `显示关注`（`.ap-watchlist-btn`）与 `紧凑`（`.ap-compact-btn`）按钮（历史已结清仓位由页面顶栏 `显示已结清` 开关统一控制，列表内不再提供 `显示已清仓` 开关，页面顶栏不再放置 `显示关注 / 关注` 开关）：
  - **`★ 关注` 标签常驻**：无论当前账户是否存在关注标的或是否关闭 `显示关注`，`★ 关注` 标签始终展示（空时角标为 `0`，切换后展示「暂无关注标的」）；
  - **`显示关注` 作用域**：`DashboardPage.vue` 与 `SecurityDetailPage.vue` 始终以 `mergePositionsWithWatchlist(..., true)` 传入完整关注数据；`showWatchlist` **仅控制 `全部` 标签是否包含空仓关注标的（`isWatchlistOnly`）** 及 `全部` 标签角标计数，不影响 `★ 关注` 标签展示与计数，也不隐藏已持仓且已关注的仓位；
  - 当页面开启 `显示已结清` 传入已清仓标的时，列表中仍展示 `已清仓` 徽标与历史已实现收益，标题计数补充 `· N 个已清仓`，按总市值排序时作为缺失值置后；
  - `低批盈利`：`lowestPriceGroup.unrealizedPnl > 0`；
  - `低于上卖`：同时满足 `vsLastSellPct < 0`（有效现价低于上次卖出价）**且** `lastSellPrice < lowestPriceGroup.purchasePrice`（上次卖出价严格小于低批买入价），任一数值缺失或非有限数字均不命中；
  - `浮亏仓位`：`unrealizedPnl < 0`。
- **非阻塞刷新与全局提示**：`ActivePositionList.vue` 不得在卡片根节点使用会阻断交互的 `v-loading="loading"` 遮罩（改用 `:aria-busy="loading"` 表达无障碍状态），数据刷新期间保留旧快照并允许用户继续点击行、切换筛选标签、搜索、排序、切换紧凑或显示关注；刷新进度统一由 `App.vue` 的全局悬浮提示 `.global-refresh-indicator`（「数据刷新中」，`pointer-events: none`、`role="status"`）在 PC/移动端顶部展示，不拦截任何交互且不产生横向溢出。
- **五维正反排序**：默认按「现价（当日涨跌幅 `quote.changePct`）」降序；表头「总市值」「浮盈」「现价」「低批」「上卖」5 个标题均可独立点击正反切换排序（无“取消排序”第三态，**表头不增加振幅排序**），任意排序维度与方向下缺失值始终排在末尾。
- **PC 端主从联动与 URL Hash 导航**：PC 端首页右侧空余区域直接内嵌 `SecurityDetailPanel` 展示当前选中仓位的个股详情，选中态以 `route.hash` 为单一事实源（格式 `#MARKET:SYMBOL`，同证券多策略时为 `#MARKET:SYMBOL@<strategyId>`）；当存在 URL hash 时按全量仓位（含空仓关注）匹配，确保在 `★ 关注` 标签下即使关闭 `显示关注` 也能联动右栏；未带 hash 或 hash 未命中时，按 `全部` 标签当前可见范围（关闭 `显示关注` 时排除 `isWatchlistOnly`）回退排序第一只持仓。点击其他仓位使用 `router.push` 写入 hash 以支持浏览器前进/后退；点击当前已展示的默认仓位或切换全局账户清空 hash 时使用 `router.replace`，避免产生无效后退步；右侧写入操作完成后同步刷新左侧仓位快照。

## 4. 校验与状态矩阵

| 条件 | 界面行为 |
|---|---|
| 行情有效 | 显示实时总价值、三位现价、涨幅和“实时”标签 |
| 行情过期 | 保留参考总价值与现价，状态显示“已过期”，提示中保留报价来源和时间 |
| `quote=null` 或 `lastPrice=null` | 状态显示“不可用”，总价值不得补 0 |
| `changePct=null` 或非数字 | 该行不参与涨幅大小比较，固定在有效行之后 |
| 默认排序 | 按 `changePct` 降序 |
| 点击列头 | 在升序和降序之间切换，不取消涨幅排序 |
| 数据刷新 | 全局顶部浮现非阻塞「数据刷新中」（`pointer-events: none`），活动仓位无 `.el-loading-mask` 遮罩，旧数据保持可操作；新快照到达后沿用当前排序方向，不恢复后端原始顺序 |
| 当前账户无关注标的 | `★ 关注` 标签仍常驻显示且角标为 `0`，点击后显示「暂无关注标的」 |
| 关闭「显示关注」（`.ap-watchlist-btn`） | 仅 `全部` 标签隐藏 `isWatchlistOnly` 空仓关注行并更新 `全部` 计数；`★ 关注` 标签角标与列表不受影响，点击关注项仍可写入 `#MARKET:SYMBOL` 并联动右栏 |
| `vsLastSellPct < 0` 且 `lastSellPrice < lowestPriceGroup.purchasePrice` | 命中“低于上卖”筛选条件并计入角标 |
| `vsLastSellPct < 0` 但 `lastSellPrice >= lowestPriceGroup.purchasePrice`（或缺失任一价格） | 不命中“低于上卖”筛选条件 |
| PC 端点击左侧其他仓位 | `router.push` 写入 `#MARKET:SYMBOL`（多策略附 `@strategyId`），右栏切换并可浏览器前进/后退 |
| 直接访问 `/dashboard#MARKET:SYMBOL` | 数据加载后自动定位并高亮对应仓位；未命中或格式非法时回退默认排序首项 |
| 切换全局账户 | 若当前存在 hash，使用 `router.replace` 清空旧账户残留 hash |

## 5. 正常、边界与错误示例

- 正常：持仓 `600` 股、现价 `7.890`、涨幅 `+2.50%`，第一行显示总价值，第二行显示 `¥ 7.890  +2.50%  实时`。
- 边界：涨幅为 `0` 的持仓仍属于有效值，应先于缺行情持仓；缺行情持仓始终最后。
- 边界：总价值为 `0` 时显示 `¥ 0.00`，不能显示破折号；`lastPrice=null` 才显示不可用状态。
- 边界：“低于上卖”需同时满足 `现价 < 上卖` 与 `上卖 < 低批`（例如现价 `71.45`、上卖 `75.80`、低批 `76.50` 命中；现价 `248.60`、上卖 `264.50`、低批 `242.00` 因上卖不小于低批不命中；`lastSellPrice === lowestPriceGroup.purchasePrice` 或缺低批/缺上卖均不命中）。
- 边界：关闭「显示关注」后，`全部` 标签仅展示持仓（含同时已关注的持仓）和已开启的已清仓行，不展示空仓关注行；但切换到 `★ 关注` 标签时，所有空仓关注行与已关注持仓行均正常可见并可点击联动。
- 边界：后台或手动刷新在途时，活动仓位仍可切换选中股票、切换筛选标签与紧凑模式；刷新结束后全局「数据刷新中」提示自动消失。
- 错误：在 `DashboardPage.vue` 里按 `preferences.showWatchlist` 提前过滤空仓关注数据，导致关闭「显示关注」后 `★ 关注` 标签也丢失空仓关注标的。
- 错误：在 `ActivePositionList.vue` 根容器上使用 `v-loading="loading"`，导致每次刷新行情或轮询时遮罩阻断用户操作旧数据。
- 错误：点击列头后出现第三种“取消排序”状态，导致刷新后顺序不稳定。
- 错误：为了显示总价值把格式化后的金额字符串转换后回写持仓成本。

## 6. 必须测试

- Playwright 断言两个表头为“持仓”“当前总价值”。
- Playwright 断言总价值与现价位于不同行，第二行同时包含现价、涨幅和“实时”标签。
- hover 状态标签后出现“报价更新信息”，并包含行情来源及报价/获取时间。
- 使用至少三条持仓验证默认降序、点击列头升序，以及缺行情持仓在两种方向下均位于末尾。
- 验证最低价批次第二行 DOM 文本为 `2批150股1,200.00`，视觉间距由 CSS 提供。
- `active_positions_last_sell.spec.ts` 断言“低于上卖”筛选及角标同时校验 `vsLastSellPct < 0` 与 `lastSellPrice < lowestPriceGroup.purchasePrice`（覆盖命中项与仅 `现价 < 上卖` 但 `上卖 >= 低批` 的排除项）。
- `active_positions_last_sell.spec.ts` 断言 PC 端点击仓位后 URL 写入 `#MARKET:SYMBOL`，浏览器 `goBack()` / `goForward()` 可准确切换右栏股票，且直接访问 `/dashboard#MARKET:SYMBOL` 可自动选中对应仓位。
- `active_positions_last_sell.spec.ts` 断言活动仓位卡片内不再包含「显示已清仓」按钮，顶栏「显示已结清」仍可控制已清仓行展示；断言顶栏不再包含「显示关注」，活动仓位「紧凑」旁存在「显示关注」按钮且仅控制「全部」标签是否含空仓关注，「★ 关注」标签在 0 条与关闭开关时始终可见；同时覆盖刷新期间全局展示「数据刷新中」、无 `.el-loading-mask` 且列表交互不被阻断，以及 PC 与移动端查找外部证券后直接一键收藏、取消收藏与移动端零横向溢出。
- 运行 `pnpm run type-check`、相关 Playwright 用例和 `pnpm run build`。

## 7. 错误与正确写法

```ts
// 错误：缺行情时用 0 参与排序，导致不可用持仓混入有效涨幅。
const change = Number(position.quote?.changePct ?? 0)
```

```ts
// 正确：无效涨幅显式返回 null，并在比较器中将无效行固定放在末尾。
function positionChangeValue(position: DashboardPosition): number | null {
  const value = Number(position.quote?.changePct)
  return Number.isFinite(value) ? value : null
}
```

```vue
<!-- 错误：活动仓位把报价来源和时间常驻铺在价格下方。 -->
<QuoteBadge :quote="row.quote" />

<!-- 正确：传入总价值与紧凑模式，由 QuoteBadge 统一处理两行展示和 hover 提示。 -->
<QuoteBadge :quote="row.quote" :display-value="currentPositionValue(row)" compact />
```

```ts
// 错误：“低于上卖”仅判断 vsLastSellPct < 0，会把上卖价高于低批买入价的仓位也筛进来。
function isBelowLastSell(position: DashboardPosition): boolean {
  const diffPct = parseFiniteNumber(position.vsLastSellPct)
  return diffPct !== null && diffPct < 0
}
```

```ts
// 正确：“低于上卖”同时校验现价低于上次卖出价，且上次卖出价严格小于低批买入价。
function isBelowLastSell(position: DashboardPosition): boolean {
  const diffPct = parseFiniteNumber(position.vsLastSellPct)
  if (diffPct === null || diffPct >= 0) return false
  const lastSellPrice = parseFiniteNumber(position.lastSellPrice)
  const lowestPurchasePrice = parseFiniteNumber(position.lowestPriceGroup?.purchasePrice)
  return lastSellPrice !== null && lowestPurchasePrice !== null && lastSellPrice < lowestPurchasePrice
}
```

```ts
// 错误：在父页面直接按 showWatchlist 丢弃空仓关注行，导致“关注”标签也看不到空仓关注标的。
const positions = computed(() =>
  mergePositionsWithWatchlist(dashboard.value?.positions ?? [], projectedWatchlist.value, preferences.showWatchlist),
)
```

```ts
// 正确：父页面始终全量合并关注数据，由 ActivePositionList 在 filterTab === 'all' 时按 showWatchlist 过滤。
const positions = computed(() =>
  mergePositionsWithWatchlist(dashboard.value?.positions ?? [], projectedWatchlist.value, true),
)
// ActivePositionList.vue
if (filterTab.value === 'all' && !props.showWatchlist && pos.isWatchlistOnly) return false
```

```vue
<!-- 错误：在活动仓位卡片挂载 v-loading 遮罩，刷新数据期间阻断用户操作旧列表。 -->
<section class="ap-card" v-loading="loading" aria-label="活动仓位">

<!-- 正确：列表仅标记 aria-busy，不阻断交互；由 App.vue 展示 pointer-events: none 的全局“数据刷新中”提示。 -->
<section class="ap-card" :aria-busy="loading" aria-label="活动仓位">
```

## 8. 总览页查找股票直接收藏契约

### 8.1 适用范围

适用于总览页（`DashboardPage.vue` PC 端快速记账卡片与移动端 `.m-quick-trade`）的股票查找结果列表、选中证券操作栏，以及关注状态库（`stores/watchlist.ts`）。

### 8.2 签名

- `useWatchlistStore().findBySymbol(market?: string | null, symbol?: string | null): WatchlistItem | undefined`：按规范化 `MARKET:SYMBOL` 匹配当前账户已关注标的（兼容外部查名结果尚未携带本地 `id` 的场景）。
- `useWatchlistStore().add / update / remove`：内部通过 `isCurrentAccount(targetAccountId)` 校验仅在目标账户与当前本地缓存 `accountId` 一致时才回写 `items`，防止跨币种账户收藏污染当前账户列表。
- `DashboardPage.vue`：提供 `ensureSecurity(candidate)`、`resolveWatchAccount(candidate)` 与 `toggleCandidateWatchlist(candidate)`。

### 8.3 契约

- **不收起结果、一步到位收藏**：查找结果每一行采用容器（`.security-result-row` / `.m-security-result-row`）包裹兄弟按钮：左侧为选中证券按钮（`.security-option` / `.m-security-option`），右侧为独立收藏按钮（`.security-watch-btn` / `.m-security-watch-btn`，展示 `☆ 收藏` / `★ 已收藏`）。点击收藏不收起搜索结果列表，支持连续收藏多只标的；选中证券后操作栏亦提供同等收藏/取消收藏按钮。
- **外部候选自动建档与防重提交**：外部查名返回的候选证券若缺失 `id`，收藏时先调用 `ensureSecurity(candidate)`（`POST /api/v1/securities`）登记本地证券并将新 `id` 回写至 `securityResults`，再调用 `watchlistStore.add`；按 `MARKET:SYMBOL` 维度加锁 `togglingWatchKeys` 防止双击重复提交。
- **多币种账户归属**：`resolveWatchAccount` 优先归属当前活跃账户；若标的币种与当前账户不匹配且存在同币种账户，则归属至对应币种账户并通过 `crossAccountWatchedMap` 维护本次会话态与提示（切换全局账户时清空该临时映射），避免污染当前视图列表。
- **可访问性与既有选择器兼容**：右侧收藏按钮禁止在 `aria-label` 中拼接证券代码或名称，确保 `getByRole('button', { name: /SH:600519/ })` 等定位仍唯一命中左侧选中按钮；移动端行内使用 `flex: 1 1 auto; min-width: 0` 与 `flex: 0 0 auto; white-space: nowrap` 保持 360px~430px 视口零横向溢出。

### 8.4 校验与状态矩阵

| 条件 | 界面行为 |
|---|---|
| 外部候选无 `id`，点击 `☆ 收藏` | 先 `POST /securities` 建档并回写 `id`，再 `POST /watchlist`，按钮变为 `★ 已收藏` 且立即以「空仓关注」显示在活动仓位列表 |
| 已收藏标的再次点击 `★ 已收藏` | 调用 `DELETE /watchlist/{securityId}` 取消收藏，按钮恢复 `☆ 收藏` 并移除空仓关注行 |
| 当前账户为 CNY，收藏 USD 标的且存在 USD 账户 | 写入 USD 账户关注列表，提示「已收藏到对应账户」，不污染当前 CNY 活动仓位列表 |
| 关闭「显示关注」开关时在当前账户收藏 | 正常写入并提示可在「关注」标签查看或开启「显示关注」 |
| 收藏请求在途 | 仅当前行按钮置 `disabled` 与处理中文案，不影响其他结果行 |

### 8.5 正常、边界与错误示例

- 正常：在 A 股账户查找 `600036`（外部查名无 `id`），点击行尾 `☆ 收藏`，自动建档并加入关注，活动仓位即时出现 `SH:600036 招商银行` 空仓关注行且 `★ 关注` 筛选角标 `+1`。
- 边界：同标的已在当前账户持仓并已关注，查找结果中即使外部查名未带 `id`，也通过 `findBySymbol` 直接渲染为 `★ 已收藏`。
- 错误：在 `<button class="security-option">` 内部嵌套收藏 `<button>`，或在收藏按钮 `aria-label` 中写入 `收藏 SH:600519`，导致 HTML 嵌套非法或破坏按代码匹配选中按钮的定位语义。

### 8.6 必须测试

- `active_positions_last_sell.spec.ts` 覆盖 PC 端与移动端查找外部股票直接收藏、取消收藏、选中后操作栏收藏以及 375×812 移动端零横向溢出。

### 8.7 错误与正确写法

```vue
<!-- 错误：在收藏按钮 aria-label 拼接代码，导致按代码查找按钮产生歧义；或跨账户写入直接 upsertLocal。 -->
<button type="button" :aria-label="`收藏 ${security.market}:${security.symbol}`">☆ 收藏</button>
```

```vue
<!-- 正确：兄弟按钮结构、收藏按钮保持简洁文案，且 store 校验账户一致后才回写本地缓存。 -->
<div class="security-result-row">
  <button class="security-option" type="button" @click="chooseSecurity(security)">
    <strong>{{ security.market }}:{{ security.symbol }}</strong>
    <span>{{ security.name ?? '名称不可用' }}</span>
  </button>
  <button
    type="button"
    :class="['security-watch-btn', { 'is-active': isCandidateWatched(security) }]"
    :aria-pressed="isCandidateWatched(security)"
    @click="toggleCandidateWatchlist(security)"
  >
    {{ isCandidateWatched(security) ? '★ 已收藏' : '☆ 收藏' }}
  </button>
</div>
```
