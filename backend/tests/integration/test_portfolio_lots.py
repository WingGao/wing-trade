"""批次估值、止盈继承与重建在隔离 SQLite 中的行为回归。"""

from __future__ import annotations

import asyncio
from collections.abc import Generator
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.utils import begin_write
from app.db.base import Base
from app.db.session import create_engine_for_url
from app.domain.exceptions import InsufficientLotQtyError
from app.main import create_app
from app.market_data import MockQuoteProvider, QuoteCollector, QuoteSnapshot
from app.models.ledger import (
    Account,
    AuditEvent,
    Cycle,
    Lot,
    ProfitTarget,
    QuoteCache,
    Security,
    Strategy,
    Trade,
    TradeMatch,
)
from app.services.dashboard import DashboardService
from app.services.ledger import TradeLedgerService
from app.services.recalculate import RecalculationService


@pytest.fixture
def ledger_context() -> Generator[tuple[Session, Account, Security, Strategy], None, None]:
    """为每个测试新建内存库，不接触项目中的真实账本。"""
    engine = create_engine_for_url("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        account = Account(name="测试账户", currency="CNY")
        security = Security(market="SH", symbol="600519", name="贵州茅台")
        session.add_all([account, security])
        session.flush()
        strategy = Strategy(account_id=account.id, name="DEFAULT")
        session.add(strategy)
        session.commit()
        yield session, account, security, strategy
    engine.dispose()


def _buy(
    context: tuple[Session, Account, Security, Strategy],
    *,
    day: int,
    qty: str,
    price: str = "10",
) -> Trade:
    """创建具有可核对交易锚点的测试买入。"""
    session, account, security, strategy = context
    return TradeLedgerService(session).buy(
        account_id=account.id,
        security_id=security.id,
        strategy_id=strategy.id,
        executed_at=datetime(2026, 11, day, tzinfo=UTC),
        qty=qty,
        price=price,
        client_request_id=f"buy-{security.id}-{strategy.id}-{day}",
    )


def _sell(context: tuple[Session, Account, Security, Strategy], *, day: int, qty: str) -> Trade:
    """创建用于验证均分和利润归属的卖出。"""
    session, account, security, strategy = context
    return TradeLedgerService(session).sell(
        account_id=account.id,
        security_id=security.id,
        strategy_id=strategy.id,
        executed_at=datetime(2026, 11, day, tzinfo=UTC),
        qty=qty,
        price="12",
        matching_method="EQUAL",
    )


def _api(session: Session) -> TestClient:
    """将 HTTP 依赖指向当前隔离数据库。"""
    from tests.auth_helpers import attach_default_admin_auth

    application = create_app(create_tables=False)

    def override_db() -> Generator[Session, None, None]:
        """复用测试会话，让 HTTP 与数据库断言检查同一隔离状态。"""
        yield session

    application.dependency_overrides[get_db] = override_db
    attach_default_admin_auth(application, session)
    return TestClient(application)


def test_profit_setting_inheritance_reads_without_materializing_targets(ledger_context) -> None:
    """三层覆盖逐级生效；清空批次和个股覆盖后恢复继承，GET 不生成目标。"""
    session, account, security, strategy = ledger_context
    buy = _buy(ledger_context, day=1, qty="100")
    lot_id = buy.lot.id
    with _api(session) as client:
        global_result = client.put("/api/v1/profit-settings", json={"targetReturnPct": "0.1"})
        assert global_result.status_code == 200
        url = f"/api/v1/securities/{security.id}/lots?accountId={account.id}"
        inherited = client.get(url).json()["lots"][0]
        assert inherited["effectiveTarget"]["source"] == "GLOBAL"
        assert Decimal(inherited["effectiveTarget"]["targetPriceEstimate"]) == Decimal("11")
        assert session.scalar(select(func.count()).select_from(ProfitTarget)) == 0
        response = client.put(
            f"/api/v1/securities/{security.id}/profit-settings",
            json={"targetReturnPct": "0.2", "calculationBasis": "GROSS"},
        )
        assert response.status_code == 200
        assert client.get(url).json()["lots"][0]["effectiveTarget"]["source"] == "SECURITY"
        target = client.post(
            f"/api/v1/lots/{lot_id}/targets",
            json={
                "targetReturnPct": "0.3",
                "plannedSellQty": "100",
            },
        )
        assert target.status_code == 201
        assert client.get(url).json()["lots"][0]["effectiveTarget"]["source"] == "LOT"
        client.delete(f"/api/v1/targets/{target.json()['id']}")
        assert client.get(url).json()["lots"][0]["effectiveTarget"]["source"] == "SECURITY"
        # 已取消的完整目标不能阻止再次为全部剩余股数设置目标。
        replacement = client.post(
            f"/api/v1/lots/{lot_id}/targets",
            json={
                "targetReturnPct": "0.4",
                "plannedSellQty": "100",
            },
        )
        assert replacement.status_code == 201
        client.delete(f"/api/v1/targets/{replacement.json()['id']}")
        client.put(
            f"/api/v1/securities/{security.id}/profit-settings", json={"targetReturnPct": None}
        )
        assert client.get(url).json()["lots"][0]["effectiveTarget"]["source"] == "GLOBAL"
        assert session.scalar(select(func.count()).select_from(ProfitTarget)) == 2
        assert (
            client.put("/api/v1/profit-settings", json={"targetReturnPct": "-0.1"}).status_code
            == 422
        )


def test_lots_include_partial_sale_pnl_quote_and_descending_order(ledger_context) -> None:
    """未结清批次部分卖出的差价也计入个股收益，浮盈只计算剩余持仓。"""
    session, account, security, _ = ledger_context
    first = _buy(ledger_context, day=1, qty="10")
    second = _buy(ledger_context, day=2, qty="4", price="11")
    _sell(ledger_context, day=3, qty="6")
    session.add(
        QuoteCache(
            security_id=security.id,
            last_price=Decimal("12"),
            provider="test",
            fetched_at=datetime.now(UTC),
            is_stale=False,
        )
    )
    session.commit()
    with _api(session) as client:
        result = client.get(f"/api/v1/securities/{security.id}/lots?accountId={account.id}")
        assert result.status_code == 200
        body = result.json()
        assert [lot["buyTradeId"] for lot in body["lots"]] == [second.id, first.id]
        assert Decimal(body["realizedPnl"]) == Decimal("9")
        assert body["summary"] == {
            "remainingQty": "8.0000",
            "remainingCost": "81.0000",
            "realizedPnl": "9.0000",
            "unrealizedPnl": "15.0000",
            "lastSellPrice": "12.000000",
            "lastSellExecutedAt": "2026-11-03T08:00:00+08:00",
            "vsLastSellPct": "0.000000",
        }
        assert body["quote"]["provider"] == "test"
        assert Decimal(body["lots"][0]["unrealizedPnl"]) == Decimal("1")
        assert Decimal(body["lots"][1]["unrealizedPnl"]) == Decimal("14")
        with_closed = client.get(
            f"/api/v1/securities/{security.id}/lots?accountId={account.id}&includeClosed=true"
        )
        assert with_closed.status_code == 200
        assert with_closed.json()["summary"] == body["summary"]
        trades = client.get("/api/v1/trades").json()
        assert trades[0]["side"] == "SELL"
        assert trades[0]["symbol"] == "600519"
        assert trades[0]["name"] == "贵州茅台"


def test_lots_summary_ignores_closed_lots_and_preserves_null_quote(ledger_context) -> None:
    """汇总只统计剩余批次，结清开关不改变口径，缺价与空仓的总浮盈均为空。"""
    session, account, security, _ = ledger_context
    _buy(ledger_context, day=1, qty="10")
    _sell(ledger_context, day=2, qty="10")
    _buy(ledger_context, day=3, qty="4", price="11")
    _sell(ledger_context, day=4, qty="2")
    session.add(
        QuoteCache(
            security_id=security.id,
            last_price=Decimal("12"),
            provider="test",
            fetched_at=datetime.now(UTC),
            is_stale=False,
        )
    )
    session.commit()
    url = f"/api/v1/securities/{security.id}/lots?accountId={account.id}"
    with _api(session) as client:
        active_only = client.get(url)
        assert active_only.status_code == 200
        summary = active_only.json()["summary"]
        assert summary == {
            "remainingQty": "2.0000",
            "remainingCost": "22.0000",
            "realizedPnl": "22.0000",
            "unrealizedPnl": "2.0000",
            "lastSellPrice": "12.000000",
            "lastSellExecutedAt": "2026-11-04T08:00:00+08:00",
            "vsLastSellPct": "0.000000",
        }
        assert active_only.json()["realizedPnl"] == summary["realizedPnl"]

        with_closed = client.get(f"{url}&includeClosed=true")
        assert with_closed.status_code == 200
        assert len(with_closed.json()["lots"]) == 2
        assert with_closed.json()["summary"] == summary

        quote_row = session.get(QuoteCache, security.id)
        assert quote_row is not None
        session.delete(quote_row)
        session.commit()
        without_quote = client.get(url).json()["summary"]
        assert without_quote == {**summary, "unrealizedPnl": None, "vsLastSellPct": None}

        session.add(
            QuoteCache(
                security_id=security.id,
                last_price=Decimal("12"),
                provider="test",
                fetched_at=datetime.now(UTC),
                is_stale=False,
            )
        )
        session.commit()
        _sell(ledger_context, day=5, qty="2")
        no_open_lots = client.get(f"{url}&includeClosed=true")
        assert no_open_lots.status_code == 200
        assert no_open_lots.json()["summary"] == {
            "remainingQty": "0.0000",
            "remainingCost": "0.0000",
            "realizedPnl": "24.0000",
            "unrealizedPnl": None,
            "lastSellPrice": "12.000000",
            "lastSellExecutedAt": "2026-11-05T08:00:00+08:00",
            "vsLastSellPct": "0.000000",
        }


def _snapshot(session: Session) -> tuple[list, list, list]:
    """捕获派生数值与稳定编号，忽略预期追加的审计事件。"""
    lots = sorted(
        (lot.id, lot.remaining_qty, lot.remaining_cost, lot.cycle_id)
        for lot in session.scalars(select(Lot))
    )
    matches = sorted(
        (match.id, match.lot_id, match.matched_qty, match.realized_pnl)
        for match in session.scalars(select(TradeMatch))
    )
    cycles = sorted(
        (cycle.id, cycle.status, cycle.opened_at, cycle.closed_at)
        for cycle in session.scalars(select(Cycle))
    )
    return lots, matches, cycles


def test_rebuild_preserves_facts_targets_other_scopes_and_is_repeatable(ledger_context) -> None:
    """重建修复损坏投影、保留事实和止盈，并且不影响其他个股/策略。"""
    session, account, security, strategy = ledger_context
    first = _buy(ledger_context, day=1, qty="10")
    second = _buy(ledger_context, day=2, qty="4", price="11")
    _sell(ledger_context, day=3, qty="6")
    target = ProfitTarget(
        lot_id=first.lot.id,
        target_return_pct=Decimal("0.1"),
        planned_sell_qty=Decimal("1"),
        calculation_basis="NET",
        status="ACTIVE",
    )
    other_security = Security(market="SZ", symbol="000001", name="平安银行")
    other_strategy = Strategy(account_id=account.id, name="其他策略")
    session.add_all([target, other_security, other_strategy])
    session.flush()
    _buy((session, account, other_security, strategy), day=1, qty="2")
    _buy((session, account, security, other_strategy), day=1, qty="3")
    session.commit()
    original_trades = {
        trade.id: (
            trade.qty,
            trade.price,
            trade.gross_amount,
            trade.fees_total,
            trade.status,
            trade.client_request_id,
            trade.revision,
        )
        for trade in session.scalars(select(Trade))
    }
    other_lots = {
        lot.id: (lot.remaining_qty, lot.remaining_cost, lot.cycle_id)
        for lot in session.scalars(select(Lot))
        if lot.security_id != security.id or lot.strategy_id != strategy.id
    }
    target_id = target.id
    old_lot_id = first.lot.id
    audit_count = session.scalar(select(func.count()).select_from(AuditEvent))
    # 直接模拟派生数据损坏，不能从残余字段当成事实重建。
    first.lot.remaining_qty = Decimal("1")
    first.lot.remaining_cost = Decimal("1")
    session.commit()
    begin_write(session)
    result = RecalculationService(session).rebuild(
        account_id=account.id,
        security_id=security.id,
        strategy_id=strategy.id,
    )
    session.commit()
    assert result == {"rebuiltLots": 2, "rebuiltMatches": 2}
    assert session.get(Lot, old_lot_id).remaining_qty == Decimal("7")
    assert session.get(Lot, second.lot.id).remaining_qty == Decimal("1")
    assert session.get(ProfitTarget, target_id).lot_id == old_lot_id
    assert session.scalar(select(func.count()).select_from(AuditEvent)) > audit_count
    assert {
        trade.id: (
            trade.qty,
            trade.price,
            trade.gross_amount,
            trade.fees_total,
            trade.status,
            trade.client_request_id,
            trade.revision,
        )
        for trade in session.scalars(select(Trade))
    } == original_trades
    assert {
        lot.id: (lot.remaining_qty, lot.remaining_cost, lot.cycle_id)
        for lot in session.scalars(select(Lot))
        if lot.id in other_lots
    } == other_lots
    first_snapshot = _snapshot(session)
    begin_write(session)
    RecalculationService(session).rebuild(
        account_id=account.id,
        security_id=security.id,
        strategy_id=strategy.id,
    )
    session.commit()
    assert _snapshot(session) == first_snapshot
    assert session.execute(text("PRAGMA foreign_key_check")).all() == []


def test_rebuild_failure_rolls_back_deletions_and_targets(ledger_context) -> None:
    """事实缺量时重建失败，事务回滚恢复原批次、匹配和目标。"""
    session, account, security, strategy = ledger_context
    buy = _buy(ledger_context, day=1, qty="10")
    sell = _sell(ledger_context, day=2, qty="5")
    session.add(
        ProfitTarget(
            lot_id=buy.lot.id,
            target_return_pct=Decimal("0.1"),
            planned_sell_qty=Decimal("1"),
            calculation_basis="NET",
            status="ACTIVE",
        )
    )
    sell.qty = Decimal("20")
    session.commit()
    before = _snapshot(session)
    with pytest.raises(InsufficientLotQtyError):
        begin_write(session)
        try:
            RecalculationService(session).rebuild(
                account_id=account.id,
                security_id=security.id,
                strategy_id=strategy.id,
            )
        except Exception:
            session.rollback()
            raise
    assert _snapshot(session) == before
    assert session.scalar(select(func.count()).select_from(ProfitTarget)) == 1


def test_dashboard_market_value_does_not_publish_partial_subtotal(ledger_context) -> None:
    """市值与同份估值一致，缺少任一持仓行情时不能展示部分合计。"""
    session, account, security, strategy = ledger_context
    _buy(ledger_context, day=1, qty="10")
    now = datetime.now(UTC)
    provider = MockQuoteProvider(
        {
            f"SH:{security.symbol}": QuoteSnapshot(
                symbol=f"SH:{security.symbol}",
                last_price=Decimal("12"),
                source_time=now,
                fetched_at=now,
                provider="test",
            )
        }
    )
    service = DashboardService(QuoteCollector(provider))
    complete = asyncio.run(service.build(session, account_id=account.id, mode="manual", now=now))
    assert complete["summary"]["marketValue"] == Decimal("120")
    other = Security(market="SZ", symbol="000001", name="平安银行")
    session.add(other)
    session.flush()
    _buy((session, account, other, strategy), day=1, qty="10")
    partial = asyncio.run(service.build(session, account_id=account.id, mode="cache", now=now))
    assert partial["summary"]["valuationStatus"] == "partial"
    assert partial["summary"]["marketValue"] is None


def test_equal_preview_and_confirmation_have_identical_profit_allocations(ledger_context) -> None:
    """自动等量预览与明确批次确认逐字段相同，原始成本差价计入收益。"""
    session, account, security, _ = ledger_context
    _buy(ledger_context, day=1, qty="10", price="10")
    _buy(ledger_context, day=2, qty="4", price="11")
    payload = {
        "accountId": account.id,
        "securityId": security.id,
        "executedAt": datetime(2026, 11, 3, tzinfo=UTC).isoformat(),
        "qty": "6",
        "price": "12",
        "commission": "0.05",
        "matchingMethod": "EQUAL",
    }
    with _api(session) as client:
        preview = client.post("/api/v1/trades/sell/preview", json=payload)
        assert preview.status_code == 200
        items = preview.json()["matches"]
        assert [Decimal(item["matchedQty"]) for item in items] == [Decimal("3"), Decimal("3")]
        payload["matches"] = [
            {"lotId": item["lotId"], "matchedQty": item["matchedQty"]} for item in items
        ]
        payload["clientRequestId"] = "equal-confirm"
        confirmed = client.post("/api/v1/trades/sell", json=payload)
        assert confirmed.status_code == 201
        actual = confirmed.json()["matches"]
        for field in ("lotId", "matchedQty", "allocatedBuyCost", "allocatedSellNet", "realizedPnl"):
            assert [item[field] for item in actual] == [item[field] for item in items]
        assert sum((Decimal(item["realizedPnl"]) for item in actual), Decimal("0")) == Decimal(
            "8.95"
        )


def test_rebuild_http_splits_cycles_skips_voided_and_preserves_other_account(
    ledger_context,
) -> None:
    """HTTP重建按有效事实重划周期、排除作废买入并隔离其他账户。"""
    session, account, security, strategy = ledger_context
    _buy(ledger_context, day=1, qty="10")
    _sell(ledger_context, day=2, qty="10")
    _buy(ledger_context, day=3, qty="6")
    cancelled = _buy(ledger_context, day=4, qty="2")
    TradeLedgerService(session).void_trade(cancelled.id)
    other_account = Account(name="独立账户", currency="CNY")
    session.add(other_account)
    session.flush()
    other_strategy = Strategy(account_id=other_account.id, name="DEFAULT")
    session.add(other_strategy)
    session.flush()
    other_buy = _buy((session, other_account, security, other_strategy), day=1, qty="50")
    other_lot_id = other_buy.lot.id
    original_updated = {trade.id: trade.updated_at for trade in session.scalars(select(Trade))}
    session.commit()
    with _api(session) as client:
        response = client.post(
            f"/api/v1/securities/{security.id}/recalculate?accountId={account.id}",
        )
        assert response.status_code == 200
        assert response.json() == {"rebuiltLots": 2, "rebuiltMatches": 1}
        lots = client.get(
            f"/api/v1/securities/{security.id}/lots?accountId={account.id}&includeClosed=true"
        ).json()["lots"]
        assert len(lots) == 2
        assert lots[0]["status"] == "OPEN"
        assert lots[1]["status"] == "CLOSED"
        assert lots[1]["unrealizedPnl"] is None
        assert lots[1]["effectiveTarget"] is None
    assert session.get(Lot, other_lot_id).remaining_qty == Decimal("50")
    cycles = list(session.scalars(select(Cycle).where(Cycle.account_id == account.id)))
    assert sorted(cycle.status for cycle in cycles) == ["CLOSED", "OPEN"]
    assert session.get(Trade, cancelled.id).status == "VOIDED"
    assert {
        trade.id: trade.updated_at for trade in session.scalars(select(Trade))
    } == original_updated


def test_rebuild_preserves_valid_manual_matches_and_recomputes_costs(ledger_context) -> None:
    """重新计算应保留仍合法的卖出配对关系，并按最新价格重算分摊成本与已实现收益。"""
    session, account, security, strategy = ledger_context
    low_buy = _buy(ledger_context, day=1, qty="500", price="16.5")
    high_buy = _buy(ledger_context, day=2, qty="500", price="16.8")
    low_lot_id = low_buy.lot.id
    high_lot_id = high_buy.lot.id
    sell_trade = TradeLedgerService(session).sell(
        account_id=account.id,
        security_id=security.id,
        strategy_id=strategy.id,
        executed_at=datetime(2026, 11, 3, tzinfo=UTC),
        qty="100",
        price="18",
        matches=[(high_lot_id, "100")],
    )
    # 仅修改买入价格（不改数量和时间），原有手动关联依然合法。
    TradeLedgerService(session).edit_trade(
        high_buy.id,
        revision=high_buy.revision,
        changes={"price": Decimal("17.0")},
    )
    session.commit()

    begin_write(session)
    result = RecalculationService(session).rebuild(
        account_id=account.id,
        security_id=security.id,
        strategy_id=strategy.id,
    )
    session.commit()

    assert result == {"rebuiltLots": 2, "rebuiltMatches": 1}
    assert session.get(Lot, low_lot_id).remaining_qty == Decimal("500")
    assert session.get(Lot, high_lot_id).remaining_qty == Decimal("400")
    rebuilt_matches = list(
        session.scalars(select(TradeMatch).where(TradeMatch.sell_trade_id == sell_trade.id))
    )
    assert len(rebuilt_matches) == 1
    assert rebuilt_matches[0].lot_id == high_lot_id
    assert rebuilt_matches[0].matched_qty == Decimal("100")
    assert rebuilt_matches[0].matching_method == "MANUAL"
    assert rebuilt_matches[0].allocated_buy_cost == Decimal("1700.0000")
    assert rebuilt_matches[0].realized_pnl == Decimal("100.0000")


def test_rebuild_clears_invalid_matches_and_falls_back_to_lowest_price(ledger_context) -> None:
    """原卖出配对因数量不足或总量不符失效时清空，回退按最低优先（同价最近优先）顺次扣满。"""
    session, account, security, strategy = ledger_context
    low_old = _buy(ledger_context, day=1, qty="500", price="16.5")
    high_buy = _buy(ledger_context, day=2, qty="500", price="16.8")
    low_new = _buy(ledger_context, day=3, qty="200", price="16.5")
    low_old_id = low_old.lot.id
    high_id = high_buy.lot.id
    low_new_id = low_new.lot.id

    # 先手动关联高价批 500 股，然后把卖出量改为 600 股，使旧配对总量失效。
    sell_trade = TradeLedgerService(session).sell(
        account_id=account.id,
        security_id=security.id,
        strategy_id=strategy.id,
        executed_at=datetime(2026, 11, 4, tzinfo=UTC),
        qty="500",
        price="18",
        matches=[(high_id, "500")],
    )
    TradeLedgerService(session).edit_trade(
        sell_trade.id,
        revision=sell_trade.revision,
        changes={"qty": Decimal("600")},
    )
    session.commit()

    begin_write(session)
    result = RecalculationService(session).rebuild(
        account_id=account.id,
        security_id=security.id,
        strategy_id=strategy.id,
    )
    session.commit()

    assert result == {"rebuiltLots": 3, "rebuiltMatches": 2}
    rebuilt_matches = {
        match.lot_id: (match.matched_qty, match.matching_method)
        for match in session.scalars(
            select(TradeMatch).where(TradeMatch.sell_trade_id == sell_trade.id)
        )
    }
    # 同价 16.5 时最近买入优先：先扣满 low_new(200)，再扣 low_old(400)，高价批 16.8 保持 500 未动。
    assert rebuilt_matches == {
        low_new_id: (Decimal("200"), "LOWEST_PRICE"),
        low_old_id: (Decimal("400"), "LOWEST_PRICE"),
    }
    assert session.get(Lot, high_id).remaining_qty == Decimal("500")


def test_sell_preview_supports_lowest_price_method_via_http(ledger_context) -> None:
    """HTTP 卖出预览接口支持 LOWEST_PRICE（最低优先）顺次扣满返回。"""
    session, account, security, _ = ledger_context
    low_buy = _buy(ledger_context, day=1, qty="500", price="16.5")
    high_buy = _buy(ledger_context, day=2, qty="500", price="16.8")
    low_lot_id = low_buy.lot.id
    high_lot_id = high_buy.lot.id
    session.commit()

    with _api(session) as client:
        response = client.post(
            "/api/v1/trades/sell/preview",
            json={
                "accountId": account.id,
                "securityId": security.id,
                "executedAt": "2026-11-05T08:00:00+08:00",
                "qty": "600",
                "price": "18",
                "matchingMethod": "LOWEST_PRICE",
            },
        )
        assert response.status_code == 200
        body = response.json()
        assert [
            (item["lotId"], item["matchedQty"], item["matchingMethod"])
            for item in body["matches"]
        ] == [
            (low_lot_id, "500.0000", "LOWEST_PRICE"),
            (high_lot_id, "100.0000", "LOWEST_PRICE"),
        ]
