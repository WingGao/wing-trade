# 账户级交易流水批量导入 技术设计

## 1. 架构与模块边界

沿用既有单标的 CSV 导入的「前端负责 CSV 文本解析、模板与预览展示，后端作为证券解析、费率计算、配对模拟与事务写入唯一权威」分层设计，复用 `TradeImportService`、`AccountFeeService`、`MatchingService` 与 `TradeLedgerService`：

```mermaid
flowchart LR
    TradesPage["TradesPage.vue (桌面/移动端)"] --> Dialog["AccountTradeCsvImportDialog.vue"]
    Dialog --> CsvUtil["tradeCsv.ts (账户级解析 / 模板 / 示例)"]
    Dialog --> PreviewAPI["POST /api/v1/accounts/{accountId}/trades/import/preview"]
    Dialog --> CommitAPI["POST /api/v1/accounts/{accountId}/trades/import"]
    PreviewAPI --> ImportSvc["TradeImportService.preview_account (只读)"]
    CommitAPI --> ImportSvcCommit["TradeImportService.commit_account (单事务)"]
    ImportSvc --> Resolver["SecurityImportResolver (本地 + 外部查名 + 号段规则)"]
    ImportSvc --> CoreSim["共享单标的模拟核心 (_simulate_security_rows)"]
    ImportSvcCommit --> Resolver
    ImportSvcCommit --> CreateSec["事务内幂等创建缺失 Security"]
    ImportSvcCommit --> LedgerSvc["TradeLedgerService.buy / .sell (commit=False)"]
    CoreSim --> FeeSvc["AccountFeeService"]
    CoreSim --> MatchSvc["MatchingService"]
```

## 2. 后端设计

### 2.1 请求 Schema（`backend/app/api/schemas/trade.py`）
- 新增 `AccountTradeImportRowInput(APIModel)`（`extra="forbid"`）：
  - `row_number: int = Field(ge=1, strict=True)`
  - `symbol: str = Field(min_length=1, max_length=64)`
  - `market: str | None = Field(default=None, max_length=16)`
  - `security_name: str | None = Field(default=None, max_length=120)`
  - `executed_at: AwareDateTime`
  - `side: TradeSide`
  - `price: Decimal = Field(gt=0, allow_inf_nan=False)`
  - `qty: Decimal = Field(gt=0, allow_inf_nan=False)`
  - `commission: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)`
  - `stamp_duty: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)`
  - `transfer_fee: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)`
  - `other_fee: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)`
  - `memo: str | None = Field(default=None, max_length=500)`
- 新增 `AccountTradeImportRequest(APIModel)`（`extra="forbid"`）：
  - `strategy_id: str | None = None`
  - `matching_method: MatchingMethod = MatchingMethod.LOWEST_PRICE`（校验仅允许 `LOWEST_PRICE` / `HIGHEST_PRICE`）
  - `rows: list[AccountTradeImportRowInput] = Field(min_length=1, max_length=2000)`
- 在 `backend/app/api/schemas/__init__.py` 同步导出。

### 2.2 标的解析器（`backend/app/services/trade_import.py` 内封装或同目录清晰拆分）
定义只读值对象 `ResolvedImportSecurity`：
- `market: str`（`SH` / `SZ` / `BJ` / `OF` / `US`）
- `symbol: str`（规范大写代码，不含市场前缀）
- `name: str`
- `security_type: str`（`STOCK` / `ETF` / `FUND` 等）
- `existing_security: Security | None`（已建档为 ORM 实例，未建档为 `None`）
- `is_new: bool`

解析流程 `_resolve_account_row_securities(account, rows, external_lookup)`:
1. **解析单行原始代码与市场**：
   - 支持 `SH:600519`、`600519.SH`、`SZ:000001`、`OF:005827`、`US:AAPL` 等前缀/后缀拆解。
   - 若同时提供 `row.market` 与代码中的市场标识且不一致 → 记录行级错误 `SECURITY_MARKET_CONFLICT`。
   - 若显式市场不在 `MARKET_CURRENCY` 中 → 记录行级错误 `UNSUPPORTED_MARKET`。
   - 若拆解后代码为空 → 记录行级错误 `INVALID_SYMBOL`。
