"""策略档位买卖联动、0010 迁移、行情订阅扩展与企微到价推送集成测试（隔离临时库）。"""

from __future__ import annotations

import asyncio
import os
import sqlite3
import subprocess
import sys
from collections.abc import Generator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_current_user, get_db
from app.domain.enums import StrategyRowStatus, UserRole, UserStatus
from app.main import create_app
from app.market_data.hub import MarketDataHub
from app.market_data.provider import MockQuoteProvider, QuoteSnapshot
from app.market_data.service import QuoteService
from app.models import (
    Account,
    Base,
    NotificationChannel,
    Security,
    SecurityStrategyRow,
    Strategy,
    StrategyAlertDelivery,
    Trade,
    User,
)
from app.services.notifications.channels import WECOM_CHANNEL_TYPE
from app.services.notifications.engine import ProfitAlertEngine

VALID_WEBHOOK = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=strategyAlertKey123456"


class _FakeChannel:
    """记录企微推送内容的轻量替身通道。"""

    channel_type = WECOM_CHANNEL_TYPE

    def __init__(self) -> None:
        """初始化推送记录列表。"""
        self.sent: list[tuple[str, str]] = []

    def send_markdown(self, target: str, content: str) -> None:
        """记录收到的 Markdown 推送内容。"""
        self.sent.append((target, content))


def test_strategy_alert_migration_0010_upgrade_and_downgrade(tmp_path: Path) -> None:
    """验证 0010 迁移无损创建 strategy_alert_deliveries 表并可逆回退至 0009。"""
    database = tmp_path / "strategy-alert-migration.sqlite"
    backend = Path(__file__).resolve().parents[2]
    environment = {
        **os.environ,
        "DATABASE_URL": f"sqlite:///{database.as_posix()}",
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
    }

    def migrate(target: str, *, downgrade: bool = False) -> None:
        """在独立临时库运行 Alembic 迁移，严禁触碰根目录 ledger.db。"""
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "downgrade" if downgrade else "upgrade", target],
            cwd=backend,
            env=environment,
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
        assert result.returncode == 0, result.stdout + result.stderr

    migrate("0009_security_strategy_rows")
    migrate("head")
    with sqlite3.connect(database) as conn:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert "strategy_alert_deliveries" in tables

    migrate("0009_security_strategy_rows", downgrade=True)
    with sqlite3.connect(database) as conn:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert "strategy_alert_deliveries" not in tables


