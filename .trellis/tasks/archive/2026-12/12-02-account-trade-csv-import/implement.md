# 账户级交易流水批量导入 实施计划

## 1. 实施步骤清单

### 阶段 A：后端 Schema、标的解析与导入服务
- [x] **A1. 扩展请求 Schema**：在 `backend/app/api/schemas/trade.py` 新增 `AccountTradeImportRowInput`、`AccountTradeImportRequest`（上限 2000 行，校验匹配策略为 `LOWEST_PRICE` / `HIGHEST_PRICE`），并在 `backend/app/api/schemas/__init__.py` 导出。
- [x] **A2. 抽取共享模拟并实现账户级导入服务**：在 `backend/app/services/trade_import.py` 中：
  - 抽取单标的模拟核心逻辑，确保现有个股 `preview()` / `commit()` 行为 100% 兼容。
  - 实现 `ResolvedImportSecurity` 与标的解析器（代码/市场规范化、本地匹配、去重外部查名、号段兜底、歧义与币种拦截）。
  - 实现 `TradeImportService.preview_account`（只读、零写库、按标的分组统计与行级错误汇总）。
  - 实现 `TradeImportService.commit_account`（单一写事务内先幂等创建缺失 `Security`，再按标的逐笔调用 `TradeLedgerService.buy` / `.sell`，共享统一 `import_batch_id`）。
- [x] **A3. 注册 API 路由**：在 `backend/app/api/v1/router.py` 新增：
  - `POST /api/v1/accounts/{account_id}/trades/import/preview`
  - `POST /api/v1/accounts/{account_id}/trades/import`
  - 接入 `get_effective_user`、`request_actor`、`security_info_provider`（遵守 `settings.quote_provider != "mock"`）及 `_notify_quote_hub_scope`，并在 `backend/app/api/v1/trades.py` 同步导出。
- [x] **A4. 后端自动化测试**：新增 `backend/tests/integration/test_account_trade_import_api.py`（使用隔离测试库，不碰 `ledger.db`），覆盖：
  - 多标的（已建档 + 外部查名自动建档 + 号段兜底自动建档）预览零写库与提交单事务落库；
  - `CNY` 账户混合 A 股与 `OF` 场外基金的费率自动计算、显式覆盖与小数份额；
  - `USD` 账户多美股小数股数导入与零自动费率；
  - `LOWEST_PRICE` 与 `HIGHEST_PRICE` 配对差异；
  - 歧义代码、币种冲突、不支持市场、冲突市场列、单标的违反仅追加时间约束或中途卖超时的整批拦截与事务回滚（验证新建证券与合法标的交易均零残留）；
  - 跨用户 404 隔离与管理员代管上下文（`X-Acting-User-Id`）导入。

### 阶段 B：前端类型、CSV 工具、导入弹窗与流水页接入
- [x] **B1. 扩展前端类型与 API 客户端**：在 `frontend/src/api/types.ts` 与 `frontend/src/api/client.ts` 新增账户级导入请求/预览/提交类型与 `previewImportAccountTrades` / `importAccountTrades` 方法。
- [x] **B2. 扩展 CSV 解析与模板工具**：在 `frontend/src/utils/tradeCsv.ts` 新增账户级表头常量、中英文别名、`buildSampleAccountTradeCsv` 与 `parseAccountTradeCsv`，并在 `frontend/e2e/trade_csv.unit.spec.ts` 补充单测。
- [x] **B3. 新增账户级导入弹窗**：新建 `frontend/src/components/AccountTradeCsvImportDialog.vue`，实现目标账户切换、费率摘要、匹配策略切换、模板下载/示例复制/填充/文件上传、防过期预览签名、错误清单、按标的分组汇总与逐笔双端明细展示。
- [x] **B4. 接入交易流水页**：更新 `frontend/src/pages/TradesPage.vue`，在桌面端工具栏与移动端区块头部接入「导入流水」入口，导入成功后刷新流水列表并失效总览缓存。

### 阶段 C：质量检查与验证
- [x] **C1. 运行后端与前端全量检查命令**，确认类型检查、单测、集成测试与构建全部通过。
- [x] **C2. 自查代码注释、中文文档规范、移动端 375px 无横向溢出与 `ledger.db` 未被修改**。

## 2. 验证命令

- 后端单测与集成测试（隔离测试库）：
  ```bash
  cd backend && pytest tests/integration/test_account_trade_import_api.py tests/integration/test_trade_import_api.py -v
  ```
- 前端单测与类型/构建检查：
  ```bash
  cd frontend && npm test -- --run src/utils/tradeCsv.test.ts
  cd frontend && npm run build
  ```

## 3. 风险点与回滚控制

- **风险 1（单标的既有导入回归）**：抽取 `_simulate_security_rows` 时须保证现有 `POST /api/v1/securities/{security_id}/trades/import(/preview)` 的响应字段与错误码完全不变，需重跑 `test_trade_import_api.py` 验证。
- **风险 2（外部查名在无网/超时环境下拖慢预览）**：只对本地缺失且去重后的代码发起外部查名，捕获网络异常后降级至明确号段规则或清晰错误提示，不阻塞合法已建档标的。
- **风险 3（移动端流水页头部空间）**：`TradesPage.vue` 移动端 `.m-section-head` 已有标题 + 账户选择 + 方向选择，新增「导入」按钮需调整布局或换行为两行紧凑工具条，确保 375px 视口零横向溢出。
- **回滚点**：不涉及数据库迁移；若需回滚只需撤回对应提交即可恢复至改动前状态。
