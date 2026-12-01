# 个股交易 CSV 批量导入与最高优先匹配策略 PRD

## 1. 目标与用户价值

为个股详情页新增 **CSV 批量导入交易** 能力，并在系统中新增 **最高优先（`HIGHEST_PRICE`）** 卖出匹配策略（与现有最低优先 `LOWEST_PRICE` 对称）。用户可在个股详情页直接上传 `.csv` 文件或粘贴 CSV 文本，参照界面提供的标准表头与示例快速整理历史成交记录；系统在预览和提交阶段均按当前账户费率配置自动计算每笔交易的佣金与印花税，并按用户选定的匹配策略完成卖出配对与原子落库，显著降低多笔交易补录与迁移成本。

## 2. 背景与仓库约束

- **匹配策略现状**：
  - `backend/app/domain/enums.py:49-54` 的 `MatchingMethod` 现有 `FIFO`、`LIFO`、`EQUAL`、`LOWEST_PRICE`、`MANUAL`。
  - `backend/app/services/matching.py:99-158` 中 `LOWEST_PRICE` 按买入价升序、同价按最近买入降序扣减；`backend/app/services/recalculate.py:47-56` 在重算时优先保留 `TradeMatch.matching_method`（字段长度 `String(16)`，可直接容纳 13 字符的 `HIGHEST_PRICE`，无需数据库迁移）。
  - `frontend/src/utils/manualSellMatch.ts:10` 与 `frontend/src/components/SellMatchDrawer.vue:530-534` 目前开放 `LOWEST_PRICE`、`EQUAL`、`MANUAL`。
- **交易事实与批量写入**：
  - `backend/app/models/ledger.py:188-227` 的 `Trade` 模型已包含 `source`（`TradeSource.IMPORT`）、`import_batch_id`、`memo` 字段；`TradeLedgerService.buy` / `.sell` 已支持 `commit=False` 与 `import_batch_id`。
- **账户费率计算**：
  - `backend/app/models/ledger.py:42-56` 的 `Account` 持久化了 `commission_rate`、`commission_min`、`commission_side`、`stamp_duty_rate`、`stamp_duty_side`。
  - `frontend/src/utils/accountFees.ts:179-264` 已定义 CNY 非基金标的的费率计算口径（`ROUND_HALF_UP` 保留 2 位小数）；后端需落地同口径的 `Decimal` 计算服务作为唯一记账权威来源。
- **工程与数据约束**：
  - 所有金额/价格/数量/费率计算在后端严格使用 `Decimal`，禁止二进制浮点。
  - 本地 `ledger.db` 不允许删除或清空数据；自动化测试仅使用隔离测试库。

## 3. 需求明细

### R1. 新增「最高优先（`HIGHEST_PRICE`）」匹配策略
- **R1.1 领域枚举与匹配算法**：
  - `MatchingMethod` 新增 `HIGHEST_PRICE = "HIGHEST_PRICE"`。
  - `MatchingService.auto_preview` 支持 `HIGHEST_PRICE`（并提供便捷方法 `highest_price_preview`）：按原始买入成交价（缺失时回退单位成本 `_lot_price_key`）**从高到低**排序，同价按最近买入（`_lot_sort_key` 降序）优先顺次扣满。
  - `RecalculationService` 重建时完整保留 `HIGHEST_PRICE` 的有效配对记录。
- **R1.2 手动「卖出配对」抽屉同步支持**：
  - `frontend/src/api/types.ts`、`frontend/src/utils/manualSellMatch.ts` 与 `frontend/src/components/SellMatchDrawer.vue` 同步新增「最高优先（`HIGHEST_PRICE`）」选项，与「最低优先」「自动等量配对」「手动关联批次」并列，默认仍为「最低优先」。

### R2. 账户费率后端自动计算服务
- **R2.1 统一费率口径**：
  - 后端提供基于 `Decimal` 的账户费用计算函数，与 `frontend/src/utils/accountFees.ts` 完全同口径：
    - 仅对 `account.currency == "CNY"` 且非场外基金标的生效；USD 账户或场外基金（`market == "OF"` 或 `security_type == "FUND"`）自动计算佣金与印花税均为 `0.0000`。
    - 佣金：当 `commission_rate > 0` 且方向匹配 `commission_side`（`BOTH` / `BUY` / `SELL`）时，取 `max(qty * price * commission_rate, commission_min)` 后按 `ROUND_HALF_UP` 四舍五入保留 2 位小数；否则为 `0`。
    - 印花税：当 `stamp_duty_rate > 0` 且方向匹配 `stamp_duty_side` 时，取 `qty * price * stamp_duty_rate` 后按 `ROUND_HALF_UP` 四舍五入保留 2 位小数；否则为 `0`。
