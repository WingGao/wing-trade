# URL 路径携带账户信息以支持多账户并行查看（PRD）

## 1. 背景与目标

当前前端的活跃资金账户（`activeAccountId`）主要存储在内存 Store 与跨标签页共享的 `localStorage` 中，URL（除个股详情页可选的 `?accountId=` 查询参数外）不包含当前账户信息。导致用户在多个浏览器标签页同时查看不同资金账户时，页面刷新、跳转或切换账户容易互相覆盖或串账户。

本需求通过在前端工作台 URL **路径段**中显式携带当前资金账户 ID（`/a/:accountId/...`，管理员代管态为 `/u/:userId/a/:accountId/...`），并在浏览器标签页标题中附带当前账户名，使用户能够在多个标签页独立、稳定地并行查看不同账户。

## 2. 功能需求

### 2.1 URL 路径规范
1. 本人视角工作台业务路由统一携带 `/a/:accountId` 前缀：
   - `/a/:accountId` -> 重定向至 `/a/:accountId/dashboard`
   - `/a/:accountId/dashboard`（总览）
   - `/a/:accountId/trades`（交易流水）
   - `/a/:accountId/analytics`（复盘分析）
   - `/a/:accountId/security/:market/:symbol`（持仓详情）
2. 管理员代管视角工作台业务路由统一组合为 `/u/:userId/a/:accountId` 前缀：
   - `/u/:userId/a/:accountId` -> 重定向至 `/u/:userId/a/:accountId/dashboard`
   - `/u/:userId/a/:accountId/dashboard`
   - `/u/:userId/a/:accountId/trades`
   - `/u/:userId/a/:accountId/analytics`
   - `/u/:userId/a/:accountId/security/:market/:symbol`
3. 非工作台路由（`/login`、`/admin/users`）不携带 `/a/:accountId` 前缀。

### 2.2 账户解析、规范化与旧链接兼容
1. **标签页内以 URL 为唯一事实来源**：当路径中携带有效 `:accountId`（属于当前有效用户）时，当前标签页必须加载并锁定该账户，不受其他标签页更新 `localStorage` 的影响。
2. **裸路径自动补全**：直接访问 `/dashboard`、`/trades`、`/analytics`、`/security/:market/:symbol`（以及对应 `/u/:userId/...` 裸路径）时：
   - 若用户存在可用账户，自动解析默认有效账户，并以 `replace` 方式规范化到含 `/a/:accountId` 的路径（不产生多余浏览器历史记录），同时保留原有其他查询参数（如 `strategyId`）及 `#hash`（如总览页 `#SH:600519`）。
   - 对于裸路径 `/security/:market/:symbol`（未显式指定账户），按证券所属市场推断币种（`US` -> `USD`，其余 -> `CNY`），优先匹配该币种账户，避免默认账户币种不匹配导致报错。
   - 若用户尚无任何资金账户，停留在裸路径等待创建账户。
3. **旧 `?accountId=` 查询参数兼容**：访问旧书签 `/security/:market/:symbol?accountId=xxx&strategyId=yyy`（含代管态）时，优先读取查询参数中的有效 `accountId`，并 `replace` 规范化为 `/a/xxx/security/:market/:symbol?strategyId=yyy`（移除冗余 `accountId` 查询参数）。
4. **非法 / 跨用户 `accountId` 回退**：若路径中的 `:accountId` 不存在或不属于当前有效用户（如手动修改 URL、跨用户复制链接），平滑回退至当前有效用户的默认账户，并以 `replace` 修正 URL。
5. **币种不匹配保持显式提示**：若用户在 `/a/:accountId/security/:market/:symbol` 显式指定了属于自己但与证券币种不匹配的账户，保留当前明确错误提示，不做静默篡改。

