"""多周期图表拉取与内存+SQLite 持久化缓存单元测试。"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.db.base import Base
from app.db.session import create_engine_for_url
from app.market_data.chart import (
    ChartDataProvider,
    ChartDataService,
    aggregate_monthly_to_quarterly,
    deserialize_bars_json,
    serialize_bars_json,
)
from app.models.ledger import Security, SecurityChartCache


def _create_session_factory() -> tuple[object, sessionmaker[Session]]:
    """创建内存 SQLite 测试引擎与会话工厂。"""
    engine = create_engine_for_url("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine, class_=Session, expire_on_commit=False)


def test_aggregate_monthly_to_quarterly_and_json_roundtrip() -> None:
    """月 K 应按自然季度确定性聚合为季 K，且 JSON 序列化往返无精度丢失。"""
    monthly = [
        ("2026-01-30", Decimal("10.00"), Decimal("11.20"), Decimal("9.80"), Decimal("10.80"), 1000),
        ("2026-02-27", Decimal("10.85"), Decimal("12.00"), Decimal("10.10"), Decimal("11.50"), 1200),
        ("2026-03-31", Decimal("11.40"), Decimal("11.90"), Decimal("10.50"), Decimal("11.00"), 900),
        ("2026-04-30", Decimal("11.10"), Decimal("13.00"), Decimal("11.00"), Decimal("12.65"), 1500),
    ]
    quarterly = aggregate_monthly_to_quarterly(monthly)
    assert len(quarterly) == 2
    q1, q2 = quarterly
    assert q1.date == "2026-03-31"
    assert q1.open == Decimal("10.000000")
    assert q1.high == Decimal("12.000000")
    assert q1.low == Decimal("9.800000")
    assert q1.close == Decimal("11.000000")
    assert q1.volume == 3100
    assert q1.prev_close is None

    assert q2.date == "2026-04-30"
    assert q2.prev_close == Decimal("11.000000")
    assert q2.change_pct == Decimal("15.00")
    assert q2.amplitude_pct == Decimal("18.18")

    restored = deserialize_bars_json(serialize_bars_json(quarterly))
    assert restored == quarterly


def test_kline_persisted_cache_survives_restart_with_zero_upstream_calls() -> None:
    """休市期间写入 SQLite 后，新建 Service 实例（模拟重启）应零上游请求直接命中持久化缓存。"""
    engine, factory = _create_session_factory()
    try:
        closed_now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)  # 北京时间 17:00（周二休市）
        calls = 0

        def transport(request, _timeout):
            nonlocal calls
            calls += 1
            return json.dumps(
                {
                    "data": {
                        "klines": [
                            "2026-11-30,10.00,10.50,10.60,9.90,10000",
                            "2026-12-01,10.55,11.00,11.20,10.40,12000",
                        ]
                    }
                }
            ).encode()

        with factory() as session:
            security = Security(market="SH", symbol="600519", name="贵州茅台")
            session.add(security)
            session.commit()

            provider = ChartDataProvider(transport=transport, now=lambda: closed_now)
            service_1 = ChartDataService(provider)
            first = asyncio.run(service_1.read(session, security, "day"))
            assert calls == 1
            assert len(first.bars) == 2
            assert first.bars[-1].close == Decimal("11.000000")
            assert first.bars[-1].change_pct == Decimal("4.76")

            cached_row = session.scalar(
                select(SecurityChartCache).where(SecurityChartCache.security_id == security.id)
            )
            assert cached_row is not None
            assert cached_row.period == "day"
            assert cached_row.as_of_date == "2026-12-01"

            # 模拟服务重启：全新的 ChartDataService 实例，内存为空，但 SQLite 命中后上游零调用。
            service_2 = ChartDataService(provider)
            second = asyncio.run(service_2.read(session, security, "day"))
            assert calls == 1
            assert second.is_stale is False
            assert second.bars == first.bars
    finally:
        engine.dispose()


def test_kline_trading_ttl_and_failure_fallback_to_persisted_cache() -> None:
    """交易时段 TTL 内不穿透上游，超时后上游失败应平滑降级返回持久化缓存并标过期。"""
    engine, factory = _create_session_factory()
    try:
        clock = [datetime(2026, 12, 1, 2, 0, tzinfo=UTC)]  # 北京时间 10:00（交易时段）
        should_fail = [False]
        calls = 0

        def transport(_request, _timeout):
            nonlocal calls
            calls += 1
            if should_fail[0]:
                raise RuntimeError("upstream timeout")
            return json.dumps(
                {
                    "data": {
                        "klines": [
                            "2026-11-30,10.00,10.20,10.30,9.95,8000",
                            "2026-12-01,10.25,10.50,10.60,10.10,9500",
                        ]
                    }
                }
            ).encode()

        with factory() as session:
            security = Security(market="SZ", symbol="002594", name="比亚迪")
            session.add(security)
            session.commit()

            provider = ChartDataProvider(transport=transport, now=lambda: clock[0])
            service = ChartDataService(provider)

            first = asyncio.run(service.read(session, security, "day"))
            assert calls == 1
            assert first.is_stale is False

            # 30 秒后仍在 60s TTL 内，零上游请求
            clock[0] += timedelta(seconds=30)
            second = asyncio.run(service.read(session, security, "day"))
            assert calls == 1
            assert second.is_stale is False

            # 超过 60s TTL 且上游故障：降级返回缓存并标 is_stale=True
            clock[0] += timedelta(seconds=40)
            should_fail[0] = True
            degraded = asyncio.run(service.read(session, security, "day"))
            assert calls == 2
            assert degraded.is_stale is True
            assert degraded.bars == first.bars
            assert degraded.error is not None
    finally:
        engine.dispose()


def test_longbridge_primary_quarter_falls_back_to_monthly_aggregation() -> None:
    """长桥主源若季 K 返回空，应自动拉取月 K 并确定性聚合为季 K。"""
    now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
    requested_periods: list[str] = []

    def lb_fetcher(_symbol: str, period: str, _count: int):
        requested_periods.append(period)
        if period == "quarter":
            return []
        return [
            SimpleNamespace(
                timestamp=datetime(2026, 1, 30, 7, 0, tzinfo=UTC),
                open=Decimal("20"),
                high=Decimal("22"),
                low=Decimal("19"),
                close=Decimal("21"),
                volume=500,
            ),
            SimpleNamespace(
                timestamp=datetime(2026, 2, 27, 7, 0, tzinfo=UTC),
                open=Decimal("21"),
                high=Decimal("24"),
                low=Decimal("20.5"),
                close=Decimal("23"),
                volume=600,
            ),
        ]

    provider = ChartDataProvider(
        transport=lambda *_args: b"{}",
        now=lambda: now,
        longbridge_candlesticks_fetcher=lb_fetcher,
    )
    snapshot = provider.fetch_kline("US:AAPL", "quarter")
    assert requested_periods == ["quarter", "month"]
    assert snapshot.provider == "longbridge-kline"
    assert len(snapshot.bars) == 1
    assert snapshot.bars[0].open == Decimal("20.000000")
    assert snapshot.bars[0].high == Decimal("24.000000")
    assert snapshot.bars[0].low == Decimal("19.000000")
    assert snapshot.bars[0].close == Decimal("23.000000")
    assert snapshot.bars[0].volume == 1100
