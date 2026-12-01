# 技术设计：A 股账户维度增加佣金与印花税费率配置

## 1. 架构与职责边界

本功能横跨数据库、后端 API 与前端交互三层，保持账本核心单向清晰：

- **数据层（SQLAlchemy + Alembic）**：在 `accounts` 表存储账户维度的费率配置，使用精确 `ExactDecimal` 类型避免浮点误差；通过 Alembic `0011_account_fee_rates` 平滑增量迁移，同时兼容 SQLite 与 MySQL。
- **后端领域与 API 层**：
  - 在 `backend/app/domain/enums.py` 定义 `FeeChargeSide` 枚举（`BOTH` / `BUY` / `SELL`）。
  - 在 `backend/app/api/schemas/account.py` 扩展 `AccountCreate`、`AccountRead` 并新增 `AccountUpdate`。
  - 在 `backend/app/api/v1/router.py` 扩展 `account_data`、`create_account`，新增 `PATCH /api/v1/accounts/{account_id}`。
  - 交易写入接口（`POST /api/v1/trades/buy`、`POST /api/v1/trades/sell/preview`、`POST /api/v1/trades/sell`）保持“以请求显式传入的费用为准”的纯账本契约，不隐式篡改调用方传入的 `0` 或手工覆盖值，确保历史单测和 API 幂等性完全向后兼容。
- **前端计算与交互层**：
  - 抽离纯函数模块 `frontend/src/utils/accountFees.ts`，集中封装：
    - 万分比 <-> 小数费率转换（基于字符串/定点缩放或高精度十进制运算，避免 `2 * 0.0001 = 0.00020000000000000001` 浮点尾噪）。
    - A 股佣金与印花税计算（含最低佣金、收费方向判断与 HALF_UP 保留 2 位小数）。
  - 新增/复用账户弹窗组件（支持新建与编辑两种模式，或新增 `EditAccountDialog.vue` 保持职责单一），在 `App.vue` 桌面端与移动端顶栏接入「编辑账户」入口。
  - 在 `BuyTradeDialog.vue` 与 `SellMatchDrawer.vue` 中集成实时自动计算、字段级手工覆盖锁定与「按费率重算」按钮，并在 `SellMatchDrawer.vue` 补齐 `stampDuty` 表单项与接口传参。

## 2. 数据模型与迁移设计

### 2.1 `Account` ORM 字段（`backend/app/models/ledger.py`）

在 `Account` 类新增 5 列：

| 列名 | SQLAlchemy 类型 | 约束与默认值 | 说明 |
|---|---|---|---|
| `commission_rate` | `ExactDecimal(6)` | `nullable=False, default=Decimal("0.000000")` | 佣金费率（如万 2 = `0.000200`） |
| `commission_min` | `ExactDecimal(4)` | `nullable=False, default=Decimal("0.0000")` | 最低佣金（元，如 `5.0000`，`0` 表示免五） |
| `commission_side` | `String(8)` | `nullable=False, default="BOTH"` | 佣金收费方向：`BOTH` / `BUY` / `SELL` |
| `stamp_duty_rate` | `ExactDecimal(6)` | `nullable=False, default=Decimal("0.000000")` | 印花税率（如万 5 = `0.000500`） |
| `stamp_duty_side` | `String(8)` | `nullable=False, default="SELL"` | 印花税收费方向：`SELL` / `BOTH` / `BUY` |

### 2.2 Alembic 迁移（`0011_account_fee_rates.py`）

- `revision = "0011_account_fee_rates"`
- `down_revision = "0010_strategy_alert_deliveries"`
- `upgrade()` 使用 `inspector.get_columns("accounts")` 检查列名是否已存在（幂等保护），使用 `op.add_column` 添加 5 列并设置 `server_default`：
  - `commission_rate`: `sa.String(64)`（与 `ExactDecimal` 在表结构中的存储类型保持一致，确认 0001/0005 迁移中 `ExactDecimal` 对应的列类型）, `nullable=False`, `server_default="0.000000"`
  - `commission_min`: 同上, `server_default="0.0000"`
  - `commission_side`: `sa.String(8)`, `nullable=False`, `server_default="BOTH"`
  - `stamp_duty_rate`: 同上, `server_default="0.000000"`
  - `stamp_duty_side`: `sa.String(8)`, `nullable=False`, `server_default="SELL"`