- **R2.2 显式覆盖规则**：
  - 导入行若未提供对应费用列或单元格为空，使用自动计算值（过户费/其他费用留空默认 `0`）；若 CSV 单元格显式提供非空合法非负数值，则该字段优先使用 CSV 显式值。

### R3. 个股交易 CSV 导入（表头、示例、预览与原子提交）
- **R3.1 个股入口与作用域**：
  - 在 `SecurityDetailPanel.vue`（桌面端与移动端操作区）提供「导入交易」按钮，导入目标严格限定为当前选中的账户、当前标的及当前策略。
  - 在 `DashboardPage.vue`（桌面端与移动端「快速记账」区域）同步提供「导入交易」按钮：当目标股票尚未在本地创建时，用户通过「查找证券」命中外部候选（或手动新增）选中后自动创建本地证券，即可直接点击「导入交易」完成批量 CSV 导入并刷新持仓总览。
- **R3.2 CSV 格式、表头与示例**：
  - 同时支持**上传 `.csv` 文件**（UTF-8 / UTF-8 BOM）与**直接粘贴 CSV 文本**。
  - 弹窗内清晰展示：
    - 必填表头说明：`成交时间,买卖方向,成交价格,成交数量`
    - 可选表头说明：`备注`（默认示例包含），以及可选覆盖费用列 `佣金,印花税,过户费,其他费用`（说明“留空则自动按当前账户费率计算，填写则优先使用填写值”）。
    - 可直接查看的示例 CSV 预览、**一键复制示例** 与 **下载 CSV 模板**（文件名如 `{SYMBOL}_trades_template.csv`，带 UTF-8 BOM 以避免 Excel 打开中文乱码）。
  - 兼容常见中英文列名别名（忽略大小写与首尾空白）：
    - 成交时间：`成交时间` / `时间` / `日期` / `交易时间` / `executed_at` / `executedAt` / `time` / `date`
    - 买卖方向：`买卖方向` / `方向` / `买卖` / `类型` / `side` / `action`
    - 成交价格：`成交价格` / `价格` / `成交价` / `单价` / `price`
    - 成交数量：`成交数量` / `数量` / `成交量` / `股数` / `份额` / `qty` / `quantity`
    - 备注：`备注` / `说明` / `memo` / `note`
    - 费用可选列：`佣金`/`手续费`/`commission`、`印花税`/`stamp_duty`/`stampDuty`、`过户费`/`transfer_fee`/`transferFee`、`其他费用`/`other_fee`/`otherFee`
  - 字段值解析规范：
    - 买卖方向：`买入`/`买`/`BUY`/`B` → `BUY`；`卖出`/`卖`/`SELL`/`S` → `SELL`。
    - 成交时间：支持 `YYYY-MM-DD HH:MM:SS`、`YYYY-MM-DD HH:MM`、`YYYY/MM/DD HH:MM(:SS)`、`YYYY-MM-DD`（仅日期时按北京时间 `15:00:00` 补齐）及带显式时区的 ISO-8601 字符串，统一转为带 `+08:00` 的北京时间提交给后端。
    - 数值字段支持去除千分位逗号；价格与数量必须大于 0，费用字段须 ≥ 0；A 股（非基金且非美股）数量须为正整数。
- **R3.3 整批匹配策略选择**：
  - 导入弹窗提供整批统一的卖出匹配策略单选：**最低优先（默认）** / **最高优先**（对应 `LOWEST_PRICE` / `HIGHEST_PRICE`）。
- **R3.4 追加模式时间顺序校验**：
  - 导入行在服务端先按「成交时间升序、同时间 `BUY` 先于 `SELL`、原始行号升序」排序。
  - 若当前账户/标的/策略已有有效（`ACTIVE`）交易，导入批次中所有交易的 `executed_at` 必须不早于已有最新有效交易时间；且若已有最新有效交易为 `SELL` 且时刻为 `T`，导入批次不得包含时刻等于 `T` 的 `BUY`（避免重建时颠倒既有买卖顺序）。不满足时在预览与提交阶段明确报错拦截，绝不修改任何已有交易的配对关系。
