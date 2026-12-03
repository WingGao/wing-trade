"""账户级（跨多标的）交易流水 CSV 批量导入 API 集成测试。"""

from __future__ import annotations

import importlib
from collections.abc import Iterator
from contextlib import contextmanager
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import ACTING_USER_HEADER, get_current_user, get_db

v1_router = importlib.import_module("app.api.v1.router")
from app.db.base import Base
from app.db.session import create_engine_for_url
from app.domain.enums import UserRole, UserStatus
from app.main import create_app
from app.market_data.security_info import SecurityCandidate
from app.models.auth import User
from app.models.ledger import Account, AuditEvent, Lot, Security, Strategy, Trade, TradeMatch
from tests.auth_helpers import attach_default_admin_auth


@contextmanager
def _build_client() -> Iterator[tuple[TestClient, sessionmaker[Session], User]]:
    """创建隔离内存 SQLite 的完整 API 测试客户端，绝不触碰本地 ledger.db。"""
    engine = create_engine_for_url("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    app = create_app(create_tables=False)
    with factory() as seed_session:
        admin = attach_default_admin_auth(app, seed_session)

    def override_db():
        """提供独立的请求级测试数据库会话。"""
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as client:
        yield client, factory, admin
    app.dependency_overrides.clear()
    engine.dispose()


def _create_cn_account(client: TestClient) -> dict:
    """创建带完整费率配置的 CNY 账户（佣金万2最低5元双向、印花税万5仅卖）。"""
    resp = client.post(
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
    assert resp.status_code == 201
    return resp.json()


def _create_us_account(client: TestClient) -> dict:
    """创建 USD 美股账户。"""
    resp = client.post(
        "/api/v1/accounts",
        json={"name": "美股主账户", "currency": "USD", "broker": "长桥"},
    )
    assert resp.status_code == 201
    return resp.json()


def test_account_import_multi_security_auto_create_fees_and_matching(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证跨多标的预览零写库、外部查名/号段自动建档、混排 A 股与场外基金费率及匹配策略。"""

    def fake_lookup(query: str) -> list[SecurityCandidate]:
        """模拟外部证券查名，返回精确匹配的场外基金与深市创业板标的。"""
        if query in {"005827", "OF:005827"}:
            return [
                SecurityCandidate(
                    market="OF",
                    symbol="005827",
                    name="易方达蓝筹精选混合",
                    security_type="FUND",
                )
            ]
        return []

    monkeypatch.setattr(v1_router, "_account_import_external_lookup", lambda: fake_lookup)

    with _build_client() as (client, factory, _admin):
        account = _create_cn_account(client)
        # 预先只建档 600519；300750 走号段推断，005827 走外部查名自动建档。
        existing_sec = client.post(
            "/api/v1/securities",
            json={"market": "SH", "symbol": "600519", "name": "贵州茅台", "securityType": "STOCK"},
        )
        assert existing_sec.status_code == 201
        with factory() as session:
            initial_strategy_count = len(list(session.scalars(select(Strategy))))

        rows = [
            {
                "rowNumber": 2,
                "symbol": "600519",
                "executedAt": "2026-01-05T10:00:00+08:00",
                "side": "BUY",
                "price": "10",
                "qty": "100",
                "memo": "低价建仓",
            },
            {
                "rowNumber": 3,
                "symbol": "SH:600519",
                "executedAt": "2026-01-06T10:00:00+08:00",
                "side": "BUY",
                "price": "12",
                "qty": "100",
                "memo": "高价加仓",
            },
            {
                "rowNumber": 4,
                "symbol": "600519.SH",
                "executedAt": "2026-01-07T14:00:00+08:00",
                "side": "SELL",
                "price": "15",
                "qty": "100",
                "memo": "卖出止盈",
            },
            {
                "rowNumber": 5,
                "symbol": "300750",
                "securityName": "宁德时代",
                "executedAt": "2026-01-08T10:30:00+08:00",
                "side": "BUY",
                "price": "200",
                "qty": "100",
                "commission": "8.50",
                "memo": "显式佣金覆盖",
            },
            {
                "rowNumber": 6,
                "symbol": "005827",
                "executedAt": "2026-01-09T15:00:00+08:00",
                "side": "BUY",
                "price": "1.850",
                "qty": "540.54",
                "memo": "场外基金小数份额",
            },
        ]

        # 1. 最低优先与最高优先预览结果对比，且预览阶段零写库。
        low_preview = client.post(
            f"/api/v1/accounts/{account['id']}/trades/import/preview",
            json={"matchingMethod": "LOWEST_PRICE", "rows": rows},
        )
        assert low_preview.status_code == 200
        low_data = low_preview.json()
        assert low_data["canImport"] is True
        assert low_data["errors"] == []
        assert low_data["summary"]["securityCount"] == 3
        assert low_data["summary"]["newSecurityCount"] == 2
        assert low_data["summary"]["totalCount"] == 5
        assert low_data["summary"]["buyCount"] == 4
        assert low_data["summary"]["sellCount"] == 1

        # 检查三只标的识别情况（600519 已建档且三种写法归一为同一标的，300750 与 005827 将自动建档）。
        sec_map = {f"{item['market']}:{item['symbol']}": item for item in low_data["securities"]}
        assert set(sec_map.keys()) == {"SH:600519", "SZ:300750", "OF:005827"}
        assert sec_map["SH:600519"]["isNewSecurity"] is False
        assert sec_map["SH:600519"]["totalCount"] == 3
        assert sec_map["SZ:300750"]["isNewSecurity"] is True
        assert sec_map["SZ:300750"]["name"] == "宁德时代"
        assert sec_map["OF:005827"]["isNewSecurity"] is True
        assert sec_map["OF:005827"]["name"] == "易方达蓝筹精选混合"
        assert sec_map["OF:005827"]["securityType"] == "FUND"

        # 校验显式佣金覆盖与场外基金零自动费用。
        items_by_row = {item["rowNumber"]: item for item in low_data["items"]}
        assert items_by_row[2]["commission"] == "5.0000"
        assert items_by_row[2]["commissionAuto"] is True
        assert items_by_row[4]["commission"] == "5.0000"
        assert items_by_row[4]["stampDuty"] == "0.7500"
        assert items_by_row[5]["commission"] == "8.5000"
        assert items_by_row[5]["commissionAuto"] is False
        assert items_by_row[6]["commission"] == "0.0000"
        assert items_by_row[6]["stampDuty"] == "0.0000"
        assert items_by_row[6]["commissionAuto"] is False

        high_preview = client.post(
            f"/api/v1/accounts/{account['id']}/trades/import/preview",
            json={"matchingMethod": "HIGHEST_PRICE", "rows": rows},
        )
        assert high_preview.status_code == 200
        high_data = high_preview.json()
        low_sell = next(item for item in low_data["items"] if item["rowNumber"] == 4)
        high_sell = next(item for item in high_data["items"] if item["rowNumber"] == 4)
        # 最低优先匹配 10 元批次，最高优先匹配 12 元批次，收益相差 200 元。
        assert Decimal(low_sell["realizedPnl"]) - Decimal(high_sell["realizedPnl"]) == Decimal("200.0000")

        # 确认预览严格只读：数据库未创建新证券也未新增交易或策略。
        with factory() as session:
            assert len(list(session.scalars(select(Security)))) == 1
            assert len(list(session.scalars(select(Trade)))) == 0
            assert len(list(session.scalars(select(Strategy)))) == initial_strategy_count

        # 2. 原子提交（使用 HIGHEST_PRICE）。
        commit_resp = client.post(
            f"/api/v1/accounts/{account['id']}/trades/import",
            json={"matchingMethod": "HIGHEST_PRICE", "rows": rows},
        )
        assert commit_resp.status_code == 201
        commit_data = commit_resp.json()
        assert commit_data["securityCount"] == 3
        assert commit_data["importedCount"] == 5
        assert commit_data["buyCount"] == 4
        assert commit_data["sellCount"] == 1
        assert len(commit_data["createdSecurities"]) == 2
        batch_id = commit_data["importBatchId"]
        assert batch_id

        with factory() as session:
            all_secs = list(session.scalars(select(Security)))
            assert len(all_secs) == 3
            all_trades = list(session.scalars(select(Trade)))
            assert len(all_trades) == 5
            assert all(t.source == "IMPORT" for t in all_trades)
            assert {t.import_batch_id for t in all_trades} == {batch_id}
            matches = list(session.scalars(select(TradeMatch)))
            assert len(matches) == 1
            assert matches[0].matching_method == "HIGHEST_PRICE"
            assert matches[0].realized_pnl == Decimal(high_sell["realizedPnl"])


def test_account_import_usd_fractional_and_zero_auto_fees(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 USD 账户支持多美股（含 BRK.B 类股代码）小数股数导入且自动费用为 0。"""
    monkeypatch.setattr(v1_router, "_account_import_external_lookup", lambda: None)
    with _build_client() as (client, _factory, _admin):
        us_account = _create_us_account(client)
        rows = [
            {
                "rowNumber": 2,
                "symbol": "AAPL",
                "executedAt": "2026-02-01T22:30:00+08:00",
                "side": "BUY",
                "price": "185.5",
                "qty": "2.5",
            },
            {
                "rowNumber": 3,
                "symbol": "BRK.B",
                "securityName": "Berkshire Hathaway B",
                "executedAt": "2026-02-02T22:30:00+08:00",
                "side": "BUY",
                "price": "410.25",
                "qty": "1.25",
                "otherFee": "0.99",
            },
            {
                "rowNumber": 4,
                "symbol": "US:AAPL",
                "executedAt": "2026-02-03T23:00:00+08:00",
                "side": "SELL",
                "price": "195.5",
                "qty": "1.5",
            },
        ]
        preview = client.post(
            f"/api/v1/accounts/{us_account['id']}/trades/import/preview",
            json={"matchingMethod": "LOWEST_PRICE", "rows": rows},
        )
        assert preview.status_code == 200
        data = preview.json()
        assert data["canImport"] is True
        assert data["feeAutoApplicable"] is False
        sec_keys = {f"{s['market']}:{s['symbol']}" for s in data["securities"]}
        assert sec_keys == {"US:AAPL", "US:BRK.B"}
        assert data["summary"]["totalFees"] == "0.9900"

        commit = client.post(
            f"/api/v1/accounts/{us_account['id']}/trades/import",
            json={"matchingMethod": "LOWEST_PRICE", "rows": rows},
        )
        assert commit.status_code == 201
        assert commit.json()["importedCount"] == 3


def test_account_import_rejects_ambiguous_currency_and_market_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证币种不匹配、不支持市场、市场冲突及歧义代码均在预览精确定位行号并阻断提交。"""

    def fake_ambiguous_lookup(query: str) -> list[SecurityCandidate]:
        """模拟 000001 同时命中深市股票与场外基金的歧义返回。"""
        if query == "000001":
            return [
                SecurityCandidate(market="SZ", symbol="000001", name="平安银行", security_type="STOCK"),
                SecurityCandidate(market="OF", symbol="000001", name="华夏成长混合", security_type="FUND"),
            ]
        return []

    monkeypatch.setattr(v1_router, "_account_import_external_lookup", lambda: fake_ambiguous_lookup)

    with _build_client() as (client, factory, _admin):
        account = _create_cn_account(client)
        bad_rows = [
            {
                "rowNumber": 2,
                "symbol": "US:AAPL",
                "executedAt": "2026-01-05T10:00:00+08:00",
                "side": "BUY",
                "price": "180",
                "qty": "10",
            },
            {
                "rowNumber": 3,
                "symbol": "HK:00700",
                "executedAt": "2026-01-05T10:00:00+08:00",
                "side": "BUY",
                "price": "300",
                "qty": "100",
            },
            {
                "rowNumber": 4,
                "symbol": "SH:600519",
                "market": "SZ",
                "executedAt": "2026-01-05T10:00:00+08:00",
                "side": "BUY",
                "price": "1500",
                "qty": "100",
            },
            {
                "rowNumber": 5,
                "symbol": "000001",
                "executedAt": "2026-01-05T10:00:00+08:00",
                "side": "BUY",
                "price": "11",
                "qty": "100",
            },
        ]

        preview = client.post(
            f"/api/v1/accounts/{account['id']}/trades/import/preview",
            json={"matchingMethod": "LOWEST_PRICE", "rows": bad_rows},
        )
        assert preview.status_code == 200
        data = preview.json()
        assert data["canImport"] is False
        err_by_row = {err["rowNumber"]: err["code"] for err in data["errors"]}
        assert err_by_row == {
            2: "CURRENCY_MISMATCH",
            3: "UNSUPPORTED_MARKET",
            4: "SECURITY_MARKET_CONFLICT",
            5: "AMBIGUOUS_SECURITY",
        }

        commit = client.post(
            f"/api/v1/accounts/{account['id']}/trades/import",
            json={"matchingMethod": "LOWEST_PRICE", "rows": bad_rows},
        )
        assert commit.status_code == 422
        with factory() as session:
            assert len(list(session.scalars(select(Security)))) == 0
            assert len(list(session.scalars(select(Trade)))) == 0


def test_account_import_atomic_rollback_when_second_security_oversells_or_violates_append(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证标的 A 合法但标的 B 卖超或违反仅追加时间约束时整批回滚，新证券与标的 A 均零残留。"""
    monkeypatch.setattr(v1_router, "_account_import_external_lookup", lambda: None)

    with _build_client() as (client, factory, _admin):
        account = _create_cn_account(client)
        # 场景 1：标的 A（新证券 600519）合法，标的 B（新证券 300750）卖超。
        oversell_rows = [
            {
                "rowNumber": 2,
                "symbol": "600519",
                "securityName": "贵州茅台",
                "executedAt": "2026-01-05T10:00:00+08:00",
                "side": "BUY",
                "price": "1500",
                "qty": "100",
            },
            {
                "rowNumber": 3,
                "symbol": "300750",
                "securityName": "宁德时代",
                "executedAt": "2026-01-05T10:00:00+08:00",
                "side": "BUY",
                "price": "200",
                "qty": "100",
            },
            {
                "rowNumber": 4,
                "symbol": "300750",
                "executedAt": "2026-01-06T14:00:00+08:00",
                "side": "SELL",
                "price": "210",
                "qty": "200",
            },
        ]
        preview = client.post(
            f"/api/v1/accounts/{account['id']}/trades/import/preview",
            json={"matchingMethod": "LOWEST_PRICE", "rows": oversell_rows},
        )
        assert preview.status_code == 200
        assert preview.json()["canImport"] is False
        assert preview.json()["errors"][0]["rowNumber"] == 4
        assert preview.json()["errors"][0]["code"] == "INSUFFICIENT_LOT_QTY"

        commit = client.post(
            f"/api/v1/accounts/{account['id']}/trades/import",
            json={"matchingMethod": "LOWEST_PRICE", "rows": oversell_rows},
        )
        assert commit.status_code == 409
        with factory() as session:
            assert len(list(session.scalars(select(Security)))) == 0
            assert len(list(session.scalars(select(Trade)))) == 0
            assert len(list(session.scalars(select(Lot)))) == 0

        # 场景 2：先成功建仓 600519（时间 2026-02-10），再导入混合批次中 600519 含早于 2026-02-10 的记录。
        seed_res = client.post(
            f"/api/v1/accounts/{account['id']}/trades/import",
            json={
                "matchingMethod": "LOWEST_PRICE",
                "rows": [
                    {
                        "rowNumber": 2,
                        "symbol": "600519",
                        "securityName": "贵州茅台",
                        "executedAt": "2026-02-10T10:00:00+08:00",
                        "side": "BUY",
                        "price": "1500",
                        "qty": "100",
                    }
                ],
            },
        )
        assert seed_res.status_code == 201

        historical_rows = [
            {
                "rowNumber": 2,
                "symbol": "300750",
                "securityName": "宁德时代",
                "executedAt": "2026-02-01T10:00:00+08:00",
                "side": "BUY",
                "price": "200",
                "qty": "100",
            },
            {
                "rowNumber": 3,
                "symbol": "600519",
                "executedAt": "2026-02-09T10:00:00+08:00",
                "side": "BUY",
                "price": "1480",
                "qty": "100",
            },
        ]
        hist_preview = client.post(
            f"/api/v1/accounts/{account['id']}/trades/import/preview",
            json={"matchingMethod": "LOWEST_PRICE", "rows": historical_rows},
        )
        assert hist_preview.status_code == 200
        assert hist_preview.json()["canImport"] is False
        assert hist_preview.json()["errors"][0]["code"] == "HISTORICAL_TRADE_NOT_ALLOWED"
        assert hist_preview.json()["errors"][0]["rowNumber"] == 3

        hist_commit = client.post(
            f"/api/v1/accounts/{account['id']}/trades/import",
            json={"matchingMethod": "LOWEST_PRICE", "rows": historical_rows},
        )
        assert hist_commit.status_code == 422
        with factory() as session:
            # 确认未创建 300750，600519 仍保持原有 1 笔交易。
            secs = list(session.scalars(select(Security)))
            assert [s.symbol for s in secs] == ["600519"]
            assert len(list(session.scalars(select(Trade)))) == 1


def test_account_import_cross_user_isolation_and_admin_acting_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证跨用户访问账户导入返回 404，以及管理员通过代管上下文导入并保留真实审计操作人。"""
    monkeypatch.setattr(v1_router, "_account_import_external_lookup", lambda: None)

    with _build_client() as (client, factory, admin):
        with factory() as session:
            member = User(
                email="member@example.com",
                display_name="普通成员",
                role=UserRole.USER.value,
                status=UserStatus.ACTIVE.value,
            )
            session.add(member)
            session.flush()
            member_account = Account(
                user_id=member.id,
                name="成员A股账户",
                currency="CNY",
                commission_rate=Decimal("0.0002"),
                commission_min=Decimal("5"),
                commission_side="BOTH",
                stamp_duty_rate=Decimal("0.0005"),
                stamp_duty_side="SELL",
            )
            session.add(member_account)
            session.commit()
            member_id = member.id
            member_account_id = member_account.id

        sample_payload = {
            "matchingMethod": "LOWEST_PRICE",
            "rows": [
                {
                    "rowNumber": 2,
                    "symbol": "600519",
                    "securityName": "贵州茅台",
                    "executedAt": "2026-03-01T10:00:00+08:00",
                    "side": "BUY",
                    "price": "1500",
                    "qty": "100",
                }
            ],
        }

        # 1. 不带代管头访问他人账户被拒绝（404）。
        denied_preview = client.post(
            f"/api/v1/accounts/{member_account_id}/trades/import/preview",
            json=sample_payload,
        )
        assert denied_preview.status_code == 404
        denied_commit = client.post(
            f"/api/v1/accounts/{member_account_id}/trades/import",
            json=sample_payload,
        )
        assert denied_commit.status_code == 404

        # 2. 管理员携带 X-Acting-User-Id 代管成员账户，可正常预览与提交，审计操作人为管理员邮箱。
        acting_headers = {ACTING_USER_HEADER: member_id}
        ok_preview = client.post(
            f"/api/v1/accounts/{member_account_id}/trades/import/preview",
            headers=acting_headers,
            json=sample_payload,
        )
        assert ok_preview.status_code == 200
        assert ok_preview.json()["canImport"] is True

        ok_commit = client.post(
            f"/api/v1/accounts/{member_account_id}/trades/import",
            headers=acting_headers,
            json=sample_payload,
        )
        assert ok_commit.status_code == 201
        assert ok_commit.json()["accountId"] == member_account_id

        with factory() as session:
            trades = list(session.scalars(select(Trade).where(Trade.account_id == member_account_id)))
            assert len(trades) == 1
            audits = list(session.scalars(select(AuditEvent)))
            assert audits and all(a.actor == admin.email for a in audits)

        # 3. 切换普通成员身份访问管理员账户同样返回 404。
        admin_account = _create_cn_account(client)
        with factory() as session:
            member_obj = session.get(User, member_id)
            assert member_obj is not None
        client.app.dependency_overrides[get_current_user] = lambda: member_obj
        forbidden = client.post(
            f"/api/v1/accounts/{admin_account['id']}/trades/import/preview",
            json=sample_payload,
        )
        assert forbidden.status_code == 404
