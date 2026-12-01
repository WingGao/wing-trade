# 个股交易 CSV 批量导入与最高优先匹配策略 实施计划

## 1. 实施顺序检查清单

### 阶段 A：后端匹配策略与账户费率服务
- [ ] **A1**：更新 `backend/app/domain/enums.py`，在 `MatchingMethod` 新增 `HIGHEST_PRICE`。
- [ ] **A2**：更新 `backend/app/services/matching.py`，在 `MatchingService.auto_preview` 支持 `HIGHEST_PRICE`（高价优先、同价最近买入优先），新增 `highest_price_preview` 方法并补充中文注释。
- [ ] **A3**：新增 `backend/app/services/account_fees.py`，实现基于 `Decimal` 的 `calculate_account_trade_fees` 与 `resolve_import_trade_fees`，确保与 `frontend/src/utils/accountFees.ts` 口径完全一致。
- [ ] **A4**：补充后端单元测试：
  - `backend/tests/unit/test_matching.py` 增加 `HIGHEST_PRICE` 排序、同价按最近优先、多批扣满、不足量报错及 `RecalculationService` 保留 `HIGHEST_PRICE` 测试。
  - 新增 `backend/tests/unit/test_account_fees.py`，覆盖 CNY 双向/仅买/仅卖、最低佣金保底、免五、印花税四舍五入、USD/基金不适用、显式费用覆盖。

### 阶段 B：后端个股交易批量导入服务与 API
- [ ] **B1**：更新 `backend/app/api/schemas/trade.py`（及 `__init__.py`），新增 `TradeImportRowInput`、`TradeImportRequest` 及相关响应模型。
- [ ] **B2**：新增 `backend/app/services/trade_import.py`，实现 `TradeImportService`：
  - 校验匹配策略白名单（`LOWEST_PRICE` / `HIGHEST_PRICE`）、A 股整数股数、仅追加时间约束（含同时间卖后不可插买）。
  - 实现只读内存试算 `preview(...)`（零写库、支持多周期闭仓再开仓模拟、返回逐行自动费用与卖出匹配详情及全部行级错误）。
  - 实现单事务原子写入 `commit(...)`（复用 `TradeLedgerService.buy` / `.sell` with `commit=False`、`source=TradeSource.IMPORT`、`import_batch_id`）。
- [ ] **B3**：更新 `backend/app/api/v1/router.py`（及 `trades.py` 导出），注册：
  - `POST /api/v1/securities/{security_id}/trades/import/preview`
  - `POST /api/v1/securities/{security_id}/trades/import`
- [ ] **B4**：新增后端集成测试 `backend/tests/integration/test_trade_import_api.py`，覆盖：
  - 空仓导入多笔交替买卖（分别验证 `LOWEST_PRICE` 与 `HIGHEST_PRICE` 匹配结果差异及预览/落库一致性）。
  - 自动费率计算与 CSV 显式覆盖混合场景（CNY 个股、USD 美股、OF 场外基金）。
  - 已有持仓追加导入成功、历史早于已有交易被拦截、同时间卖后插买被拦截、卖出超量整批回滚零写入。
  - 跨用户隔离、币种不匹配拒绝、预览接口零写库、导入后调用 `recalculate` 结果稳定不变。

### 阶段 C：前端类型、CSV 工具与交互组件
- [ ] **C1**：更新 `frontend/src/api/types.ts` 与 `frontend/src/api/client.ts`，补充 `HIGHEST_PRICE` 类型与导入预览/提交 API 调用。
- [ ] **C2**：更新 `frontend/src/utils/manualSellMatch.ts` 与 `frontend/src/components/SellMatchDrawer.vue`，同步开放「最高优先」卖出配对选项。
- [ ] **C3**：新增 `frontend/src/utils/tradeCsv.ts`，实现 RFC-4180 CSV 解析、中英文表头别名映射、日期时间规范化（北京时间 `+08:00`）、模板生成、示例生成与 BOM 下载辅助函数。
- [ ] **C4**：新增 `frontend/src/components/TradeCsvImportDialog.vue`，实现：
  - 账户费率摘要、匹配策略单选（最低优先 / 最高优先）。
  - 表头说明、示例展示、一键复制示例、填充示例、下载 CSV 模板、上传 `.csv` 文件与粘贴文本。
  - 本地校验 + 服务端试算预览（逐行费用自动/覆盖标识、卖出配对摘要、错误行号高亮）与原子确认导入，兼容桌面与移动端（`useViewport`）。
- [ ] **C5**：更新 `frontend/src/components/SecurityDetailPanel.vue`，在桌面端与移动端操作区接入「导入交易」按钮与 `TradeCsvImportDialog`，导入后联动刷新批次与流水。
- [ ] **C6**：补充前端测试：
  - 新增 `frontend/e2e/trade_csv.unit.spec.ts`，验证 CSV 解析（引号/BOM/别名/时间格式/方向/费用覆盖/非法行报错/A股整数校验/示例生成）。
  - 更新或新增 Playwright 集成用例（如 `frontend/e2e/trade_csv_import.spec.ts`）或验证构建与现有 E2E 回归通过。

### 阶段 D：质量门禁与收尾
- [ ] **D1**：运行后端全量单测与集成测试，运行前端类型检查、单测与生产构建。
- [ ] **D2**：按 `AGENTS.md` 检查所有新增/修改方法均具备中文注释，确认本地 `ledger.db` 未被修改或清空。
- [ ] **D3**：更新 `.trellis/spec/backend/portfolio-batch-contracts.md` 与 `.trellis/spec/frontend/portfolio-detail-guidelines.md` 中相关契约说明（记录 `HIGHEST_PRICE` 与个股 CSV 导入契约）。
- [ ] **D4**：任务收尾（`finish-work`）并主动执行 `codegraph sync`。

## 2. 验证命令

```bash
# 后端单测与集成测试（隔离测试库，严禁触碰本地 ledger.db）
cd backend && pytest tests/unit/test_matching.py tests/unit/test_account_fees.py tests/integration/test_trade_import_api.py
cd backend && pytest

# 前端类型检查、构建与单元测试
cd frontend && npm run build
cd frontend && npx playwright test e2e/trade_csv.unit.spec.ts e2e/account_fees.unit.spec.ts e2e/manual_sell_match.unit.spec.ts
```

## 3. 高风险文件与回滚点

- **高风险文件**：
  - `backend/app/services/matching.py`（核心卖出匹配算法，须确保不破坏 `FIFO`/`LIFO`/`EQUAL`/`LOWEST_PRICE` 现有行为）
  - `backend/app/api/v1/router.py`（交易路由写事务边界，须保持 `begin_write`/`finish_write` 完整回滚）
  - `frontend/src/components/SellMatchDrawer.vue` & `SecurityDetailPanel.vue`（核心交易交互页，须保持桌面与移动端零横向溢出）
- **回滚策略**：
  - 本次无数据库 Schema 迁移，任一阶段若验证失败可直接通过 git 回退对应文件，无历史数据结构变更风险。