def test_buy_and_sell_api_link_strategy_rows_and_isolate_users(tmp_path: Path) -> None:
    """验证买入单选联动 PENDING→BOUGHT、卖出多选联动 BOUGHT→COMPLETED 及越权回滚。"""
    db_file = tmp_path / "strategy-link-api.sqlite"
    engine_db = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine_db)
    session_factory = sessionmaker(bind=engine_db, autoflush=False, expire_on_commit=False)

    with session_factory() as session:
        user = User(
            email="owner@example.com",
            display_name="策略持有人",
            role=UserRole.ADMIN.value,
            status=UserStatus.ACTIVE.value,
            is_default_admin=True,
        )
        other_user = User(
            email="other@example.com",
            display_name="其他用户",
            role=UserRole.USER.value,
            status=UserStatus.ACTIVE.value,
        )
        session.add_all([user, other_user])
        session.flush()
        account = Account(user_id=user.id, name="主账户", currency="CNY")
        session.add(account)
        session.flush()
        strategy = Strategy(account_id=account.id, name="默认策略")
        sec = Security(market="SH", symbol="600519", name="贵州茅台", security_type="STOCK")
        sec2 = Security(market="SZ", symbol="000858", name="五粮液", security_type="STOCK")
        session.add_all([strategy, sec, sec2])
        session.flush()

        row1 = SecurityStrategyRow(
            user_id=user.id,
            security_id=sec.id,
            sort_order=0,
            buy_price=Decimal("1400.000000"),
            buy_qty=Decimal("100.0000"),
            sell_price=Decimal("1500.000000"),
            sell_qty=Decimal("100.0000"),
            status=StrategyRowStatus.PENDING.value,
        )
        row2 = SecurityStrategyRow(
            user_id=user.id,
            security_id=sec.id,
            sort_order=1,
            buy_price=Decimal("1350.000000"),
            buy_qty=Decimal("100.0000"),
            sell_price=Decimal("1480.000000"),
            sell_qty=Decimal("100.0000"),
            status=StrategyRowStatus.BOUGHT.value,
        )
        row3_pending = SecurityStrategyRow(
            user_id=user.id,
            security_id=sec.id,
            sort_order=2,
            buy_price=Decimal("1300.000000"),
            buy_qty=Decimal("100.0000"),
            status=StrategyRowStatus.PENDING.value,
        )
        other_row = SecurityStrategyRow(
            user_id=other_user.id,
            security_id=sec.id,
            sort_order=0,
            buy_price=Decimal("1400.000000"),
            status=StrategyRowStatus.PENDING.value,
        )
        session.add_all([row1, row2, row3_pending, other_row])
        session.commit()
        user_id = user.id
        account_id, sec_id = account.id, sec.id
        row1_id, row2_id, row3_id, other_row_id = row1.id, row2.id, row3_pending.id, other_row.id

    app = create_app()

    def override_db() -> Generator[Session, None, None]:
        """提供隔离临时库会话。"""
        with session_factory() as db_session:
            yield db_session

    def override_user() -> User:
        """返回测试登录用户。"""
        with session_factory() as db_session:
            loaded = db_session.get(User, user_id)
            assert loaded is not None
            return loaded

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = override_user

    client = TestClient(app)
    # 1. 买入传入他人策略行 -> 404 且整笔买入回滚
    bad_buy = client.post(
        "/api/v1/trades/buy",
        json={
            "accountId": account_id,
            "securityId": sec_id,
            "executedAt": "2026-11-26T10:00:00+08:00",
            "qty": "100",
            "price": "1400",
            "strategyRowId": other_row_id,
        },
    )
    assert bad_buy.status_code == 404
    with session_factory() as session:
        assert len(list(session.scalars(select(Trade)).all())) == 0

    # 2. 买入正常联动 PENDING -> BOUGHT
    ok_buy = client.post(
        "/api/v1/trades/buy",
        json={
            "accountId": account_id,
            "securityId": sec_id,
            "executedAt": "2026-11-26T10:00:00+08:00",
            "qty": "200",
            "price": "1400",
            "strategyRowId": row1_id,
        },
    )
    assert ok_buy.status_code == 201
    with session_factory() as session:
        refreshed = session.get(SecurityStrategyRow, row1_id)
        assert refreshed is not None
        assert refreshed.status == StrategyRowStatus.BOUGHT.value

    # 3. 卖出误传 PENDING 档位 -> 422 且整笔卖出回滚
    bad_sell = client.post(
        "/api/v1/trades/sell",
        json={
            "accountId": account_id,
            "securityId": sec_id,
            "executedAt": "2026-11-26T14:00:00+08:00",
            "qty": "100",
            "price": "1500",
            "strategyRowIds": [row1_id, row3_id],
        },
    )
    assert bad_sell.status_code == 422
    with session_factory() as session:
        trades = list(session.scalars(select(Trade)).all())
        assert len(trades) == 1  # 仅有之前的 1 笔买入
        r1 = session.get(SecurityStrategyRow, row1_id)
        assert r1 is not None and r1.status == StrategyRowStatus.BOUGHT.value

    # 4. 卖出正常多选联动 row1 + row2 -> 全部 COMPLETED
    ok_sell = client.post(
        "/api/v1/trades/sell",
        json={
            "accountId": account_id,
            "securityId": sec_id,
            "executedAt": "2026-11-26T14:30:00+08:00",
            "qty": "200",
            "price": "1495",
            "strategyRowIds": [row1_id, row2_id],
        },
    )
    assert ok_sell.status_code == 201
    with session_factory() as session:
        r1 = session.get(SecurityStrategyRow, row1_id)
        r2 = session.get(SecurityStrategyRow, row2_id)
        assert r1 is not None and r1.status == StrategyRowStatus.COMPLETED.value
        assert r2 is not None and r2.status == StrategyRowStatus.COMPLETED.value


