# 个股交易 CSV 批量导入与最高优先匹配策略 技术设计

## 1. 架构与模块边界

本需求横跨后端领域层、应用服务层、API 路由层及前端类型/工具/弹窗组件，遵循「后端为唯一账务与费率计算权威，前端负责 CSV 解析、模板交互与预览展示」的职责边界：

```mermaid
flowchart LR
    UI["TradeCsvImportDialog.vue"] --> Parser["tradeCsv.ts (CSV 解析 / 模板 / 示例)"]
    UI --> PreviewAPI["POST /api/v1/securities/{id}/trades/import/preview"]
    UI --> CommitAPI["POST /api/v1/securities/{id}/trades/import"]
    PreviewAPI --> ImportSvc["TradeImportService (只读内存试算)"]
    CommitAPI --> ImportSvcCommit["TradeImportService (单事务原子写入)"]
    ImportSvc --> FeeSvc["AccountFeeService (Decimal 费率计算)"]
    ImportSvc --> MatchSvc["MatchingService (LOWEST_PRICE / HIGHEST_PRICE)"]
    ImportSvcCommit --> FeeSvc
    ImportSvcCommit --> LedgerSvc["TradeLedgerService.buy / .sell (commit=False)"]
    LedgerSvc --> MatchSvc
```

## 2. 后端设计

### 2.1 新增 `HIGHEST_PRICE` 匹配策略
- **`backend/app/domain/enums.py`**：
  - `MatchingMethod` 新增 `HIGHEST_PRICE = "HIGHEST_PRICE"`。
- **`backend/app/services/matching.py`**：
  - `MatchingService.auto_preview` 允许集合加入 `MatchingMethod.HIGHEST_PRICE`。
  - 排序逻辑与 `LOWEST_PRICE` 对称：
    ```python
    if matching_method == MatchingMethod.HIGHEST_PRICE:
        # 价格从高到低优先，同价按最近买入优先（稳定排序先按时间降序再按价格降序）。
        ordered = sorted(eligible, key=_lot_sort_key, reverse=True)
        ordered = sorted(ordered, key=_lot_price_key, reverse=True)
    ```
  - 新增便捷类方法 `highest_price_preview(...)`。
- **`backend/app/services/recalculate.py`**：
  - `_resolve_preserved_method` 已通过 `MatchingMethod(raw)` 解析枚举，自动兼容 `HIGHEST_PRICE`；确认单测覆盖重建保留 `HIGHEST_PRICE` 的既有配对。
- **数据库兼容性**：
  - `trade_matches.matching_method` 列定义为 `String(16)`，`HIGHEST_PRICE` 长度为 13，无需 Alembic 迁移。

### 2.2 后端账户费率计算服务
- **新增 `backend/app/services/account_fees.py`**（或在 `accounting.py` 中集中导出，独立模块职责更清晰）：
  - `calculate_account_trade_fees(account: Account, security: Security, side: TradeSide, qty: Decimal, price: Decimal) -> AccountFeeCalculation`
  - 规则与 `frontend/src/utils/accountFees.ts` 逐项一致：
    - 适用条件：`account.currency == "CNY"` 且非场外基金（`security.market.upper() != "OF"` 且 `security.security_type.upper() != "FUND"`）。
    - `gross = round_qty(qty) * round_price(price)`（保留原始精确乘积，避免中间二次舍入差异，与前端 `grossValue = parsedQty.value * parsedPrice.value` 一致）。
    - 佣金：若 `commission_rate > 0` 且 `side` 匹配 `commission_side`，计算 `raw = gross * commission_rate`，取 `max(raw, commission_min)` 后 `quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)`，最终按 `round_amount` 规整为 4 位小数（如 `5.0000`）。
    - 印花税：若 `stamp_duty_rate > 0` 且 `side` 匹配 `stamp_duty_side`，计算 `raw = gross * stamp_duty_rate` 后 `quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)`，规整为 4 位小数。
    - 不可用时返回 `applicable=False, commission=Decimal("0.0000"), stamp_duty=Decimal("0.0000")`。
  - 显式覆盖合并函数 `resolve_import_trade_fees(...)`：
    - 对每行输入：`commission` / `stamp_duty` 若为 `None` 则取自动计算值并标记 `commission_auto=True` / `stamp_duty_auto=True`；若显式传入（非 `None`）则用 `round_amount` 规整并标记 `*_auto=False`。
    - `transfer_fee` / `other_fee` 若为 `None` 则默认为 `Decimal("0.0000")`。