- `downgrade()` 使用 `op.batch_alter_table("accounts")`（兼容 SQLite）删除这 5 列。

> 注：实现前需先确认 `0005_security_proxy_fields.py` 中新增 `ExactDecimal` 列的具体写法（`sa.Numeric` 还是 `ExactDecimal`），严格保持一致。

## 3. API 契约设计

### 3.1 Schema（`backend/app/api/schemas/account.py`）

```python
FeeChargeSideLiteral = Literal["BOTH", "BUY", "SELL"]
```

- `AccountCreate`：
  - 既有字段：`name`、`currency`、`broker`
  - 新增可选字段（均带默认值，向后兼容旧客户端）：
    - `commission_rate: Decimal = Field(default=Decimal("0"), ge=Decimal("0"), lt=Decimal("1"))`
    - `commission_min: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))`
    - `commission_side: FeeChargeSideLiteral = "BOTH"`
    - `stamp_duty_rate: Decimal = Field(default=Decimal("0"), ge=Decimal("0"), lt=Decimal("1"))`
    - `stamp_duty_side: FeeChargeSideLiteral = "SELL"`
- `AccountUpdate`（`extra="forbid"`）：
  - `name: str | None = Field(default=None, min_length=1, max_length=128)`
  - `broker: str | None = Field(default=None, max_length=128)`
  - `commission_rate: Decimal | None = Field(default=None, ge=Decimal("0"), lt=Decimal("1"))`
  - `commission_min: Decimal | None = Field(default=None, ge=Decimal("0"))`
  - `commission_side: FeeChargeSideLiteral | None = None`
  - `stamp_duty_rate: Decimal | None = Field(default=None, ge=Decimal("0"), lt=Decimal("1"))`
  - `stamp_duty_side: FeeChargeSideLiteral | None = None`
  - 校验逻辑：如果 `name` 显式传入但去空白后为空，拒绝（422）；通过 `model_fields_set` 区分「未传」与「显式置空 `broker=None`」。
- `AccountRead` & `account_data(account)`：
  - 返回字段（camelCase）：
    - `id`, `name`, `currency`, `broker`
    - `commissionRate`: 格式化为 6 位小数字符串（如 `"0.000200"`）
    - `commissionMin`: 格式化为 4 位小数字符串（如 `"5.0000"`）
    - `commissionSide`: `"BOTH"` | `"BUY"` | `"SELL"`
    - `stampDutyRate`: 格式化为 6 位小数字符串（如 `"0.000500"`）
    - `stampDutySide`: `"SELL"` | `"BOTH"` | `"BUY"`

### 3.2 路由（`backend/app/api/v1/router.py`）

- `POST /api/v1/accounts`：
  - 若 `payload.currency == "CNY"`，写入传入的 5 个费率字段；若 `payload.currency == "USD"`，统一存 `0` / `0` / `BOTH` / `0` / `SELL`。
- `PATCH /api/v1/accounts/{account_id}`：
  - 通过既有账户归属校验查询 `Account`（不存在或非当前用户所有返回 404）。
  - 更新 `name`（若提供）、`broker`（若在 `model_fields_set` 中）。
  - 若 `account.currency == "CNY"`，按 `model_fields_set` 更新传入的非空费率字段（显式传 `None` 给非空费率字段时拒绝 422）。
  - 返回 `account_data(account)`。

## 4. 前端费率计算与交互设计

### 4.1 费率计算纯函数（`frontend/src/utils/accountFees.ts`）

- **常量**：
  - `DEFAULT_CN_FEE_FORM`：`commissionWan = '2'`、`commissionMin = '5'`、`commissionSide = 'BOTH'`、`stampDutyWan = '5'`、`stampDutySide = 'SELL'`。
- **万分比转换（纯字符串/整数精度，零浮点误差）**：
  - `wanToRateString(wanInput: string): string`：如 `'2'` -> `'0.0002'`，`'2.5'` -> `'0.00025'`，`'0'` / `''` -> `'0'`。
  - `rateToWanString(rate: string | null | undefined): string`：如 `'0.000200'` -> `'2'`，`'0.000250'` -> `'2.5'`，`'0.000000'` -> `'0'`。
