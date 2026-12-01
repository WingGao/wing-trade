"""管理员跨用户代管访问与全量读写权限、边界校验及审计归属集成测试。"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from importlib import import_module
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.deps import ACTING_USER_HEADER
from app.api.v1 import notifications as notifications_api
from app.market_data import MarketDataHub, MockQuoteProvider, QuoteCollector, QuoteSnapshot
from app.models.auth import User
from app.models.ledger import Account, AuditEvent
from tests.integration.test_auth_and_isolation import _build_test_app, _login_via_email
from tests.integration.test_quote_stream_api import _parse_sse_frame


class _FakeWeComChannel:
    """记录企微测试推送调用的假推送通道。"""

    def __init__(self) -> None:
        """初始化推送记录列表。"""
        self.sent: list[tuple[str, str]] = []

    def send_markdown(self, webhook_url: str, markdown_content: str) -> None:
        """捕获发送目标 URL 与 Markdown 内容。"""
        self.sent.append((webhook_url, markdown_content))


def test_admin_can_read_and_write_all_active_and_disabled_user_resources(tmp_path: Path) -> None:
    """验证管理员可对 ACTIVE 与 DISABLED 用户执行全量读写，互不污染自身且审计记录真实管理员。"""
    admin_client, factory, sender = _build_test_app(tmp_path)
    _login_via_email(admin_client, sender, "admin@example.com")

    # 邀请并激活 Alice 与 Bob，再邀请一个待激活 Charlie。
    alice_inv = admin_client.post(
        "/api/v1/admin/users/invite",
        json={"email": "alice@example.com", "displayName": "Alice"},
    )
    assert alice_inv.status_code == 201
    alice_id = alice_inv.json()["user"]["id"]

    bob_inv = admin_client.post(
        "/api/v1/admin/users/invite",
        json={"email": "bob@example.com", "displayName": "Bob"},
    )
    assert bob_inv.status_code == 201
    bob_id = bob_inv.json()["user"]["id"]

    charlie_inv = admin_client.post(
        "/api/v1/admin/users/invite",
        json={"email": "charlie@example.com", "displayName": "Charlie"},
    )
    assert charlie_inv.status_code == 201
    charlie_id = charlie_inv.json()["user"]["id"]

    alice_client = TestClient(admin_client.app)
    _login_via_email(alice_client, sender, "alice@example.com")
    bob_client = TestClient(admin_client.app)
    _login_via_email(bob_client, sender, "bob@example.com")

    # 管理员按 ID 查询用户资料接口正常；不存在返回 404；普通用户返回 403。
    detail = admin_client.get(f"/api/v1/admin/users/{alice_id}")
    assert detail.status_code == 200
    assert detail.json()["email"] == "alice@example.com"
    assert admin_client.get("/api/v1/admin/users/not-exists").status_code == 404
    assert alice_client.get(f"/api/v1/admin/users/{alice_id}").status_code == 403

    alice_headers = {ACTING_USER_HEADER: alice_id}
    bob_headers = {ACTING_USER_HEADER: bob_id}

    # /auth/me 始终返回真实登录的管理员，不受代管头影响。
    me = admin_client.get("/api/v1/auth/me", headers=alice_headers)
    assert me.status_code == 200
    assert me.json()["user"]["email"] == "admin@example.com"

    # 1. 账户管理：为 Alice 新建并编辑资金账户，不污染管理员与 Bob 的账户列表。
    admin_accounts_before = admin_client.get("/api/v1/accounts").json()
    alice_accounts_before = admin_client.get("/api/v1/accounts", headers=alice_headers).json()
    assert len(alice_accounts_before) == 1

    created_acc = admin_client.post(
        "/api/v1/accounts",
        json={
            "name": "Alice 华泰主户",
            "currency": "CNY",
            "broker": "华泰",
            "commissionRate": "0.00025",
            "commissionMin": "5",
            "commissionSide": "BOTH",
            "stampDutyRate": "0.0005",
            "stampDutySide": "SELL",
        },
        headers=alice_headers,
    )
    assert created_acc.status_code == 201, created_acc.text
    alice_new_acc_id = created_acc.json()["id"]

    patched_acc = admin_client.patch(
        f"/api/v1/accounts/{alice_new_acc_id}",
        json={"name": "Alice 华泰实盘户"},
        headers=alice_headers,
    )
    assert patched_acc.status_code == 200
    assert patched_acc.json()["name"] == "Alice 华泰实盘户"

    assert len(admin_client.get("/api/v1/accounts").json()) == len(admin_accounts_before)
    assert len(admin_client.get("/api/v1/accounts", headers=bob_headers).json()) == 1
    assert len(alice_client.get("/api/v1/accounts").json()) == 2

    # 2. 创建共享证券并在 Alice 账户买入、卖出预览、卖出、编辑、重算、止盈目标、自选与策略表。
    sec = admin_client.post(
        "/api/v1/securities",
        json={"market": "SH", "symbol": "600519", "name": "贵州茅台"},
    ).json()

    buy_resp = admin_client.post(
        "/api/v1/trades/buy",
        json={
            "accountId": alice_new_acc_id,
            "securityId": sec["id"],
            "executedAt": datetime(2026, 11, 10, 10, 0, tzinfo=UTC).isoformat(),
            "qty": "200",
            "price": "1500",
            "clientRequestId": "admin-for-alice-buy-1",
        },
        headers=alice_headers,
    )
    assert buy_resp.status_code == 201, buy_resp.text
    buy_id = buy_resp.json()["id"]

    # 管理员自身与 Bob 均无此笔交易，Alice 本人与管理员代管均可看到。
    assert admin_client.get("/api/v1/trades").json() == []
    assert admin_client.get("/api/v1/trades", headers=bob_headers).json() == []
    assert len(alice_client.get(f"/api/v1/trades?accountId={alice_new_acc_id}").json()) == 1

    # 卖出预览 + 正式卖出 + 批次止盈目标 + 编辑交易 + 重算 + 作废卖出。
    preview_resp = admin_client.post(
        "/api/v1/trades/sell/preview",
        json={
            "accountId": alice_new_acc_id,
            "securityId": sec["id"],
            "executedAt": datetime(2026, 11, 12, 10, 0, tzinfo=UTC).isoformat(),
            "qty": "100",
            "price": "1600",
            "matchingMethod": "EQUAL",
        },
        headers=alice_headers,
    )
    assert preview_resp.status_code == 200, preview_resp.text
    sell_resp = admin_client.post(
        "/api/v1/trades/sell",
        json={
            "accountId": alice_new_acc_id,
            "securityId": sec["id"],
            "executedAt": datetime(2026, 11, 12, 10, 0, tzinfo=UTC).isoformat(),
            "qty": "100",
            "price": "1600",
            "matchingMethod": "EQUAL",
            "clientRequestId": "admin-for-alice-sell-1",
        },
        headers=alice_headers,
    )
    assert sell_resp.status_code == 201, sell_resp.text
    sell_id = sell_resp.json()["id"]

    lots_resp = admin_client.get(
        f"/api/v1/securities/{sec['id']}/lots?accountId={alice_new_acc_id}",
        headers=alice_headers,
    )
    assert lots_resp.status_code == 200
    lot_id = lots_resp.json()["lots"][0]["id"]

    target_resp = admin_client.post(
        f"/api/v1/lots/{lot_id}/targets",
        json={"targetReturnPct": "0.18", "plannedSellQty": "100", "calculationBasis": "NET"},
        headers=alice_headers,
    )
    assert target_resp.status_code == 201, target_resp.text
    target_id = target_resp.json()["id"]
    assert (
        admin_client.patch(
            f"/api/v1/targets/{target_id}",
            json={"targetReturnPct": "0.20"},
            headers=alice_headers,
        ).status_code
        == 200
    )
    assert (
        admin_client.delete(f"/api/v1/targets/{target_id}", headers=alice_headers).status_code
        == 204
    )

    edit_resp = admin_client.patch(
        f"/api/v1/trades/{buy_id}",
        json={"memo": "管理员代为核对备注", "revision": 1},
        headers=alice_headers,
    )
    assert edit_resp.status_code == 200, edit_resp.text

    recalc_resp = admin_client.post(
        f"/api/v1/securities/{sec['id']}/recalculate?accountId={alice_new_acc_id}",
        headers=alice_headers,
    )
    assert recalc_resp.status_code == 200, recalc_resp.text

    void_resp = admin_client.post(
        f"/api/v1/trades/{sell_id}/void",
        json={"reason": "测试作废"},
        headers=alice_headers,
    )
    assert void_resp.status_code == 200, void_resp.text

    # 总览、持仓、复盘、周期均可正常读取。
    dash = admin_client.get(
        f"/api/v1/dashboard?accountId={alice_new_acc_id}&mode=cache",
        headers=alice_headers,
    )
    assert dash.status_code == 200
    assert dash.json()["accountId"] == alice_new_acc_id
    assert len(dash.json()["positions"]) == 1
    assert (
        admin_client.get(
            f"/api/v1/analytics/summary?accountId={alice_new_acc_id}", headers=alice_headers
        ).status_code
        == 200
    )
    assert (
        admin_client.get(
            f"/api/v1/cycles?accountId={alice_new_acc_id}&securityId={sec['id']}",
            headers=alice_headers,
        ).status_code
        == 200
    )

    # 3. 用户级资源：全局/个股止盈设置、买卖策略档位表、关注列表、企业微信配置与测试推送。
    assert (
        admin_client.put(
            "/api/v1/profit-settings",
            json={"targetReturnPct": "0.22", "calculationBasis": "NET", "alertEnabled": True},
            headers=alice_headers,
        ).status_code
        == 200
    )
    assert admin_client.get("/api/v1/profit-settings").json() is None
    assert alice_client.get("/api/v1/profit-settings").json()["targetReturnPct"] == "0.220000"

    assert (
        admin_client.put(
            f"/api/v1/securities/{sec['id']}/profit-settings",
            json={"targetReturnPct": "0.15", "calculationBasis": "GROSS", "alertEnabled": False},
            headers=alice_headers,
        ).status_code
        == 200
    )
    assert admin_client.get(f"/api/v1/securities/{sec['id']}/profit-settings").json() is None

    row_create = admin_client.post(
        f"/api/v1/securities/{sec['id']}/strategy-rows",
        json={"buyPrice": "1400", "buyQty": "100", "note": "管理员代录档位"},
        headers=alice_headers,
    )
    assert row_create.status_code == 201, row_create.text
    row_id = row_create.json()["id"]
    assert admin_client.get(f"/api/v1/securities/{sec['id']}/strategy-rows").json() == []
    assert len(alice_client.get(f"/api/v1/securities/{sec['id']}/strategy-rows").json()) == 1
    assert (
        admin_client.patch(
            f"/api/v1/securities/{sec['id']}/strategy-rows/{row_id}",
            json={"note": "已调整"},
            headers=alice_headers,
        ).status_code
        == 200
    )
    assert (
        admin_client.delete(
            f"/api/v1/securities/{sec['id']}/strategy-rows/{row_id}",
            headers=alice_headers,
        ).status_code
        == 204
    )

    wl_add = admin_client.post(
        f"/api/v1/watchlist?accountId={alice_new_acc_id}",
        json={"securityId": sec["id"], "targetBuyPrice": "1450", "alertEnabled": True},
        headers=alice_headers,
    )
    assert wl_add.status_code == 201, wl_add.text
    assert len(alice_client.get(f"/api/v1/watchlist?accountId={alice_new_acc_id}").json()) == 1
    assert (
        admin_client.delete(
            f"/api/v1/watchlist/{sec['id']}?accountId={alice_new_acc_id}",
            headers=alice_headers,
        ).status_code
        == 204
    )

    fake_channel = _FakeWeComChannel()
    prev_channel = notifications_api.get_wecom_channel()
    notifications_api.set_wecom_channel(fake_channel)
    try:
        wecom_url = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=alice-secret-key"
        save_wecom = admin_client.put(
            "/api/v1/notifications/wecom",
            json={"enabled": True, "webhookUrl": wecom_url},
            headers=alice_headers,
        )
        assert save_wecom.status_code == 200, save_wecom.text
        assert save_wecom.json()["configured"] is True
        # 管理员自身企微配置保持未配置。
        assert admin_client.get("/api/v1/notifications/wecom").json()["configured"] is False
        # 发送测试推送命中 Alice 的 Webhook 与显示名。
        test_wecom = admin_client.post("/api/v1/notifications/wecom/test", headers=alice_headers)
        assert test_wecom.status_code == 200, test_wecom.text
        assert len(fake_channel.sent) == 1
        assert fake_channel.sent[0][0] == wecom_url
        assert "Alice" in fake_channel.sent[0][1]
    finally:
        notifications_api.set_wecom_channel(prev_channel)

    # 4. 审计追踪：所有管理员代管写入的 AuditEvent.actor 必须为真实管理员邮箱。
    with factory() as session:
        actors = set(session.scalars(select(AuditEvent.actor)).all())
        assert actors == {"admin@example.com"}

    # 5. 禁用 Alice 后，Alice 本人返回 401，管理员仍可代管读写且不改变 DISABLED 状态。
    disable = admin_client.patch(
        f"/api/v1/admin/users/{alice_id}/status",
        json={"status": "DISABLED"},
    )
    assert disable.status_code == 200
    assert alice_client.get("/api/v1/accounts").status_code == 401

    disabled_accounts = admin_client.get("/api/v1/accounts", headers=alice_headers)
    assert disabled_accounts.status_code == 200
    assert len(disabled_accounts.json()) == 2
    disabled_buy = admin_client.post(
        "/api/v1/trades/buy",
        json={
            "accountId": alice_new_acc_id,
            "securityId": sec["id"],
            "executedAt": datetime(2026, 11, 15, 10, 0, tzinfo=UTC).isoformat(),
            "qty": "100",
            "price": "1520",
            "clientRequestId": "admin-for-disabled-alice-buy",
        },
        headers=alice_headers,
    )
    assert disabled_buy.status_code == 201, disabled_buy.text
    with factory() as session:
        alice_row = session.get(User, alice_id)
        assert alice_row is not None
        assert alice_row.status == "DISABLED"

    # 6. 边界拦截：INVITED 用户返回 422 且不得隐式创建账户；不存在用户返回 404。
    invited_headers = {ACTING_USER_HEADER: charlie_id}
    assert admin_client.get("/api/v1/accounts", headers=invited_headers).status_code == 422
    assert admin_client.get("/api/v1/dashboard", headers=invited_headers).status_code == 422
    with factory() as session:
        charlie_accounts = list(
            session.scalars(select(Account).where(Account.user_id == charlie_id)).all()
        )
        assert charlie_accounts == []

    missing_headers = {ACTING_USER_HEADER: "non-existent-user-id"}
    assert admin_client.get("/api/v1/accounts", headers=missing_headers).status_code == 404


def test_regular_user_cannot_impersonate_others_via_header_or_query(tmp_path: Path) -> None:
    """验证普通用户即使携带 X-Acting-User-Id 或 actingUserId 也无法越权访问他人数据。"""
    admin_client, _factory, sender = _build_test_app(tmp_path)
    admin_me = _login_via_email(admin_client, sender, "admin@example.com")
    admin_id = admin_me["user"]["id"]

    inv = admin_client.post(
        "/api/v1/admin/users/invite",
        json={"email": "member@example.com", "displayName": "Member"},
    )
    assert inv.status_code == 201
    member_id = inv.json()["user"]["id"]

    member_client = TestClient(admin_client.app)
    _login_via_email(member_client, sender, "member@example.com")

    # 普通用户携带自己的 ID 视为本人正常请求。
    assert (
        member_client.get("/api/v1/accounts", headers={ACTING_USER_HEADER: member_id}).status_code
        == 200
    )

    # 普通用户携带管理员 ID（请求头或查询参数）一律返回 403。
    assert (
        member_client.get("/api/v1/accounts", headers={ACTING_USER_HEADER: admin_id}).status_code
        == 403
    )
    assert (
        member_client.get(f"/api/v1/accounts?actingUserId={admin_id}").status_code
        == 403
    )
    assert (
        member_client.get(
            "/api/v1/notifications/wecom", headers={ACTING_USER_HEADER: admin_id}
        ).status_code
        == 403
    )
    assert (
        member_client.post(
            "/api/v1/accounts",
            json={"name": "越权账户", "currency": "CNY"},
            headers={ACTING_USER_HEADER: admin_id},
        ).status_code
        == 403
    )


def test_admin_sse_quote_stream_with_acting_user_query_param(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证管理员通过 ?actingUserId= 建立 SSE 行情流时仅订阅目标用户标的，且普通用户被拒 403。"""
    admin_client, factory, sender = _build_test_app(tmp_path)
    _login_via_email(admin_client, sender, "admin@example.com")

    inv = admin_client.post(
        "/api/v1/admin/users/invite",
        json={"email": "stream-user@example.com", "displayName": "StreamUser"},
    )
    assert inv.status_code == 201
    target_id = inv.json()["user"]["id"]

    user_client = TestClient(admin_client.app)
    _login_via_email(user_client, sender, "stream-user@example.com")

    admin_sec = admin_client.post(
        "/api/v1/securities",
        json={"market": "SH", "symbol": "600519", "name": "贵州茅台"},
    ).json()
    target_sec = admin_client.post(
        "/api/v1/securities",
        json={"market": "SZ", "symbol": "000001", "name": "平安银行"},
    ).json()

    assert (
        admin_client.post(
            "/api/v1/watchlist",
            json={"securityId": admin_sec["id"]},
        ).status_code
        == 201
    )
    assert (
        admin_client.post(
            "/api/v1/watchlist",
            json={"securityId": target_sec["id"]},
            headers={ACTING_USER_HEADER: target_id},
        ).status_code
        == 201
    )

    router_module = import_module("app.api.v1.router")
    provider = MockQuoteProvider()
    collector = QuoteCollector(provider)
    now = datetime.now(UTC)
    hub = MarketDataHub(
        quote_service=collector.service,
        provider=provider,
        session_factory=factory,
        broadcast_coalesce_seconds=0.0,
        now=lambda: now,
    )
    collector.service.bind_hub(hub)
    monkeypatch.setattr(router_module, "quote_collector", collector)
    monkeypatch.setattr(router_module, "quote_hub", hub)

    hub.publish(
        {
            "SH:600519": QuoteSnapshot(
                symbol="SH:600519",
                last_price=Decimal("1520.00"),
                prev_close=Decimal("1500.00"),
                change_pct=Decimal("1.333333"),
                source_time=now,
                fetched_at=now,
                provider="mock",
            ),
            "SZ:000001": QuoteSnapshot(
                symbol="SZ:000001",
                last_price=Decimal("12.34"),
                prev_close=Decimal("12.00"),
                change_pct=Decimal("2.833333"),
                source_time=now,
                fetched_at=now,
                provider="mock",
            ),
        }
    )

    admin_cookies = dict(admin_client.cookies)
    user_cookies = dict(user_client.cookies)
    admin_id = admin_client.get("/api/v1/auth/me").json()["user"]["id"]

    async def _run() -> None:
        transport = httpx.ASGITransport(app=admin_client.app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
            cookies=admin_cookies,
        ) as async_admin:
            async def _close_after_subscribe() -> None:
                for _ in range(50):
                    if hub._subscribers:
                        break
                    await asyncio.sleep(0.01)
                await asyncio.sleep(0.02)
                hub.close_all_subscribers()

            closer = asyncio.create_task(_close_after_subscribe())
            resp = await async_admin.get(f"/api/v1/quotes/stream?actingUserId={target_id}")
            await closer
            assert resp.status_code == 200
            frames = [chunk.splitlines() for chunk in resp.text.split("\n\n") if chunk.strip()]
            event_name, payload = _parse_sse_frame(frames[0])
            assert event_name == "snapshot"
            assert payload is not None
            symbols = {item["symbol"] for item in payload["quotes"]}
            assert symbols == {"SZ:000001"}

        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
            cookies=user_cookies,
        ) as async_user:
            denied = await async_user.get(f"/api/v1/quotes/stream?actingUserId={admin_id}")
            assert denied.status_code == 403

    asyncio.run(_run())