### 2.3 个股交易批量导入服务与接口契约
- **新增 Schema（`backend/app/api/schemas/trade.py`）**：
  - `TradeImportRowInput(APIModel)`：
    - `row_number: int = Field(ge=1)`（原始 CSV 行号，用于精准报错定位）
    - `executed_at: AwareDateTime`
    - `side: TradeSide`
    - `price: Decimal = Field(gt=0, allow_inf_nan=False)`
    - `qty: Decimal = Field(gt=0, allow_inf_nan=False)`
    - `commission: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)`
    - `stamp_duty: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)`
    - `transfer_fee: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)`
    - `other_fee: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)`
    - `memo: str | None = Field(default=None, max_length=500)`
  - `TradeImportRequest(APIModel)`：
    - `account_id: str | None = None`
    - `strategy_id: str | None = None`
    - `matching_method: MatchingMethod = MatchingMethod.LOWEST_PRICE`（仅允许 `LOWEST_PRICE` 或 `HIGHEST_PRICE`）
    - `rows: list[TradeImportRowInput] = Field(min_length=1, max_length=500)`
- **API 端点（`backend/app/api/v1/router.py`）**：
  1. `POST /api/v1/securities/{security_id}/trades/import/preview`（状态码 `200`，严格只读不写库）
     - 返回结构：
       ```json
       {
         "canImport": true,
         "accountId": "...",
         "securityId": "...",
         "strategyId": "...",
         "currency": "CNY",
         "matchingMethod": "HIGHEST_PRICE",
         "feeAutoApplicable": true,
         "summary": {
           "totalCount": 4,
           "buyCount": 2,
           "sellCount": 2,
           "totalFees": "20.1500",
           "realizedPnl": "312.4000",
           "endingQty": "100.0000"
         },
         "errors": [
           { "rowNumber": 5, "code": "INSUFFICIENT_LOT_QTY", "message": "第 5 行卖出数量 200 超过当前可用持仓 100" }
         ],
         "items": [
           {
             "rowNumber": 2,
             "orderIndex": 1,
             "executedAt": "2026-01-05T10:30:00+08:00",
             "side": "BUY",
             "qty": "100.0000",
             "price": "10.500000",
             "grossAmount": "1050.0000",
             "commission": "5.0000",
             "stampDuty": "0.0000",
             "transferFee": "0.0000",
             "otherFee": "0.0000",
             "feesTotal": "5.0000",
             "commissionAuto": true,
             "stampDutyAuto": true,
             "memo": "首批建仓",
             "realizedPnl": null,
             "matches": []
           }
         ]
       }
       ```
     - 说明：预览接口遇到业务行级错误（时间早于已有交易、A股小数股数、卖出超可用持仓等）时，返回 `200` 且 `canImport: false` + 完整 `errors` 列表，方便前端一次性展示所有行级错误而不中断渲染；若请求本身越权/账户不存在/币种不匹配/非法匹配策略，则按既有规范返回 404/422。
  2. `POST /api/v1/securities/{security_id}/trades/import`（状态码 `201`，单一 `begin_write` 写事务）
     - 重新校验所有规则（含时间追加约束与 A 股整数校验），若有错误直接抛出 `ValidationError` / 对应领域异常（422）并回滚事务。
     - 生成本次统一的 `import_batch_id = str(uuid4())`。
     - 按排序后顺序逐笔调用 `TradeLedgerService(session, actor=actor).buy(..., source=TradeSource.IMPORT, import_batch_id=import_batch_id, commit=False)` 与 `.sell(..., matching_method=payload.matching_method, source=TradeSource.IMPORT, import_batch_id=import_batch_id, commit=False)`。
     - 事务全部成功后 `finish_write(session, True)`，通知 `_notify_quote_hub_scope(session)`，返回 `{ "importBatchId": ..., "importedCount": ..., "buyCount": ..., "sellCount": ..., "trades": [...] }`。

