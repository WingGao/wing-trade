# 执行计划：管理员跨用户访问与全量读写操作

## 1. 有序实施清单

### 阶段一：后端有效用户上下文与接口适配
1. **扩展后端鉴权依赖 (`backend/app/api/deps.py`)**
   - 新增 `ACTING_USER_HEADER`、`ACTING_USER_QUERY_PARAM`、`resolve_acting_user` 与 `get_effective_user`。
   - 确认 `get_current_user`、`require_admin`、`request_actor` 保持绑定真实登录用户（不随代管切换）。
2. **新增管理员单用户查询接口 (`backend/app/api/v1/admin.py`)**
   - 新增 `GET /api/v1/admin/users/{user_id}`（`require_admin` 鉴权，不存在返回 404）。
3. **切换业务接口至 `get_effective_user`**
   - 更新 `backend/app/api/v1/router.py` 全部账户级与用户级业务接口（账户、自选、交易、持仓、批次、周期、止盈目标、复盘汇总、全局/个股止盈设置、重算、行情与 SSE、首页总览、策略档位表）。
   - 更新 `backend/app/api/v1/notifications.py` 的企业微信配置读取、保存与测试发送接口。
   - 保持 `auth.py`、`admin.py`、`market.py` 与公共 `/securities*` 接口使用 `get_current_user` / `require_admin`。
4. **补充后端集成测试 (`backend/tests/integration/test_admin_acting_access.py`)**
   - 覆盖管理员访问 `ACTIVE` 与 `DISABLED` 用户的全量读写操作：账户列表/新建/费率更新、买卖/编辑/作废交易、批次重算、止盈目标、全局/个股止盈设置、策略档位表、关注列表、企业微信配置读写与测试、`/quotes/stream`（Query `actingUserId`）与多用户并发互不污染。
   - 覆盖权限边界：普通用户携带 `X-Acting-User-Id` / `actingUserId` 返回 403；管理员访问 `INVITED` 用户返回 422；访问不存在用户返回 404；`GET /admin/users/{id}` 权限校验。
   - 覆盖审计校验：管理员代操作后 `AuditEvent.actor` 记录真实管理员邮箱，且 `/auth/me` 仍返回管理员信息。

### 阶段二：前端多标签页 URL 上下文与 UI 改造
5. **新增路径工具与 API Header 注入**
   - 新增 `frontend/src/utils/workspaceRoute.ts`（`buildWorkspacePath`、`stripActingPrefix`）。
   - 更新 `frontend/src/api/client.ts`：新增 `setActingUserId`、`getActingUserId`、自动附带 `X-Acting-User-Id`（排除 `/auth/` 与 `/admin/`）、新增 `api.adminUser(userId)`。
6. **扩展 Store 状态隔离**
   - 更新 `frontend/src/stores/auth.ts`：新增 `actingUser`、`isActingAs`、`effectiveUserId`、`enterActingUser`、`clearActingUser`。
   - 更新 `frontend/src/stores/accounts.ts`：以 `auth.effectiveUserId` 隔离 `localStorage` 键与缓存加载。
   - 更新 `frontend/src/stores/quotes.ts`：SSE URL 附带 `actingUserId` 并在有效用户切换时安全重连。
   - 检查 `frontend/src/stores/ledger.ts` 与 `frontend/src/stores/watchlist.ts`：按需提供 `reset()` 供上下文切换时清空旧用户快照。
7. **扩展路由表与全局守卫 (`frontend/src/router/index.ts`)**
   - 注册 `/u/:userId` 及其 4 个业务子路由。
   - 在 `beforeEach` 校验管理员身份、拦截本人 ID 重定向、加载并校验目标用户（拦截 `INVITED` / 不存在），在 `afterEach` 更新带目标用户标识的 `document.title`。
8. **适配全局布局与页面入口**
   - 更新 `frontend/src/App.vue`：监听 `auth.effectiveUserId` 刷新上下文；桌面端与移动端导航使用 `buildWorkspacePath` / `stripActingPrefix`；新增醒目的桌面端与移动端代管横幅（含「已禁用」标签及「返回我的账户」按钮）。
   - 更新 `frontend/src/pages/DashboardPage.vue`、`frontend/src/pages/SecurityDetailPage.vue` 中所有业务内跳转使用 `buildWorkspacePath`。
   - 更新 `frontend/src/pages/AdminUsersPage.vue`：操作列新增新标签页打开的「进入账户」链接（仅 `ACTIVE` / `DISABLED` 且非本人显示），并同步说明文案。

### 阶段三：联调与质量验证
9. 运行后端全量单元测试与集成测试。
10. 运行前端类型检查与生产构建。
11. 按 `trellis-check` 做跨层一致性与规范检查，并在收尾时确认是否更新 `.trellis/spec/`。

---

## 2. 验证命令

```bash
# 后端全量测试（包含新增的管理员代管测试与既有隔离测试）
cd backend && pytest

# 后端定向回归（快速验证权限与隔离）
cd backend && pytest tests/integration/test_auth_and_isolation.py tests/integration/test_admin_acting_access.py tests/integration/test_quote_stream_api.py

# 前端类型检查与构建
cd frontend && npm run type-check && npm run build
```

---

## 3. 高风险文件与回滚点

| 文件 | 风险点 | 防护措施 |
|---|---|---|
| `backend/app/api/deps.py` | 鉴权核心入口，逻辑错误可能影响所有登录接口 | 保留 `get_current_user`、`require_admin`、`request_actor` 原样，仅新增 `get_effective_user` 并补全 401/403/404/422 单测与集成测试 |
| `backend/app/api/v1/router.py` | 路由数量多（30+），容易遗漏某个接口未替换为 `get_effective_user` 或误替换 `actor` | 改完后全局 grep 检查 `router.py` 中所有 `get_current_user` 残留，逐一核对仅公共证券接口保留 |
| `frontend/src/router/index.ts` & `App.vue` | 路由守卫与 Store 监听顺序不当可能引发死循环或旧账户 ID 闪发请求 | `beforeEach` 同步设置 `actingUserId`；`App.vue` 在 `effectiveUserId` 变化时先清空旧 Store 再加载新账户 |
| `frontend/src/pages/DashboardPage.vue` & `SecurityDetailPage.vue` | 内部跳转漏加 `/u/:userId` 前缀会导致点进个股详情时意外跳回管理员自己 | 改完后全局 grep 所有 `router.push` / `router.replace` / `router-link` 逐项复核 |

**回滚点**：全程无数据库迁移、无本地 `ledger.db` 破坏性操作，按 Git 提交即可完整无损回滚。

---

## 4. 进入 Phase 2 前检查项

- [x] `prd.md` 已完成收敛检查，无阻塞开放问题
- [x] `design.md` 已完成前后端边界、契约与风险设计
- [x] `implement.md` 已明确实施步骤与验证命令
- [ ] 待用户审阅并明确批准最终规划摘要后，再执行 `task.py start 12-01-admin-user-account-access` 进入实施阶段
