# 实现计划：A 股账户维度增加佣金与印花税费率配置

## 有序实现清单

1. **后端枚举、ORM 模型与 Alembic 迁移**
   - 在 `backend/app/domain/enums.py` 新增 `FeeChargeSide` 枚举（`BOTH` / `BUY` / `SELL`）。
   - 在 `backend/app/models/ledger.py` 的 `Account` 模型新增 5 个费率字段（带中文注释与默认值）。
   - 检查 `backend/alembic/versions/0005_security_proxy_fields.py` 确认 `ExactDecimal` 列迁移写法，新增 `backend/alembic/versions/0011_account_fee_rates.py`。
   - 在本地 `ledger.db` 执行 `alembic upgrade head` 验证平滑无损迁移（严禁删除或清空 `ledger.db`）。

2. **后端 Schema 与账户接口**
   - 更新 `backend/app/api/schemas/account.py`：扩展 `AccountCreate`、`AccountRead`，新增 `AccountUpdate` 及费率/方向校验。
   - 更新 `backend/app/api/v1/router.py`：更新 `account_data` 与 `create_account`，新增 `PATCH /api/v1/accounts/{account_id}`（含所有者归属校验）。
   - 编写后端单元/集成测试（`backend/tests/integration/test_accounts_api.py`）：覆盖创建默认/自定义费率、USD 忽略费率、编辑更新、非法费率校验、跨用户隔离及迁移默认值验证。

3. **前端费率计算纯函数与类型/API/Store**
   - 更新 `frontend/src/api/types.ts`：`FeeChargeSide` 与 `Account` 类型新增 5 个费率字段，新增 `AccountUpdatePayload`。
   - 更新 `frontend/src/api/client.ts`：新增 `updateAccount(accountId, payload)`。
   - 更新 `frontend/src/stores/accounts.ts`：扩展 `createAccount` 参数，新增 `updateAccount` action。
   - 新增 `frontend/src/utils/accountFees.ts`（全方法中文注释）：万分比转换与定点高精度 A 股费用计算函数。
   - 新增 `frontend/src/utils/__tests__/accountFees.spec.ts`：覆盖万 2 最低 5 元、超最低门槛、免五（0）、单向/双向方向、印花税、四舍五入、场外基金跳过、USD 账户跳过、空值/异常输入等边界用例。

4. **前端账户新建/编辑界面与顶栏入口**
   - 更新 `frontend/src/components/CreateAccountDialog.vue`：CNY 时展示并预填默认 A 股费率。
   - 新增 `frontend/src/components/EditAccountDialog.vue`：支持编辑当前账户名称、券商及 CNY 费率，兼容桌面端与移动端。
   - 更新 `frontend/src/App.vue`：桌面端与移动端顶栏接入「编辑账户」入口，确认移动端无横向溢出。

5. **交易弹窗自动计算与手工覆盖集成**
   - 更新 `frontend/src/components/BuyTradeDialog.vue`：接入实时自动计算、印花税输入框（CNY 非基金）、手工覆盖锁定与「按费率重算」按钮。
   - 更新 `frontend/src/components/SellMatchDrawer.vue`：补齐印花税输入框与预览/提交参数，接入实时自动计算、手工覆盖锁定与「按费率重算」按钮。

6. **全量验证与质量检查**
   - 运行后端 pytest、ruff、mypy（按项目现有工具链）。
   - 运行前端 vitest、vue-tsc / build。
   - 核对所有新增方法均具备中文注释、所有文档为中文、`ledger.db` 数据完整无损。

## 验证命令

```bash
# 后端迁移与测试
cd backend && uv run alembic upgrade head
cd backend && uv run pytest

# 后端静态检查（按项目配置）
cd backend && uv run ruff check app tests

# 前端单元测试与构建检查
cd frontend && npm test -- --run
cd frontend && npm run build
```

## 风险文件与回滚点

- **高风险点 1**：`backend/alembic/versions/0011_account_fee_rates.py` 与本地 `ledger.db` —— 必须使用 `server_default` 且幂等检查列存在性，禁止破坏现有数据；回滚点为 `alembic downgrade 0010_strategy_alert_deliveries`。
- **高风险点 2**：`frontend/src/components/SellMatchDrawer.vue` —— 涉及卖出预览键（`currentPreviewKey`）和提交契约，新增 `stampDuty` 时必须同步更新预览失效判定与请求体，避免预览值与实际提交值不一致。
- **高风险点 3**：`frontend/src/App.vue` 移动端顶栏 —— 空间紧凑，新增账户编辑按钮后需确保 375px 宽度下无挤压或横向溢出。