- **R3.5 服务端试算预览与原子提交**：
  - 预览接口（不写库）：逐行校验格式、时间追加约束、可用持仓余额与卖出配对，返回每笔排序后的交易、自动计算/覆盖后的各项费用（标明是否自动计算）、卖出匹配明细及整批汇总（买入笔数、卖出笔数、总费用、预计已实现收益），若存在错误返回清晰定位到原始 CSV 行号的错误列表。
  - 提交接口（单一写事务）：重新执行全部校验并在同一事务内按序调用 `TradeLedgerService.buy` / `.sell`（`source=TradeSource.IMPORT`，统一生成 `import_batch_id`），任何一步失败整批回滚，数据库零残留；成功后刷新个股批次、交易明细与首页快照。
- **R3.6 清空个股交易流水**：
  - 提供 `DELETE /api/v1/securities/{securityId}/trades?accountId=&strategyId=&reason=`，在单一写事务中严格按外键顺序删除目标账户、标的与策略下的全部交易、持仓批次、卖出配对、批次止盈目标、批次止盈推送记录与周期，并清除待刷新标记与追加 `SECURITY_TRADES_CLEARED` 审计事件；保留证券目录、关注设置、个股止盈率、买卖策略表及其他账户/标的记录，清空后可立即重新导入任意日期的 CSV。
  - 前端在 `SecurityDetailPanel.vue`（桌面端「持仓批次」卡片工具栏与移动端操作区）提供「清空流水」危险按钮，需经 `ElMessageBox.confirm` 二次确认（明确展示标的与账户名称及不可撤销提示）后执行并刷新持仓与流水。

## 4. 验收标准

- **AC1（最高优先匹配算法）**：存在多笔不同买入价批次（如 10 元、12 元、15 元）时，使用 `HIGHEST_PRICE` 预览和卖出按 15 → 12 → 10 顺次扣减；同价多批次按最近买入优先扣减；重建（`recalculate`）后保留 `HIGHEST_PRICE` 匹配结果。
- **AC2（手动卖出抽屉）**：`SellMatchDrawer` 显示「最低优先 / 最高优先 / 自动等量配对 / 手动关联批次」，切换「最高优先」后预览与提交均命中高价批次。
- **AC3（费率自动计算与覆盖）**：CNY 非基金账户配置佣金万 2 最低 5 元双向、印花税万 5 仅卖出时，导入不含费用列的 CSV，买入自动算出佣金（≥ 5 元）与印花税 0，卖出自动算出佣金与印花税，与 `accountFees.ts` 结果完全一致；若 CSV 显式填入某行佣金或过户费，则优先使用 CSV 显式值；USD/场外基金未填费用时自动为 0。
- **AC4（CSV 表头、示例与模板）**：个股详情页点击「导入交易」打开弹窗，展示表头说明、示例 CSV，支持一键复制示例、下载 `.csv` 模板、上传 `.csv` 文件及粘贴 CSV 文本。
- **AC5（仅追加模式与原子性）**：
  - 空仓标的可一次性导入多笔交替买卖 CSV（含多周期闭仓再开仓），预览与最终落库批次、费用、已实现收益完全一致，且流水标记 `source=IMPORT` 和同一 `import_batch_id`。
  - 已有交易的标的追加更晚时间的买卖 CSV 可成功匹配已有未结清批次；若 CSV 含早于已有最新交易的记录或中途卖超，预览给出明确行号错误且提交被拦截回滚，已有交易和持仓零变化。
- **AC6（跨用户与币种隔离）**：跨账户/跨用户或币种不匹配的导入请求返回 404/422 拒绝，不影响其他用户数据。

## 5. 不在本次范围

- 不支持跨标的（一次 CSV 同时导入多只不同股票）的全局批量导入。
- 不支持早于已有历史交易的“插队补录并自动重算旧配对”模式。
- 不支持导入后按批次一键整批撤销导入（单笔导入交易仍可通过现有交易明细逐笔编辑或撤销）。
- 不支持在 CSV 中按行覆盖匹配策略（本批次统一使用弹窗选择的匹配策略）。
- 不自动联动更新个股策略表（`SecurityStrategyRow`）的执行状态。
