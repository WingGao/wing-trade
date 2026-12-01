"""个股交易 CSV 批量导入与最高优先匹配策略 API 集成测试。"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_current_user, get_db
from app.db.base import Base
from app.db.session import create_engine_for_url
from app.domain.enums import UserRole, UserStatus
from app.main import create_app
from app.models.auth import User
from app.models.ledger import (
    AuditEvent,
    Cycle,
    Lot,
    ProfitTarget,
    Strategy,
    Trade,
    TradeMatch,
)
from tests.auth_helpers import attach_default_admin_auth


@contextmanager
def _build_client() -> Iterator[tuple[TestClient, sessionmaker[Session]]]:
    """创建隔离内存 SQLite 的完整 API 测试客户端，绝不触碰本地 ledger.db。"""
    engine = create_engine_for_url("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    app = create_app(create_tables=False)
    with factory() as seed_session:
        attach_default_admin_auth(app, seed_session)

    def override_db():
        """提供独立的请求级测试数据库会话。"""
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as client:
        yield client, factory
    app.dependency_overrides.clear()
    engine.dispose()


def _create_cn_account_and_stock(client: TestClient) -> tuple[dict, dict]:
    """创建带 A 股费率配置（佣金万2最低5元双向、印花税万5仅卖）的账户与标的。"""
    acc_res = client.post(
        "/api/v1/accounts",
        json={
            "name": "主A股账户",
            "currency": "CNY",
            "broker": "招商证券",
            "commissionRate": "0.0002",
            "commissionMin": "5",
            "commissionSide": "BOTH",
            "stampDutyRate": "0.0005",
            "stampDutySide": "SELL",
        },
    )
    assert acc_res.status_code == 201
    sec_res = client.post(
        "/api/v1/securities",
        json={"market": "SH", "symbol": "600519", "name": "贵州茅台", "securityType": "STOCK"},
    )
    assert sec_res.status_code == 201
    return acc_res.json(), sec_res.json()


def test_import_preview_and_commit_lowest_vs_highest_with_auto_fees_and_override() -> None:
    """验证空仓导入多笔交替买卖、最低优先与最高优先差异、自动费率及显式费用覆盖。"""
    with _build_client() as (client, factory):
        account, stock = _create_cn_account_and_stock(client)
        rows = [
            # 故意乱序输入，验证服务端按成交时间升序重排
            {
                "rowNumber": 4,
                "executedAt": "2026-01-10T14:30:00+08:00",
                "side": "SELL",
                "price": "15",
                "qty": "100",
                "memo": "首次止盈",
            },
            {
                "rowNumber": 2,
                "executedAt": "2026-01-05T10:00:00+08:00",
                "side": "BUY",
                "price": "10",
                "qty": "100",
                "memo": "低价建仓",
            },
            {
                "rowNumber": 3,
                "executedAt": "2026-01-06T10:00:00+08:00",
                "side": "BUY",
                "price": "14",
                "qty": "100",
                "commission": "3.50",
                "transferFee": "0.20",
                "memo": "高价加仓（显式覆盖佣金与过户费）",
            },
        ]

        with factory() as session:
            strategy_count_before = len(session.scalars(select(Strategy)).all())

        # 1. 预览最低优先：卖出 100@15 匹配 10 元批次，严格零写库
        low_preview_res = client.post(
            f"/api/v1/securities/{stock['id']}/trades/import/preview",
            json={
                "accountId": account["id"],
                "matchingMethod": "LOWEST_PRICE",
                "rows": rows,
            },
        )
        assert low_preview_res.status_code == 200
        low_preview = low_preview_res.json()
        assert low_preview["canImport"] is True
        assert low_preview["errors"] == []
        assert low_preview["summary"]["totalCount"] == 3
        assert low_preview["summary"]["buyCount"] == 2
        assert low_preview["summary"]["sellCount"] == 1
        assert low_preview["summary"]["endingQty"] == "100.0000"
        # 验证预览零写库（不新增交易、批次或策略记录）
        with factory() as session:
            assert session.scalars(select(Trade)).all() == []
            assert session.scalars(select(Lot)).all() == []
            assert len(session.scalars(select(Strategy)).all()) == strategy_count_before

        sell_low = low_preview["items"][2]
        assert sell_low["rowNumber"] == 4
        assert sell_low["commission"] == "5.0000"
        assert sell_low["commissionAuto"] is True
        assert sell_low["stampDuty"] == "0.7500"
        assert sell_low["stampDutyAuto"] is True
        assert len(sell_low["matches"]) == 1
        assert sell_low["matches"][0]["buyPrice"] == "10.000000"
        assert sell_low["matches"][0]["matchingMethod"] == "LOWEST_PRICE"
        # 卖出净回款 = 1500 - 5.75 = 1494.25；买入含费成本 = 1000 + 5 = 1005 -> 收益 489.25
        assert sell_low["realizedPnl"] == "489.2500"

        # 2. 预览最高优先：卖出 100@15 匹配 14 元批次
        high_preview_res = client.post(
            f"/api/v1/securities/{stock['id']}/trades/import/preview",
            json={
                "accountId": account["id"],
                "matchingMethod": "HIGHEST_PRICE",
                "rows": rows,
            },
        )
        assert high_preview_res.status_code == 200
        high_preview = high_preview_res.json()
        assert high_preview["canImport"] is True
        buy_override = high_preview["items"][1]
        assert buy_override["commission"] == "3.5000"
        assert buy_override["commissionAuto"] is False
        assert buy_override["transferFee"] == "0.2000"
        sell_high = high_preview["items"][2]
        assert sell_high["matches"][0]["buyPrice"] == "14.000000"
        assert sell_high["matches"][0]["matchingMethod"] == "HIGHEST_PRICE"
        # 卖出净回款 = 1494.25；买入含费成本 = 1400 + 3.70 = 1403.70 -> 收益 90.55
        assert sell_high["realizedPnl"] == "90.5500"

        # 3. 正式提交最高优先，验证落库数据、source=IMPORT、统一 importBatchId 以及与预览完全一致
        commit_res = client.post(
            f"/api/v1/securities/{stock['id']}/trades/import",
            json={
                "accountId": account["id"],
                "matchingMethod": "HIGHEST_PRICE",
                "rows": rows,
            },
        )
        assert commit_res.status_code == 201
        committed = commit_res.json()
        assert committed["importedCount"] == 3
        assert committed["buyCount"] == 2
        assert committed["sellCount"] == 1
        assert committed["matchingMethod"] == "HIGHEST_PRICE"
        batch_id = committed["importBatchId"]
        assert batch_id
        for trade in committed["trades"]:
            assert trade["source"] == "IMPORT"
            assert trade["importBatchId"] == batch_id

        # 核对持仓：14 元批次已结清，剩余 10 元批次 100 股，已实现收益与预览一致
        lots_res = client.get(
            f"/api/v1/securities/{stock['id']}/lots",
            params={"accountId": account["id"], "includeClosed": "true"},
        )
        assert lots_res.status_code == 200
        lots_data = lots_res.json()
        assert lots_data["summary"]["remainingQty"] == "100.0000"
        assert lots_data["summary"]["realizedPnl"] == "90.5500"
        open_lots = [lot for lot in lots_data["lots"] if lot["status"] == "OPEN"]
        assert len(open_lots) == 1
        assert open_lots[0]["purchasePrice"] == "10.000000"

        # 4. 触发重算，验证 HIGHEST_PRICE 配对在重建后完整保留
        recalc_res = client.post(
            f"/api/v1/securities/{stock['id']}/recalculate",
            params={"accountId": account["id"]},
        )
        assert recalc_res.status_code == 200
        with factory() as session:
            matches = session.scalars(select(TradeMatch)).all()
            assert len(matches) == 1
            assert matches[0].matching_method == "HIGHEST_PRICE"
            assert matches[0].realized_pnl == Decimal("90.5500")


def test_import_append_only_rejects_earlier_trades_and_rolls_back_on_oversell() -> None:
    """验证追加模式拦截早于已有交易的记录，且中途卖超时整批原子回滚。"""
    with _build_client() as (client, factory):
        account, stock = _create_cn_account_and_stock(client)
        # 先手工录入一笔已有买入（2026-01-10）和一笔已有卖出（2026-01-12）
        buy_res = client.post(
            "/api/v1/trades/buy",
            json={
                "accountId": account["id"],
                "securityId": stock["id"],
                "qty": "200",
                "price": "10",
                "executedAt": "2026-01-10T10:00:00+08:00",
                "commission": "5",
            },
        )
        assert buy_res.status_code == 201
        sell_res = client.post(
            "/api/v1/trades/sell",
            json={
                "accountId": account["id"],
                "securityId": stock["id"],
                "qty": "100",
                "price": "12",
                "executedAt": "2026-01-12T10:00:00+08:00",
                "matchingMethod": "HIGHEST_PRICE",
                "commission": "5",
            },
        )
        assert sell_res.status_code == 201

        # 1. 包含早于 2026-01-12 的记录 -> 预览报错、提交拒绝
        earlier_payload = {
            "accountId": account["id"],
            "matchingMethod": "LOWEST_PRICE",
            "rows": [
                {
                    "rowNumber": 2,
                    "executedAt": "2026-01-11T10:00:00+08:00",
                    "side": "BUY",
                    "price": "9",
                    "qty": "100",
                }
            ],
        }
        prev_earlier = client.post(
            f"/api/v1/securities/{stock['id']}/trades/import/preview",
            json=earlier_payload,
        )
        assert prev_earlier.status_code == 200
        assert prev_earlier.json()["canImport"] is False
        assert prev_earlier.json()["errors"][0]["code"] == "HISTORICAL_TRADE_NOT_ALLOWED"
        assert prev_earlier.json()["errors"][0]["rowNumber"] == 2

        commit_earlier = client.post(
            f"/api/v1/securities/{stock['id']}/trades/import",
            json=earlier_payload,
        )
        assert commit_earlier.status_code == 422

        # 2. 同时间（等于最新卖出 2026-01-12T10:00:00）插入 BUY -> 拦截
        same_ts_buy = {
            "accountId": account["id"],
            "matchingMethod": "LOWEST_PRICE",
            "rows": [
                {
                    "rowNumber": 2,
                    "executedAt": "2026-01-12T10:00:00+08:00",
                    "side": "BUY",
                    "price": "11",
                    "qty": "100",
                }
            ],
        }
        assert client.post(
            f"/api/v1/securities/{stock['id']}/trades/import/preview",
            json=same_ts_buy,
        ).json()["canImport"] is False
        assert client.post(
            f"/api/v1/securities/{stock['id']}/trades/import",
            json=same_ts_buy,
        ).status_code == 422

        # 3. 合法买入后紧跟一笔超卖（当前剩 100 + 新买 100 = 200，企图卖 300）-> 整批回滚零新增
        oversell_payload = {
            "accountId": account["id"],
            "matchingMethod": "HIGHEST_PRICE",
            "rows": [
                {
                    "rowNumber": 2,
                    "executedAt": "2026-01-15T10:00:00+08:00",
                    "side": "BUY",
                    "price": "11",
                    "qty": "100",
                },
                {
                    "rowNumber": 3,
                    "executedAt": "2026-01-16T10:00:00+08:00",
                    "side": "SELL",
                    "price": "13",
                    "qty": "300",
                },
            ],
        }
        prev_oversell = client.post(
            f"/api/v1/securities/{stock['id']}/trades/import/preview",
            json=oversell_payload,
        )
        assert prev_oversell.status_code == 200
        assert prev_oversell.json()["canImport"] is False
        assert prev_oversell.json()["errors"][0]["code"] == "INSUFFICIENT_LOT_QTY"
        assert prev_oversell.json()["errors"][0]["rowNumber"] == 3

        commit_oversell = client.post(
            f"/api/v1/securities/{stock['id']}/trades/import",
            json=oversell_payload,
        )
        assert commit_oversell.status_code == 409

        # 数据库内仍只有最初手工录入的 2 笔交易，未留下任何残余买入
        with factory() as session:
            all_trades = session.scalars(select(Trade)).all()
            assert len(all_trades) == 2

        # 4. 合法追加更晚时间的买入 + 卖出（含闭仓再开仓多周期）-> 成功
        append_ok_payload = {
            "accountId": account["id"],
            "matchingMethod": "HIGHEST_PRICE",
            "rows": [
                {
                    "rowNumber": 2,
                    "executedAt": "2026-01-15T10:00:00+08:00",
                    "side": "BUY",
                    "price": "13",
                    "qty": "100",
                },
                {
                    "rowNumber": 3,
                    "executedAt": "2026-01-16T10:00:00+08:00",
                    "side": "SELL",
                    "price": "15",
                    "qty": "200",
                },
                {
                    "rowNumber": 4,
                    "executedAt": "2026-01-20T10:00:00+08:00",
                    "side": "BUY",
                    "price": "14",
                    "qty": "100",
                },
            ],
        }
        prev_ok = client.post(
            f"/api/v1/securities/{stock['id']}/trades/import/preview",
            json=append_ok_payload,
        )
        assert prev_ok.status_code == 200
        assert prev_ok.json()["canImport"] is True
        assert prev_ok.json()["summary"]["endingQty"] == "100.0000"

        commit_ok = client.post(
            f"/api/v1/securities/{stock['id']}/trades/import",
            json=append_ok_payload,
        )
        assert commit_ok.status_code == 201
        assert commit_ok.json()["importedCount"] == 3


def test_import_supports_us_decimal_qty_and_rejects_cn_decimal_and_cross_user() -> None:
    """验证美股碎股允许、A股小数拦截、币种不匹配与跨用户访问隔离。"""
    with _build_client() as (client, factory):
        cn_acc, cn_stock = _create_cn_account_and_stock(client)
        usd_acc = client.post(
            "/api/v1/accounts",
            json={"name": "美股账户", "currency": "USD"},
        ).json()
        us_stock = client.post(
            "/api/v1/securities",
            json={"market": "US", "symbol": "AAPL", "name": "Apple", "securityType": "STOCK"},
        ).json()

        # A 股小数股数在预览报错、提交被 422 拦截
        cn_dec_payload = {
            "accountId": cn_acc["id"],
            "matchingMethod": "LOWEST_PRICE",
            "rows": [
                {
                    "rowNumber": 2,
                    "executedAt": "2026-01-05T10:00:00+08:00",
                    "side": "BUY",
                    "price": "10",
                    "qty": "10.5",
                }
            ],
        }
        assert client.post(
            f"/api/v1/securities/{cn_stock['id']}/trades/import/preview",
            json=cn_dec_payload,
        ).json()["canImport"] is False
        assert client.post(
            f"/api/v1/securities/{cn_stock['id']}/trades/import",
            json=cn_dec_payload,
        ).status_code == 422

        # 美股碎股支持且自动费率默认 0
        us_payload = {
            "accountId": usd_acc["id"],
            "matchingMethod": "HIGHEST_PRICE",
            "rows": [
                {
                    "rowNumber": 2,
                    "executedAt": "2026-01-05T22:30:00+08:00",
                    "side": "BUY",
                    "price": "200.5",
                    "qty": "1.25",
                },
                {
                    "rowNumber": 3,
                    "executedAt": "2026-01-06T22:30:00+08:00",
                    "side": "SELL",
                    "price": "210.5",
                    "qty": "0.5",
                },
            ],
        }
        us_prev = client.post(
            f"/api/v1/securities/{us_stock['id']}/trades/import/preview",
            json=us_payload,
        )
        assert us_prev.status_code == 200
        assert us_prev.json()["canImport"] is True
        assert us_prev.json()["feeAutoApplicable"] is False
        assert us_prev.json()["summary"]["totalFees"] == "0.0000"
        assert client.post(
            f"/api/v1/securities/{us_stock['id']}/trades/import",
            json=us_payload,
        ).status_code == 201

        # 币种不匹配（CNY 账户导入美股）拒绝
        mismatch = client.post(
            f"/api/v1/securities/{us_stock['id']}/trades/import/preview",
            json={**us_payload, "accountId": cn_acc["id"]},
        )
        assert mismatch.status_code == 422

        # 跨用户访问隔离（普通用户无法向管理员账户导入）
        with factory() as session:
            other_user = User(
                email="other@example.com",
                display_name="Other User",
                role=UserRole.USER.value,
                status=UserStatus.ACTIVE.value,
            )
            session.add(other_user)
            session.commit()
            session.refresh(other_user)
        original_user_override = client.app.dependency_overrides[get_current_user]
        client.app.dependency_overrides[get_current_user] = lambda: other_user
        try:
            cross_res = client.post(
                f"/api/v1/securities/{cn_stock['id']}/trades/import/preview",
                json={
                    "accountId": cn_acc["id"],
                    "matchingMethod": "LOWEST_PRICE",
                    "rows": [
                        {
                            "rowNumber": 2,
                            "executedAt": "2026-01-05T10:00:00+08:00",
                            "side": "BUY",
                            "price": "10",
                            "qty": "100",
                        }
                    ],
                },
            )
            assert cross_res.status_code == 404
        finally:
            client.app.dependency_overrides[get_current_user] = original_user_override
        # 顺便验证手动画册卖出预览也接受 HIGHEST_PRICE
        manual_sell_prev = client.post(
            "/api/v1/trades/sell/preview",
            json={
                "accountId": usd_acc["id"],
                "securityId": us_stock["id"],
                "qty": "0.25",
                "price": "220",
                "executedAt": "2026-01-08T22:30:00+08:00",
                "matchingMethod": "HIGHEST_PRICE",
            },
        )
        assert manual_sell_prev.status_code == 200
        assert manual_sell_prev.json()["matches"][0]["matchingMethod"] == "HIGHEST_PRICE"
        with factory() as session:
            assert len(session.scalars(select(Lot)).all()) == 1


def test_clear_security_trades_removes_scope_data_preserves_isolation_and_allows_reimport() -> None:
    """验证清空个股流水仅清目标账户/标的/策略，保留其他账户与关注策略，写审计并支持重新导入。"""
    with _build_client() as (client, factory):
        acc1, stock1 = _create_cn_account_and_stock(client)
        acc2 = client.post(
            "/api/v1/accounts",
            json={"name": "第二A股账户", "currency": "CNY"},
        ).json()
        stock2 = client.post(
            "/api/v1/securities",
            json={"market": "SZ", "symbol": "000001", "name": "平安银行", "securityType": "STOCK"},
        ).json()

        # 1. 给 acc1/stock1 批量导入 3 笔（含买入、卖出、配对与显式止盈目标）
        import_rows = [
            {
                "rowNumber": 2,
                "executedAt": "2026-01-05T10:00:00+08:00",
                "side": "BUY",
                "price": "10",
                "qty": "200",
            },
            {
                "rowNumber": 3,
                "executedAt": "2026-01-06T10:00:00+08:00",
                "side": "BUY",
                "price": "12",
                "qty": "100",
            },
            {
                "rowNumber": 4,
                "executedAt": "2026-01-08T10:00:00+08:00",
                "side": "SELL",
                "price": "15",
                "qty": "100",
            },
        ]
        assert client.post(
            f"/api/v1/securities/{stock1['id']}/trades/import",
            json={
                "accountId": acc1["id"],
                "matchingMethod": "HIGHEST_PRICE",
                "rows": import_rows,
            },
        ).status_code == 201

        lots_before = client.get(
            f"/api/v1/securities/{stock1['id']}/lots",
            params={"accountId": acc1["id"]},
        ).json()["lots"]
        assert len(lots_before) == 1
        assert client.post(
            f"/api/v1/lots/{lots_before[0]['id']}/targets",
            json={
                "targetReturnPct": "0.2",
                "plannedSellQty": "100",
                "calculationBasis": "NET",
            },
        ).status_code == 201

        # 添加关注与策略表（清空交易流水时不得被删除）
        assert client.post(
            "/api/v1/watchlist",
            json={"accountId": acc1["id"], "securityId": stock1["id"]},
        ).status_code == 201
        assert client.put(
            f"/api/v1/securities/{stock1['id']}/profit-settings",
            json={"targetReturnPct": "0.15", "calculationBasis": "NET", "alertEnabled": True},
        ).status_code == 200

        # 同时给 acc2/stock1 与 acc1/stock2 各自记 1 笔买入，验证隔离不受影响
        assert client.post(
            "/api/v1/trades/buy",
            json={
                "accountId": acc2["id"],
                "securityId": stock1["id"],
                "qty": "100",
                "price": "11",
                "executedAt": "2026-01-05T10:00:00+08:00",
            },
        ).status_code == 201
        assert client.post(
            "/api/v1/trades/buy",
            json={
                "accountId": acc1["id"],
                "securityId": stock2["id"],
                "qty": "100",
                "price": "12",
                "executedAt": "2026-01-05T10:00:00+08:00",
            },
        ).status_code == 201

        # 2. 清空 acc1/stock1 的交易流水
        clear_res = client.delete(
            f"/api/v1/securities/{stock1['id']}/trades",
            params={"accountId": acc1["id"], "reason": "导入错误重新导入"},
        )
        assert clear_res.status_code == 200
        cleared = clear_res.json()
        assert cleared["deletedTrades"] == 3
        assert cleared["deletedLots"] == 2
        assert cleared["deletedMatches"] == 1
        assert cleared["deletedCycles"] == 1

        # acc1/stock1 流水、批次、周期、显式目标全部清零
        assert client.get(
            "/api/v1/trades",
            params={
                "accountId": acc1["id"],
                "securityId": stock1["id"],
                "includeVoided": "true",
            },
        ).json() == []
        lots_after = client.get(
            f"/api/v1/securities/{stock1['id']}/lots",
            params={"accountId": acc1["id"], "includeClosed": "true"},
        ).json()
        assert lots_after["lots"] == []
        assert lots_after["summary"]["remainingQty"] == "0.0000"

        # 保留关注、个股止盈设置、其他账户/其他标的交易，且记录了审计事件
        assert len(client.get("/api/v1/watchlist", params={"accountId": acc1["id"]}).json()) == 1
        assert (
            client.get(f"/api/v1/securities/{stock1['id']}/profit-settings").json()[
                "targetReturnPct"
            ]
            == "0.150000"
        )
        assert len(client.get("/api/v1/trades", params={"accountId": acc2["id"]}).json()) == 1
        assert (
            len(
                client.get(
                    "/api/v1/trades",
                    params={"accountId": acc1["id"], "securityId": stock2["id"]},
                ).json()
            )
            == 1
        )
        with factory() as session:
            assert session.scalars(select(ProfitTarget)).all() == []
            assert len(session.scalars(select(Cycle)).all()) == 2
            clear_audits = session.scalars(
                select(AuditEvent).where(AuditEvent.action == "SECURITY_TRADES_CLEARED")
            ).all()
            assert len(clear_audits) == 1
            assert clear_audits[0].entity_type == "SECURITY"
            assert clear_audits[0].entity_id == stock1["id"]
            assert len(clear_audits[0].entity_id) <= 36
            assert clear_audits[0].reason == "导入错误重新导入"

        # 3. 再次清空幂等返回 0，且允许立即重新导入更早日期的 CSV
        clear_again = client.delete(
            f"/api/v1/securities/{stock1['id']}/trades",
            params={"accountId": acc1["id"]},
        )
        assert clear_again.status_code == 200
        assert clear_again.json()["deletedTrades"] == 0

        reimport_res = client.post(
            f"/api/v1/securities/{stock1['id']}/trades/import",
            json={
                "accountId": acc1["id"],
                "matchingMethod": "LOWEST_PRICE",
                "rows": [
                    {
                        "rowNumber": 2,
                        "executedAt": "2025-12-01T10:00:00+08:00",
                        "side": "BUY",
                        "price": "9.5",
                        "qty": "100",
                    }
                ],
            },
        )
        assert reimport_res.status_code == 201
        assert reimport_res.json()["importedCount"] == 1

        # 4. 跨用户清空返回 404 隔离
        with factory() as session:
            other_user = User(
                email="clear-other@example.com",
                display_name="Other",
                role=UserRole.USER.value,
                status=UserStatus.ACTIVE.value,
            )
            session.add(other_user)
            session.commit()
            session.refresh(other_user)
        original_override = client.app.dependency_overrides[get_current_user]
        client.app.dependency_overrides[get_current_user] = lambda: other_user
        try:
            cross_clear = client.delete(
                f"/api/v1/securities/{stock1['id']}/trades",
                params={"accountId": acc1["id"]},
            )
            assert cross_clear.status_code == 404
        finally:
            client.app.dependency_overrides[get_current_user] = original_override
