# 管理员跨用户代管上下文契约

## Scenario: 管理员多标签页 URL 代管与后端有效主体解析

### 1. Scope / Trigger

- 触发条件：新增或修改任何归属于用户/资金账户的业务 API 接口（`backend/app/api/v1/`）、SSE 订阅接口、前端工作台路由跳转、或按用户隔离的前端 Store / 本地存储键。
- 属于跨层认证与数据隔离核心契约：必须严格区分「真实登录操作人（Actor）」与「有效业务归属主体（Effective User）」，并确保多标签页并行代管不同用户时互不串扰。

### 2. Signatures

- 后端依赖（`backend/app/api/deps.py`）：
  - `ACTING_USER_HEADER = "X-Acting-User-Id"`
  - `ACTING_USER_QUERY_PARAM = "actingUserId"`
  - `resolve_acting_user(session: Session, current_user: User, target_user_id: str | None) -> User`
  - `get_effective_user(request: Request, current_user: User = Depends(get_current_user), session: Session = Depends(get_db)) -> User`
  - `request_actor(current_user: User = Depends(get_current_user)) -> str`（始终返回真实登录操作人邮箱）
- 管理员用户资料接口（`backend/app/api/v1/admin.py`）：
  - `GET /api/v1/admin/users/{user_id}`（`require_admin` 保护，返回 `AuthUser`）
- 前端路径与上下文接口：
  - `frontend/src/utils/workspaceRoute.ts`：`buildWorkspacePath(path, actingUserId)`、`stripActingPrefix(path)`、`isWorkspaceBusinessPath(path)`
  - `frontend/src/api/client.ts`：`setActingUserId(userId)`、`getActingUserId()`
  - `frontend/src/stores/auth.ts`：`actingUser`、`isActingAs`、`effectiveUserId`、`contextReady`、`enterActingUser(userId)`、`clearActingUser()`

### 3. Contracts

- **请求头与 SSE 查询参数**：
  - 前端所有非 `/auth/`、非 `/admin/` 的业务请求在代管态自动附带 `X-Acting-User-Id: <targetUserId>`；
  - 浏览器 `EventSource` 不支持自定义请求头，`/api/v1/quotes/stream` 通过查询参数 `actingUserId=<targetUserId>` 透传；
  - 代管目标严禁写入服务端登录 Cookie 或跨标签页共享 `localStorage` 全局切换键，仅由当前标签页 URL `/u/:userId/...` 与标签页内存状态驱动。
- **后端依赖选择**：
  - 账户级与用户级业务接口（账户、自选、交易、持仓、批次、止盈目标、全局/个股止盈设置、策略档位表、企微通知、行情与 SSE、首页总览）**必须**依赖 `get_effective_user`；
  - 认证（`/auth/*`）、管理员后台（`/admin/*`）、审计操作人（`request_actor`）与全局共享证券接口（`/securities*`、`market.py`）**必须**保留 `get_current_user` / `require_admin`。
- **前端路由与状态隔离**：
  - 工作台业务跳转（总览、流水、复盘、个股详情）必须通过 `buildWorkspacePath` 生成路径，确保 `/u/:userId` 前缀不丢失；
  - 按用户隔离的本地存储与缓存（如 `useAccountsStore`）必须使用 `auth.effectiveUserId` 而非 `auth.user?.id`；
  - `App.vue` 仅在 `auth.contextReady` 为真后响应 `auth.effectiveUserId` 拉取账户与建连 SSE，并对 `<router-view>` 绑定 `:key="auth.effectiveUserId"` 防止同标签页切换视角残留本地状态。

### 4. Validation & Error Matrix

| 条件 | 必须结果 |
|---|---|
| 未传代管标识或代管 ID 等于本人 | 返回 `current_user`，行为与普通请求完全一致 |
| 普通用户（`role != ADMIN`）传入非本人代管 ID（Header 或 Query） | `ForbiddenError`（HTTP `403`） |
| 管理员传入不存在的目标用户 ID | `EntityNotFoundError`（HTTP `404`） |
| 管理员传入状态为 `INVITED` 的目标用户 ID | `ValidationError`（HTTP `422`），且不得隐式创建默认账户 |
| 管理员传入状态为 `ACTIVE` 或 `DISABLED` 的目标用户 ID | 允许全部账户级与用户级读写；不改变目标用户原状态；`AuditEvent.actor` 仍记录真实管理员邮箱 |
| 前端普通用户访问 `/u/:userId/...` | 路由守卫拦截重定向至 `/dashboard` |
| 前端管理员访问 `/u/<本人ID>/...` | 自动剥离前缀重定向至普通自身路由 |

### 5. Good / Base / Bad Cases

- **Good**：管理员在 `/admin/users` 点击「进入账户」同时新开标签页 A（`/u/<alice>/dashboard`）与标签页 B（`/u/<bob>/dashboard`），两页独立携带各自 `X-Acting-User-Id` 与 SSE `actingUserId`，并可对 `ACTIVE`/`DISABLED` 用户执行全量读写，审计记录均为管理员邮箱。
- **Base**：普通用户或管理员不进入代管路径时，不附带代管头，全部读写行为与既有系统完全一致。
- **Bad**：新增业务路由直接写 `Depends(get_current_user)` 导致管理员代管时读写错落到管理员自己名下；或把代管用户写入 `localStorage` 全局键/Cookie 导致多标签页互相覆盖。

### 6. Tests Required

- 后端集成测试（`backend/tests/integration/test_admin_acting_access.py`）：
  - 管理员对 `ACTIVE` 与 `DISABLED` 用户的全量读写覆盖（账户、交易、批次、止盈、策略表、自选、企微配置与测试、SSE `?actingUserId=`）；
  - 普通用户越权 `403`、`INVITED` 用户 `422`（且零账户创建）、不存在用户 `404`、`/auth/me` 保持真实管理员、`AuditEvent.actor == 管理员邮箱`。
- 前端单测（`frontend/e2e/workspace_route.unit.spec.ts`）：
  - 校验 `isWorkspaceBusinessPath`、`stripActingPrefix`、`buildWorkspacePath` 在代管与普通路径下的边界行为。

### 7. Wrong vs Correct

#### Wrong

```python
@router.post("/some-user-resource")
def create_resource(
    current_user: User = Depends(get_current_user),  # 错误：代管视角下会写入管理员名下
    session: Session = Depends(get_db),
):
    ...
```

#### Correct

```python
@router.post("/some-user-resource")
def create_resource(
    effective_user: User = Depends(get_effective_user),  # 正确：按代管上下文解析归属主体
    actor: str = Depends(request_actor),                 # 正确：审计仍记录真实管理员
    session: Session = Depends(get_db),
):
    ...
```