2. **按 `(explicit_market, symbol)` 去重缓存解析**：
   - **优先匹配本地库**：一次查询所有涉及 `symbol` 的本地 `Security` 记录。
     - 若有 `explicit_market`：匹配 `(explicit_market, symbol)`；找到后校验 `currency_for_market(sec.market) == account.currency`（不符则记 `CURRENCY_MISMATCH`）。
     - 若无 `explicit_market`：在本地所有 `sec.symbol == symbol` 记录中过滤与 `account.currency` 匹配的标的：
       - 恰好 1 条 → 命中已有证券。
       - 大于 1 条 → 记 `AMBIGUOUS_SECURITY`（列出候选项，提示补充市场前缀或市场列）。
       - 0 条但存在其他币种的本地记录 → 若代码同时不像目标币种格式，稍后报 `CURRENCY_MISMATCH`。
   - **本地未命中时调用外部查名（可注入 `external_lookup: Callable[[str], list[SecurityCandidate]] | None`）**：
     - 生产路由在 `settings.quote_provider != "mock"` 时传入 `security_info_provider.search`；测试可注入 stub 或 `None` 以验证在线识别与离线回退。
     - 外部查询关键词为 `f"{explicit_market}:{symbol}"`（若有）或 `symbol`；异常时捕获降级，不阻断确定性规则回退。
     - 对返回候选按 `cand.symbol.upper() == symbol` 及市场/币种精确过滤：
       - 恰好 1 条 → 命中外部候选（`is_new=True`，`name = cand.name or csv_name or symbol`，`security_type = cand.security_type`）。
       - 多条同币种候选（例如 `SZ:000001` 与 `OF:000001`）→ 记 `AMBIGUOUS_SECURITY`（列出候选市场与名称）。
   - **确定性规则兜底（外部无结果或离线）**：
     - 若已有 `explicit_market`：校验币种一致后，推断 `security_type = "FUND" if explicit_market == "OF" else "STOCK"`，`name = csv_name or symbol`。
     - 若无 `explicit_market`：
       - `USD` 账户且代码匹配美股格式 `^[A-Z][A-Z0-9.\-]{0,11}$` → `market="US"`, `security_type="STOCK"`。
       - `CNY` 账户且代码为 6 位数字：
         - `60` / `68` / `51` / `56` / `58` 开头 → `SH`（`51`/`56`/`58` 可记 `ETF`，其余 `STOCK`）。
         - `30` / `15` / `16` 开头 → `SZ`（`15`/`16` 可记 `ETF`，其余 `STOCK`）。
         - `43` / `83` / `87` / `92` 开头 → `BJ`（`STOCK`）。
         - 其余 6 位（如 `00xxxx` 在离线无外部查名时无法区分深市主板还是场外基金）→ 记 `UNRESOLVED_SECURITY`，提示补充市场前缀（如 `SZ:000001` 或 `OF:005827`）或填写 `市场` 列。
       - 其他格式（如 `CNY` 账户输入 `AAPL` 或 `USD` 账户输入 `600519`）→ 记 `CURRENCY_MISMATCH` 或 `UNRESOLVED_SECURITY`。
3. **聚合每只新标的的 CSV 名称**：
   - 若多行引用同一只新标的，取首个非空 `security_name` 作为外部查名缺失时的名称回退。

### 2.3 共享模拟与账户级预览/提交（`backend/app/services/trade_import.py`）
- 抽取单标的内部核心模拟方法 `_simulate_security_rows(...)`：
  - 同时服务现有单标的 `preview()`（保持接口返回字段 100% 不变）与新增账户级 `preview_account()`。
  - 当标的为未建档新证券时，构造内存 `SimpleNamespace(id=None, market=..., symbol=..., name=..., security_type=...)`，`latest_existing_dt = None`，`open_lots = []`，复用全部 A 股整数校验、费率计算与 `MatchingService` 配对模拟逻辑。
