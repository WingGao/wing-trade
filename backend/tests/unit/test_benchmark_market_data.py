"""沪深300基准指数行情（分时与多周期 K 线）隔离拉取与内存缓存单元测试。"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime

from app.market_data.chart import ChartDataProvider, ChartDataService
from app.market_data.security_info import IntradayService, SecurityInfoProvider


def test_benchmark_kline_skips_longbridge_and_uses_memory_cache() -> None:
    """校验基准 K 线显式跳过长桥拉取器，休市复用内存缓存且不访问数据库。"""
    closed_now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)  # 北京时间 17:00（休市）
    calls = {"longbridge": 0, "eastmoney": 0}

    def longbridge_fetcher(_symbol: str, _period: str, _limit: int) -> list[object]:
        """若被基准路径误调用则计数，用于断言完全隔离。"""
        calls["longbridge"] += 1
        raise AssertionError("基准指数不应调用长桥拉取器")

    def transport(request, _timeout: float) -> bytes:
        """离线返回东财 1.000300 日 K 数据。"""
        assert "secid=1.000300" in request.full_url
        calls["eastmoney"] += 1
        return json.dumps(
            {
                "data": {
                    "klines": [
                        "2026-11-30,3900.00,3920.00,3930.00,3895.00,100000",
                        "2026-12-01,3922.00,3950.00,3960.00,3915.00,120000",
                    ]
                }
            }
        ).encode()

    provider = ChartDataProvider(
        transport=transport,
        now=lambda: closed_now,
        longbridge_candlesticks_fetcher=longbridge_fetcher,
    )
    service = ChartDataService(provider, network_enabled=True)

    first = asyncio.run(service.read_symbol("SH:000300", "day", allow_longbridge=False))
    second = asyncio.run(service.read_symbol("SH:000300", "day", allow_longbridge=False))

    assert calls["longbridge"] == 0
    assert calls["eastmoney"] == 1
    assert first.symbol == "SH:000300"
    assert first.provider == "eastmoney-kline"
    assert len(first.bars) == 2
    assert second.bars == first.bars


def test_benchmark_intraday_skips_longbridge_and_respects_mock_mode() -> None:
    """校验基准分时跳过长桥直走东财，以及 mock 模式下零公网请求。"""
    trading_now = datetime(2026, 12, 1, 2, 15, tzinfo=UTC)  # 北京时间 10:15（盘中）
    calls = {"longbridge": 0, "eastmoney": 0}

    def longbridge_intraday(_symbol: str) -> list[object]:
        """若被基准路径误调用则抛错。"""
        calls["longbridge"] += 1
        raise AssertionError("基准指数分时不应调用长桥拉取器")

    def transport(request, _timeout: float) -> bytes:
        """离线返回东财 1.000300 分时序列。"""
        assert "secid=1.000300" in request.full_url
        calls["eastmoney"] += 1
        return json.dumps(
            {
                "data": {
                    "code": "000300",
                    "market": 1,
                    "preClose": "3900.00",
                    "trends": [
                        "2026-12-01 09:30,3905.00,3910.00,3912.00,3902.00,100",
                        "2026-12-01 10:15,3918.00,3925.50,3928.00,3915.00,200",
                    ],
                }
            }
        ).encode()

    provider = SecurityInfoProvider(
        transport=transport,
        now=lambda: trading_now,
        longbridge_intraday_fetcher=longbridge_intraday,
    )
    online_service = IntradayService(provider, network_enabled=True)
    snap = asyncio.run(online_service.read("SH:000300", allow_longbridge=False))
    snap_cached = asyncio.run(online_service.read("SH:000300", allow_longbridge=False))

    assert calls["longbridge"] == 0
    assert calls["eastmoney"] == 1
    assert snap.symbol == "SH:000300"
    assert len(snap.points) == 2
    assert snap.quote is not None
    assert str(snap.quote.prev_close) == "3900.000000"
    assert snap_cached.points == snap.points

    # mock 模式：network_enabled=False 严禁访问上游
    mock_service = IntradayService(provider, network_enabled=False)
    mock_snap = asyncio.run(mock_service.read("SH:000300", allow_longbridge=False))
    assert calls["eastmoney"] == 1
    assert mock_snap.provider == "mock"
    assert mock_snap.is_stale is True
    assert mock_snap.points == ()