- **费用计算 `calculateAccountTradeFees({ account, side, qty, price, isFund })`**：
  - 若 `!account || account.currency !== 'CNY' || isFund`：返回 `{ applicable: false, commission: '', stampDuty: '' }`。
  - 解析 `qty`、`price` 为有限正数（使用 `BigInt` 定点缩放，避免 JS 浮点乘法误差，例如 `10000 * 0.0002` 或 `0.145 * 100`）：
    - 若任一无效或 `<= 0`，返回 `{ applicable: true, commission: '', stampDuty: '' }`。
    - 计算 `gross = qty * price`。
    - 佣金：当 `commissionRate > 0` 且方向匹配时，`fee = max(gross * commissionRate, commissionMin)`，按 HALF_UP 四舍五入到 2 位小数，输出如 `'5.00'`；否则输出 `'0'`。
    - 印花税：当 `stampDutyRate > 0` 且方向匹配时，`fee = gross * stampDutyRate`，按 HALF_UP 四舍五入到 2 位小数，输出如 `'25.00'`；否则输出 `'0'`。

### 4.2 账户管理 UI

- **新建账户（`CreateAccountDialog.vue`）**：
  - 币种为 `CNY` 时展示分隔线和「A 股默认交易费率」表单区块（佣金万分比 + 最低佣金元 + 佣金方向；印花税万分比 + 印花税方向），打开弹窗或切换为 `CNY` 时自动预填默认值（万 2 / 最低 5 元 / 双向；万 5 / 仅卖出）。
- **编辑账户（新增 `EditAccountDialog.vue`）**：
  - 接收 `account: Account | null`，展示当前账户只读币种标签、可编辑名称与券商；若为 `CNY`，展示相同的费率编辑区块并回显当前账户已保存的费率。
  - 在 `App.vue` 的桌面端顶栏（`+ 新建账户` 旁）和移动端顶栏（`+` 按钮旁）增加紧凑的「费率/设置」触发按钮（桌面端 `账户设置`，移动端 `设` 图标/短按钮，严格遵守移动端 768px 零横向溢出规范）。
  - 在 `accountsStore` 新增 `updateAccount(accountId, payload)` 方法，调用 `api.updateAccount` 并原地更新 `accounts.value`。

### 4.3 买入弹窗与卖出抽屉集成

- **账户获取**：
  - 通过 `useAccountsStore()` 按 `props.accountId || accountsStore.activeAccountId` 解析目标 `Account` 对象。
- **买入弹窗（`BuyTradeDialog.vue`）**：
  - 为非基金 `CNY` 账户增加「印花税」输入框（与佣金、其他费用并列）。
  - 维护 `manualFeeOverride = reactive({ commission: false, stampDuty: false })`。
  - 用户在佣金或印花税输入框触发 `@input` 时，标记对应字段为手动覆盖。
  - `watch([() => form.qty, () => form.price, activeAccount, () => props.isFund])` 实时计算并回填未被手动锁定的字段。
  - 当任一字段被手动覆盖且账户配置了非零费率时，在费用区展示「按账户费率重算」链接按钮，点击后清除锁定并重算。
  - 打开弹窗时重置 `manualFeeOverride`、`transferFee`、`otherFee`，并基于预填的 `initialQty`/`initialPrice` 自动计算初始费用。
- **卖出抽屉（`SellMatchDrawer.vue`）**：
  - `form` 新增 `stampDuty: ''`，模板为非基金 `CNY` 增加「印花税」输入框。
  - `PreviewInput` 和 `currentPreviewKey` 纳入 `stampDuty`，确保修改印花税时使旧预览失效；`runPreview` 与 `submit` 请求体均传入 `stampDuty: form.stampDuty || '0'`。
  - 与买入弹窗保持一致的自动计算、手工覆盖锁定与「按账户费率重算」体验。

## 5. 兼容性与回滚考量

- **向后兼容**：旧客户端调用 `POST /api/v1/accounts` 不传费率字段仍正常创建（默认 0）；存量 `ledger.db` 通过 Alembic 增量加列，零数据丢失。
- **回滚策略**：
  - 代码层直接回退 commit。
  - 数据库层如需回滚可执行 `alembic downgrade 0010_strategy_alert_deliveries`（仅移除新增的 5 列，不影响已有账户和交易数据）。