### 2.3 导航与交互联动
1. **顶栏切换账户**：
   - 在总览、交易流水、复盘分析页切换账户时，通过 `push` 更新 URL 中的 `:accountId`（支持浏览器前进/后退切回上一账户），并更新 `localStorage` 作为后续新开裸标签页的默认账户。在总览页切换账户时清理仅属于旧账户的 `#hash`。
   - 在个股详情页切换顶栏账户时，跳转到目标账户的首个活动持仓 `/a/:newAccountId/security/:market/:symbol?strategyId=...`；若目标账户无活动持仓，跳转到 `/a/:newAccountId/dashboard`。
   - 在非工作台页面（如 `/admin/users`）切换顶栏账户时，仅更新当前活跃账户并记录默认偏好，不强行离开当前页。
2. **主导航保留账户**：桌面端侧边栏与移动端底部栏在总览 / 交易流水 / 复盘分析间切换时，保持当前 `:accountId`（及代管 `/u/:userId` 前缀），菜单高亮状态准确。
3. **详情页内部操作保留与同步账户**：
   - 持仓列表点击跳转详情页、详情页左侧/顶部活动仓位切换个股时，统一使用 `/a/:accountId/security/:market/:symbol` 路径，不再在 query 中拼接 `accountId`。
   - 详情面板内部下拉切换同币种账户时，同步更新 URL 中的 `:accountId`。
4. **新建账户后同步 URL**：在顶栏新建账户弹窗或首页快速新建账户成功后，自动切换到新账户并将 URL 更新为新账户的 `/a/:newAccountId/...` 路径。
5. **管理员代管视角隔离**：进入目标用户代管视角或退出代管返回管理员本人时，不携带上一个用户的 `:accountId`，由目标用户上下文自动补全其有效账户。
6. **浏览器前进/后退与手动改地址栏**：URL 中 `:accountId` 变化时，自动同步全局活跃账户并刷新当前页面数据。

### 2.4 浏览器标签页标题
1. 工作台页面在 `document.title` 中附带当前活跃账户名：
   - 本人视角：`[<账户名>] <页面标题> - 交易账本`
   - 管理员代管视角：`[<目标用户展示名> · <账户名>] <页面标题> - 交易账本`（无账户时回退为 `[<目标用户展示名>] <页面标题> - 交易账本`）
2. 非工作台页面（如登录页、用户管理页）保持 `<页面标题> - 交易账本`。
3. 当前账户被重命名或切换后，标签页标题实时同步更新。

## 3. 非功能与约束

- 仅涉及前端路由、状态同步与测试改动，不改动后端接口契约与数据库结构（后端已支持非 API 路径 SPA History 回退）。
- 不允许删除或清空本地 `ledger.db`。
- 所有新增与修改方法必须具备清晰的中文注释。
- 禁止多标签页之间通过 `localStorage` 覆盖彼此已锁定在 URL 中的账户（被动刷新或切换已含 `:accountId` 的路由不得篡改其他标签页行为，且仅在用户显式切换/新建/默认回退时更新 `localStorage`）。

## 4. 验收标准

- [ ] 访问 `/dashboard`、`/trades`、`/analytics` 自动规范化为 `/a/<accountId>/...`（保留其他 query 和 `#hash`）。
- [ ] 访问旧格式 `/security/SH/600519?accountId=<id>&strategyId=<sid>` 自动迁移为 `/a/<id>/security/SH/600519?strategyId=<sid>`。
- [ ] 同时打开两个独立页面/标签页分别访问 `/a/<accA>/dashboard` 与 `/a/<accB>/dashboard`：各自刷新、在总览/流水/复盘间导航，均稳定展示各自账户且互不干扰。
- [ ] 在顶栏切换账户后 URL 路径同步更新，点击浏览器后退/前进可回到上一个账户。
- [ ] 访问不存在或不属于当前用户的 `/a/<invalid>/dashboard` 时自动回退到默认有效账户并修正 URL。
- [ ] 新建账户后自动切换到新账户路径 `/a/<newAccountId>/...`。
- [ ] 管理员代管视角下 URL 为 `/u/<userId>/a/<accountId>/...`，退出代管后回到管理员自己的 `/a/<adminAccountId>/dashboard`。
- [ ] 浏览器标签页标题正确展示当前账户名（及代管用户名），重命名账户后标题同步更新。
- [ ] 前端类型检查、单元测试与相关 E2E 测试全部通过。