- 新增 `preview_account(...) -> dict[str, Any]`（只读，绝不写库）：
  - 按 `(market, symbol)` 分组模拟每只标的，合并所有行级错误按 `rowNumber` 升序排列。
  - 返回结构：
    ```json
    {
      "canImport": true,
      "accountId": "...",
      "strategyId": "...",
      "currency": "CNY",
      "matchingMethod": "LOWEST_PRICE",
      "feeAutoApplicable": true,
      "summary": {
        "securityCount": 2,
        "newSecurityCount": 1,
        "totalCount": 5,
        "buyCount": 3,
        "sellCount": 2,
        "totalFees": "25.0000",
        "realizedPnl": "312.4000"
      },
      "securities": [
        {
          "securityId": "...",
          "market": "SH",
          "symbol": "600519",
          "name": "贵州茅台",
          "securityType": "STOCK",
          "isNewSecurity": false,
          "totalCount": 3,
          "buyCount": 2,
          "sellCount": 1,
          "totalFees": "15.0000",
          "realizedPnl": "312.4000",
          "endingQty": "100.0000",
          "errorCount": 0
        }
      ],
      "errors": [],
      "items": [
        {
          "rowNumber": 2,
          "orderIndex": 1,
          "securityId": "...",
          "market": "SH",
          "symbol": "600519",
          "securityName": "贵州茅台",
          "securityType": "STOCK",
          "isNewSecurity": false,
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
- 新增 `commit_account(...) -> AccountTradeImportCommitResult`（在路由层单一 `begin_write` 事务内执行）：
  1. 重新执行标的解析与全量静态校验，若有错误立即抛出 `ValidationError`（携带 `errors` 详情）。
  2. 生成整批共享的 `import_batch_id = str(uuid4())`。
  3. 对所有 `is_new=True` 的标的，在事务内二次查 `(market, symbol)` 幂等防并发冲突后创建 `Security` 并 `session.flush()`。
  4. 按标的分组、各标的内部按排序顺序调用 `TradeLedgerService(session, actor=self.actor).buy` / `.sell`（`source=TradeSource.IMPORT`，`import_batch_id=import_batch_id`，`commit=False`）。
  5. 若任意标的卖出配对失败（如 `InsufficientLotQtyError`），异常冒泡触发路由层 `finish_write(session, False)` 整批回滚（包括刚 flush 的新证券）。

### 2.4 API 路由（`backend/app/api/v1/router.py` & `backend/app/api/v1/trades.py`）
- `POST /api/v1/accounts/{account_id}/trades/import/preview`（状态码 `200`）
  - 依赖 `effective_user = Depends(get_effective_user)`、`session = Depends(get_db)`。
  - 通过 `resolve_account(session, account_id, user_id=effective_user.id)` 保证账户归属与管理员代管隔离；通过 `resolve_readonly_strategy_id` 只读解析策略。
- `POST /api/v1/accounts/{account_id}/trades/import`（状态码 `201`）
  - 依赖 `effective_user`、`actor = Depends(request_actor)`、`session = Depends(get_db)`。
  - 单一 `begin_write(session)` 事务；`resolve_account` + `resolve_strategy`；成功后 `finish_write(session, True)` + `_notify_quote_hub_scope(session)`。
  - 返回 `importBatchId`、`accountId`、`strategyId`、`matchingMethod`、`importedCount`、`buyCount`、`sellCount`、`securityCount`、`createdSecurities`、`trades`。

## 3. 前端设计

### 3.1 类型与 API 客户端
- **`frontend/src/api/types.ts`**：
  - 新增 `AccountTradeImportRowPayload`、`AccountTradeImportRequest`、`AccountTradeImportSecuritySummary`、`AccountTradeImportPreviewItem`、`AccountTradeImportPreviewRead`、`AccountTradeImportCommitRead`。
- **`frontend/src/api/client.ts`**：
  - 新增 `previewImportAccountTrades(accountId, payload)` 与 `importAccountTrades(accountId, payload)`。

### 3.2 CSV 解析与模板工具（`frontend/src/utils/tradeCsv.ts`）
- 保持原有单标的导出符号与行为不变。
- 新增账户级常量与函数：
  - `ACCOUNT_TRADE_CSV_HEADER_LINE = '证券代码,成交时间,买卖方向,成交价格,成交数量,备注'`
  - `ACCOUNT_TRADE_CSV_REQUIRED_HEADERS = ['证券代码', '成交时间', '买卖方向', '成交价格', '成交数量']`
  - `ACCOUNT_TRADE_CSV_OPTIONAL_HEADERS = ['市场', '证券名称', '备注', '佣金', '印花税', '过户费', '其他费用']`
  - `MAX_ACCOUNT_TRADE_CSV_ROWS = 2000`
  - `buildSampleAccountTradeCsv({ currency })`：按 `CNY`（多只 A 股 + 场外基金）或 `USD`（多只美股）生成清晰示例。
  - `parseAccountTradeCsv(rawText)`：
    - 识别 `证券代码`（必填）、可选 `市场`、`证券名称` 及交易字段。
    - 校验日期、买卖方向、正数价格/数量、非负费用、行数上限（≤ 2000）；仅当显式指定了 `SH`/`SZ`/`BJ` 市场时本地预检整数股数，未指定市场或基金/美股交由后端按解析后标的类别权威校验（避免误拦 `CNY` 账户里的场外基金小数份额）。

### 3.3 账户级交易流水导入弹窗（`frontend/src/components/AccountTradeCsvImportDialog.vue`）
- 复刻 `TradeCsvImportDialog.vue` 的交互节奏与移动端自适应样式（`useViewport`），增强账户级专属能力：
  1. **目标账户选择与费率摘要栏**：下拉选择资金账户（默认选中传入的 `defaultAccountId` 或活跃账户），右侧展示币种与费率摘要（`formatAccountFeeSummary`）。
  2. **卖出匹配策略单选**：`最低优先（默认）` / `最高优先`。
  3. **表头说明、模板与示例区**：支持下载模板、复制示例、填充示例、上传 `.csv` 文件。
  4. **CSV 粘贴/编辑区 + 试算触发**：上传/填充示例/切换账户或匹配策略时自动触发服务端试算；手工编辑文本点击「解析并试算」；通过 `previewSignature` 防止提交过期试算。
  5. **错误清单与双层试算预览**：
     - 本地解析错误与后端业务错误统一展示，精确到原始 CSV 行号。
     - 试算汇总卡片：涉及标的数（含新证券建档数）、总笔数（买/卖）、总费用、预计已实现收益。
     - **标的分组概览**：列出本次涉及的每只标的、`已建档 / 将自动建档` 标签、买/卖笔数、总费用、预计收益与导入后期末持仓。
     - **逐笔试算明细**：桌面端 `el-table`，移动端紧凑卡片列表（零横向溢出）。

### 3.4 接入交易流水页（`frontend/src/pages/TradesPage.vue`）
- 桌面端 `.toolbar` 与移动端 `.m-section-head` 新增「导入流水」/「导入」按钮。
- 默认目标账户取自 `effectiveAccountId.value || accountsStore.activeAccountId || accountsStore.accounts[0]?.id || ''`。
- 导入成功后调用 `ledgerStore.invalidateDashboard()` 并重新 `await load()` 刷新流水列表。

## 4. 权衡、兼容性与回滚

- **零数据库迁移**：复用现有 `securities`、`trades`、`lots`、`trade_matches`、`cycles`、`audit_events` 表结构，不修改 Schema，不触碰本地 `ledger.db`。
- **外部查名降级与测试确定性**：外部查名仅对未建档且去重后的代码执行，网络异常时优雅降级到明确交易所号段规则，对存在歧义的代码（如离线 `00xxxx` 或双匹配 `000001`）严格报错而非猜测，确保账本零污染。
- **向后兼容与安全回滚**：不改动现有个股级导入端点与组件契约；回滚仅需撤回本次代码提交，已导入数据完全符合既有账务不变量。