### 2.4 `TradeImportService` 核心逻辑（`backend/app/services/trade_import.py`）
1. **A 股整数股数校验**：
   - 当标的为 CNY 非基金股票（`market not in {"US", "OF"}` 且 `security_type != "FUND"`）时，检查 `round_qty(row.qty) == round_qty(row.qty).to_integral_value()`，否则记录行级错误。
2. **排序规则**：
   - `(assume_utc(row.executed_at), 0 if row.side == TradeSide.BUY else 1, row.row_number)`。
3. **仅追加时间约束校验**：
   - 查询当前 `(account_id, security_id, strategy_id)` 下全部 `status == ACTIVE` 的已有交易，找出最大 `executed_at`（记为 `latest_dt`）以及该时刻是否存在 `SELL` 交易（记为 `has_sell_at_latest`）。
   - 对每条导入行：
     - 若 `row_utc < latest_dt` → 报错：`第 X 行成交时间早于当前标的已有最新交易时间（...），仅支持追加模式导入`。
     - 若 `row_utc == latest_dt` 且 `has_sell_at_latest` 且 `row.side == TradeSide.BUY` → 报错：`第 X 行买入时间与已有最新卖出时间相同，可能改变既有配对顺序，请调整时间晚于最新交易`。
4. **内存模拟重放（Preview）**：
   - 读取当前开放周期内的全部未结清 `Lot`（预加载 `buy_trade`），构造内存 `SimpleNamespace` 副本列表（与现有 `_preview_allocations` 同模式，确保预览零写库）。
   - 按排序顺序遍历：
     - `BUY`：计算费用和 `AccountingService.calculate_buy`，向内存副本追加一个虚拟 `Lot`（`id=f"import-row-{row.row_number}"`，`buy_trade=SimpleNamespace(price=calc.price, executed_at=row.executed_at, qty=calc.qty)`，`created_at` 递增以保持稳定序）。
     - `SELL`：计算费用和 `AccountingService.calculate_sell`，调用 `MatchingService.auto_preview` + `MatchingService.allocate`（传入 `matching_method`），若抛出 `InsufficientLotQtyError` 等异常则记录行级错误并标记后续无法继续准确配对（或跳过该行并收集错误）。
     - 若内存开放周期内所有 `Lot.remaining_qty == 0`，将当前内存周期置空，下一笔 `BUY` 自然开启新周期，完全模拟 `TradeLedgerService` 的多周期行为。

## 3. 前端设计

### 3.1 类型与 API 客户端
- **`frontend/src/api/types.ts`**：
  - `MatchingMethod` 新增 `'HIGHEST_PRICE'`。
  - 新增 `TradeImportMatchingMethod = 'LOWEST_PRICE' | 'HIGHEST_PRICE'`。
  - 新增 `TradeImportRowPayload`、`TradeImportPreviewError`、`TradeImportPreviewMatch`、`TradeImportPreviewItem`、`TradeImportPreviewRead`、`TradeImportCommitRead`。
- **`frontend/src/api/client.ts`**：
  - 新增 `previewImportTrades(securityId, payload)` 与 `importTrades(securityId, payload)`。

### 3.2 手动卖出抽屉同步支持「最高优先」
- **`frontend/src/utils/manualSellMatch.ts`**：
  - `SellMatchMode` 扩展为 `'LOWEST_PRICE' | 'HIGHEST_PRICE' | 'EQUAL' | 'MANUAL'`。
- **`frontend/src/components/SellMatchDrawer.vue`**：
  - 配对方式 `el-radio-group` 增加 `<el-radio-button value="HIGHEST_PRICE">最高优先</el-radio-button>`。