def test_strategy_alert_notifications_and_hub_scope(tmp_path: Path) -> None:
    """验证策略买入/卖出双推、默认开启、同日去重、改价重推、已完成不推及空仓标的自动纳入订阅池。"""
    db_file = tmp_path / "strategy-alert-engine.sqlite"
    engine_db = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine_db)
    session_factory = sessionmaker(bind=engine_db, autoflush=False, expire_on_commit=False)

    with session_factory() as session:
        user = User(
            email="alert@example.com",
            display_name="策略用户",
            role=UserRole.ADMIN.value,
            status=UserStatus.ACTIVE.value,
            is_default_admin=True,
        )
        session.add(user)
        session.flush()
        session.add(
            NotificationChannel(
                user_id=user.id,
                channel_type=WECOM_CHANNEL_TYPE,
                enabled=True,
                webhook_url=VALID_WEBHOOK,
            )
        )
        sec = Security(market="SH", symbol="600519", name="贵州茅台", security_type="STOCK")
        fund = Security(
            market="OF",
            symbol="000001",
            name="华夏成长",
            security_type="FUND",
            proxy_symbol="SH:510300",
            proxy_name="沪深300ETF",
            tracking_ratio=Decimal("0.950000"),
        )
        session.add_all([sec, fund])
        session.flush()
        buy_row = SecurityStrategyRow(
            user_id=user.id,
            security_id=sec.id,
            sort_order=0,
            buy_price=Decimal("1400.000000"),
            buy_qty=Decimal("100.0000"),
            sell_price=Decimal("1500.000000"),
            sell_qty=Decimal("100.0000"),
            note="第一档支撑位",
            status=StrategyRowStatus.PENDING.value,
        )
        sell_row = SecurityStrategyRow(
            user_id=user.id,
            security_id=sec.id,
            sort_order=1,
            buy_price=Decimal("1350.000000"),
            buy_qty=Decimal("100.0000"),
            sell_price=Decimal("1450.000000"),
            sell_qty=Decimal("100.0000"),
            note="反弹减仓档",
            status=StrategyRowStatus.BOUGHT.value,
        )
        done_row = SecurityStrategyRow(
            user_id=user.id,
            security_id=sec.id,
            sort_order=2,
            buy_price=Decimal("1600.000000"),
            sell_price=Decimal("1300.000000"),
            status=StrategyRowStatus.COMPLETED.value,
        )
        fund_row = SecurityStrategyRow(
            user_id=user.id,
            security_id=fund.id,
            sort_order=0,
            buy_price=Decimal("1.200000"),
            status=StrategyRowStatus.PENDING.value,
        )
        session.add_all([buy_row, sell_row, done_row, fund_row])
        session.commit()
        buy_row_id = buy_row.id

    provider = MockQuoteProvider()
    quote_service = QuoteService()
    hub = MarketDataHub(
        provider=provider,
        quote_service=quote_service,
        session_factory=session_factory,
    )
    # 无持仓也无关注列表，但存在待监控策略行的证券及基金代理标的应自动进入订阅池
    hub.refresh_scope_from_db()
    assert "SH:600519" in hub._base_symbols
    assert "OF:000001" in hub._base_symbols
    assert "SH:510300" in hub._base_symbols

    fake_channel = _FakeChannel()
    alert_engine = ProfitAlertEngine(
        quote_hub=hub,
        session_factory=session_factory,
        channels={WECOM_CHANNEL_TYPE: fake_channel},
        debounce_seconds=0.0,
    )
    trading_now = datetime(2026, 11, 26, 2, 30, tzinfo=UTC)  # 北京时间 10:30 盘中
    closed_now = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)  # 北京时间 20:00 闭市

    def set_quote(price: str, *, is_stale: bool = False) -> None:
        """向内存行情中心注入指定测试价格。"""
        hub._quotes["SH:600519"] = QuoteSnapshot(
            symbol="SH:600519",
            last_price=Decimal(price),
            prev_close=Decimal("1420.00"),
            change_pct=Decimal("-0.01"),
            source_time=trading_now,
            fetched_at=trading_now,
            provider="mock",
            is_stale=is_stale,
            market_session="regular",
        )

    # 1. 中间价位 1420：既未跌破买价 1400，也未涨破卖价 1450 -> 不推送（COMPLETED 行也不推）
    set_quote("1420.00")
    assert asyncio.run(alert_engine.evaluate_and_dispatch(["SH:600519"], now=trading_now)) == 0
    assert len(fake_channel.sent) == 0

    # 2. 闭市时段跌到 1390 -> 不误报
    set_quote("1390.00")
    assert asyncio.run(alert_engine.evaluate_and_dispatch(["SH:600519"], now=closed_now)) == 0

    # 3. 盘中跌到 1390 -> 触发 PENDING 策略买入提醒
    assert asyncio.run(alert_engine.evaluate_and_dispatch(["SH:600519"], now=trading_now)) == 1
    assert len(fake_channel.sent) == 1
    assert "策略到价提醒" in fake_channel.sent[0][1]
    assert "[策略买入]" in fake_channel.sent[0][1]
    assert "第一档支撑位" in fake_channel.sent[0][1]

    # 4. 同日同价再次评估 -> 幂等去重不重推
    assert asyncio.run(alert_engine.evaluate_and_dispatch(["SH:600519"], now=trading_now)) == 0
    assert len(fake_channel.sent) == 1

    # 5. 修改 buy_price 至 1395，现价仍为 1390 -> 指纹变化，允许同日再推一次
    with session_factory() as session:
        row = session.get(SecurityStrategyRow, buy_row_id)
        assert row is not None
        row.buy_price = Decimal("1395.000000")
        session.commit()
    assert asyncio.run(alert_engine.evaluate_and_dispatch(["SH:600519"], now=trading_now)) == 1
    assert len(fake_channel.sent) == 2

    # 6. 盘中涨到 1460 -> 触发 BOUGHT 策略卖出提醒
    set_quote("1460.00")
    assert asyncio.run(alert_engine.evaluate_and_dispatch(["SH:600519"], now=trading_now)) == 1
    assert len(fake_channel.sent) == 3
    assert "[策略卖出]" in fake_channel.sent[2][1]
    assert "反弹减仓档" in fake_channel.sent[2][1]

    # 校验送达去重表共有 3 条记录（买 2 条不同指纹 + 卖 1 条）
    with session_factory() as session:
        deliveries = list(session.scalars(select(StrategyAlertDelivery)).all())
        assert len(deliveries) == 3
