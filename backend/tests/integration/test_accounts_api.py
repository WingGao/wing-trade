from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_db
from app.db.base import Base
from app.db.session import create_engine_for_url
from app.main import create_app
from app.models.auth import User
from app.models.ledger import Account
from tests.auth_helpers import attach_default_admin_auth


@contextmanager
def _build_client() -> Iterator[tuple[TestClient, sessionmaker[Session]]]:
    """创建内存 SQLite 的账户接口测试客户端。"""
    engine = create_engine_for_url("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    app = create_app()
    with factory() as seed_session:
        attach_default_admin_auth(app, seed_session)

    def override_db():
        """提供独立的测试数据库会话。"""
        with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as client:
        yield client, factory
    app.dependency_overrides.clear()
    engine.dispose()


def test_create_and_update_cny_account_fee_rates() -> None:
    """验证创建和编辑 CNY 账户费率配置的完整读写与校验行为。"""
    with _build_client() as (client, _factory):
        # 1. 创建不传费率的 CNY 账户，默认全 0
        default_res = client.post(
            "/api/v1/accounts",
            json={"name": "默认A股", "currency": "CNY", "broker": "华泰"},
        )
        assert default_res.status_code == 201
        default_acc = default_res.json()
        assert default_acc["commissionRate"] == "0.000000"
        assert default_acc["commissionMin"] == "0.0000"
        assert default_acc["commissionSide"] == "BOTH"
        assert default_acc["stampDutyRate"] == "0.000000"
        assert default_acc["stampDutySide"] == "SELL"

        # 2. 创建带费率的 CNY 账户（万2、最低5元、双向；印花税万5、仅卖）
        custom_res = client.post(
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
        assert custom_res.status_code == 201
        custom_acc = custom_res.json()
        assert custom_acc["commissionRate"] == "0.000200"
        assert custom_acc["commissionMin"] == "5.0000"
        assert custom_acc["commissionSide"] == "BOTH"
        assert custom_acc["stampDutyRate"] == "0.000500"
        assert custom_acc["stampDutySide"] == "SELL"

        # 3. 通过 PATCH 更新费率与券商（支持将 broker 清空为 null）
        patch_res = client.patch(
            f"/api/v1/accounts/{custom_acc['id']}",
            json={
                "name": "主A股（免五）",
                "broker": None,
                "commissionRate": "0.00015",
                "commissionMin": "0",
                "commissionSide": "SELL",
                "stampDutyRate": "0.001",
                "stampDutySide": "BOTH",
            },
        )
        assert patch_res.status_code == 200
        patched = patch_res.json()
        assert patched["name"] == "主A股（免五）"
        assert patched["broker"] is None
        assert patched["commissionRate"] == "0.000150"
        assert patched["commissionMin"] == "0.0000"
        assert patched["commissionSide"] == "SELL"
        assert patched["stampDutyRate"] == "0.001000"
        assert patched["stampDutySide"] == "BOTH"

        # 4. 列表中回显最新配置
        list_res = client.get("/api/v1/accounts")
        assert list_res.status_code == 200
        by_id = {item["id"]: item for item in list_res.json()}
        assert by_id[custom_acc["id"]]["commissionRate"] == "0.000150"
        assert by_id[custom_acc["id"]]["stampDutySide"] == "BOTH"


def test_usd_account_ignores_cny_fee_rates_and_validation_rejects_bad_inputs() -> None:
    """验证 USD 账户忽略费率字段且非法费率参数被 422 拦截。"""
    with _build_client() as (client, _factory):
        usd_res = client.post(
            "/api/v1/accounts",
            json={
                "name": "美股账户",
                "currency": "USD",
                "commissionRate": "0.0002",
                "commissionMin": "5",
                "stampDutyRate": "0.0005",
            },
        )
        assert usd_res.status_code == 201
        usd_acc = usd_res.json()
        assert usd_acc["commissionRate"] == "0.000000"
        assert usd_acc["commissionMin"] == "0.0000"
        assert usd_acc["stampDutyRate"] == "0.000000"

        # 更新 USD 账户名称成功但费率保持 0
        usd_patch = client.patch(
            f"/api/v1/accounts/{usd_acc['id']}",
            json={"name": "IBKR 美股", "commissionRate": "0.0003"},
        )
        assert usd_patch.status_code == 200
        assert usd_patch.json()["name"] == "IBKR 美股"
        assert usd_patch.json()["commissionRate"] == "0.000000"

        # 非法费率校验
        bad_neg = client.post(
            "/api/v1/accounts",
            json={"name": "非法负佣金", "currency": "CNY", "commissionRate": "-0.0001"},
        )
        assert bad_neg.status_code == 422

        bad_over_one = client.post(
            "/api/v1/accounts",
            json={"name": "非法超1费率", "currency": "CNY", "stampDutyRate": "1"},
        )
        assert bad_over_one.status_code == 422

        bad_side = client.post(
            "/api/v1/accounts",
            json={"name": "非法方向", "currency": "CNY", "commissionSide": "INVALID"},
        )
        assert bad_side.status_code == 422

        bad_null = client.patch(
            f"/api/v1/accounts/{usd_acc['id']}",
            json={"commissionRate": None},
        )
        assert bad_null.status_code == 422


def test_update_account_enforces_owner_isolation_and_preserves_history_trades() -> None:
    """验证跨用户无法修改他人账户，且修改费率不会改写已录入的历史交易费用。"""
    with _build_client() as (client, factory):
        with factory() as session:
            other_user = User(email="other@example.com", role="USER", status="ACTIVE")
            session.add(other_user)
            session.flush()
            other_acc = Account(user_id=other_user.id, name="他人账户", currency="CNY")
            session.add(other_acc)
            session.commit()
            other_acc_id = other_acc.id

        # 跨用户编辑返回 404
        res_other = client.patch(
            f"/api/v1/accounts/{other_acc_id}",
            json={"name": "越权修改"},
        )
        assert res_other.status_code == 404

        # 创建自有 CNY 账户和历史买入交易
        acc = client.post(
            "/api/v1/accounts",
            json={"name": "历史保护测试", "currency": "CNY"},
        ).json()
        sec = client.post(
            "/api/v1/securities",
            json={"market": "SH", "symbol": "600519", "name": "贵州茅台"},
        ).json()
        buy = client.post(
            "/api/v1/trades/buy",
            json={
                "accountId": acc["id"],
                "securityId": sec["id"],
                "executedAt": "2026-11-20T10:00:00+08:00",
                "qty": "100",
                "price": "1500",
                "commission": "12.34",
                "stampDuty": "0",
            },
        )
        assert buy.status_code == 201
        buy_id = buy.json()["id"]

        # 修改账户费率
        patch = client.patch(
            f"/api/v1/accounts/{acc['id']}",
            json={"commissionRate": "0.0002", "commissionMin": "5", "stampDutyRate": "0.0005"},
        )
        assert patch.status_code == 200

        # 历史交易费用保持不变
        trades = client.get("/api/v1/trades", params={"accountId": acc["id"]}).json()
        matched = [item for item in trades if item["id"] == buy_id]
        assert len(matched) == 1
        assert matched[0]["commission"] == "12.3400"
        assert matched[0]["stampDuty"] == "0.0000"