### 3.3 CSV 解析与模板工具（`frontend/src/utils/tradeCsv.ts`）
- 实现标准 RFC-4180 兼容的轻量 CSV 解析器（支持双引号字段、转义双引号 `""`、逗号/制表符兼容处理、UTF-8 BOM 剥离、忽略纯空行）。
- 导出常量与函数：
  - `TRADE_CSV_HEADER_LINE = '成交时间,买卖方向,成交价格,成交数量,备注'`
  - `TRADE_CSV_OPTIONAL_HEADERS = ['佣金', '印花税', '过户费', '其他费用']`
  - `buildSampleTradeCsv(options: { isFund: boolean; isUS: boolean }): string`：按标的类别生成贴合实际的示例 CSV（例如 A 股 100 股整数买卖示例、美股/基金小数示例，展示多笔不同价格买入 + 卖出以便直观体验最低优先/最高优先差异）。
  - `downloadTradeCsvTemplate(symbol: string, content: string): void`：带 UTF-8 BOM（`\uFEFF`）触发浏览器下载 `.csv`。
  - `parseTradeCsv(rawText: string, options: { allowDecimalQty: boolean }): ParsedTradeCsvResult`：
    - 识别首行表头并映射中英文别名；缺失必填列时给出明确表头错误。
    - 逐行校验时间、方向、价格、数量、可选费用与备注，收集全部行级解析错误（标注原始行号，1-based 含表头行）。
    - 时间解析统一规范为带 `+08:00` 的北京时间 ISO-8601 字符串（`YYYY-MM-DD` 补齐 `15:00:00+08:00`）。

### 3.4 个股交易 CSV 导入弹窗（`frontend/src/components/TradeCsvImportDialog.vue`）
- **交互布局（兼顾桌面与移动端 `useViewport`）**：
  1. **上下文摘要栏**：展示当前标的、当前账户及费率摘要（复用 `formatAccountFeeSummary(targetAccount)`，美股/基金提示「无自动费率配置，费用列留空默认 0」）。
  2. **匹配策略选择**：`el-radio-group` 单选「最低优先（默认）」「最高优先」，切换后若已有合法解析结果自动重新触发服务端预览试算。
  3. **表头说明与示例区**：
     - 展示必填表头与可选表头标签，折叠或紧凑展示示例 CSV 代码块。
     - 操作按钮：**下载 CSV 模板**、**复制示例**、**填充示例到输入框**（便于快速试用）、**上传 CSV 文件**（`<input type="file" accept=".csv,text/csv">`）。
  4. **CSV 文本输入区**：支持文件读入回显与直接粘贴编辑，修改后提供「试算预览」按钮（或防抖自动/手动触发预览，避免每次敲字发请求；推荐：文件上传/填充示例/切换匹配策略时立即触发试算预览，手动编辑文本时点击「解析并试算」按钮或失焦/防抖触发，且保证预览输入与当前文本+策略一致才允许提交，避免过期预览提交）。
  5. **错误与试算预览区**：
     - 本地 CSV 解析错误与服务端业务校验错误统一以 `el-alert` 列表展示，精确到原始 CSV 行号。
     - 试算成功后展示汇总指标（总笔数、买/卖笔数、自动算出的总费用、预计已实现收益、导入后期末持仓）以及明细表（序号、原始行号、成交时间、方向、价格、数量、佣金[自动/指定]、印花税[自动/指定]、其他费用、卖出配对摘要/预计盈亏）。
  6. **底部操作**：`取消`、`确认导入（N 笔）`（仅当无本地错误、服务端预览 `canImport === true` 且未过期时可用）。
- **接入 `SecurityDetailPanel.vue`**：
  - 桌面端工具栏与移动端操作区新增「导入交易」按钮（位于「录入买入」旁，`:disabled="!security || !accountId"`）。
  - 导入成功后触发 `reloadLots(true)`，自动刷新持仓批次、交易明细卡片与首页缓存。

## 4. 权衡与兼容性

- **预览与提交一致性**：前端在提交前绑定 `previewSignature`（文本内容 + 匹配策略 + 账户 ID），文本或策略变动后自动清空旧预览，防止用户看到旧试算却提交了新数据。
- **不引入第三方 CSV 依赖**：后端接收结构化 JSON 行列表（已由前端完成 CSV 文本拆分与编码处理），既避免 multipart 编码兼容坑，又让后端接口天然可被自动化测试和 API 客户端直接调用；前端自研 RFC-4180 轻量解析器零额外包体积且易于单测。
- **零数据库迁移与安全回滚**：不改表结构，不触碰 `ledger.db`；如需回滚只需还原代码提交，已通过导入写入的数据本身完全符合既有 `Trade`/`Lot`/`TradeMatch` 账务不变量。
