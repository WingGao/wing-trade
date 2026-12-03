"""多周期图表 API 端到端集成测试。"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from app.api.deps import get_db
from app.api.v1 import market
from app.db.base import Base
from app.db.session import create_engine_for_url
from app.main import create_app
from app.market_data.chart import ChartDataProvider, ChartDataService


@pytest.fixture
def chart_client(monkeypatch):
    """构建内存 SQLite + 注入离线行情源的多周期图表 API 测试客户端。"""
    engine = create_engine_for_url("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    closed_now = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)  # 北京时间 17:00（休市）
    upstream_calls = {"trends": 0, "kline": 0}

    def transport(request, _timeout):
        """离线响应东财 5日分时与前复权 K 线请求。"""
        url = request.full_url
        if "trends2/get" in url:
            upstream_calls["trends"] += 1
            return json.dumps(
                {
                    "data": {
                        "code": "600519",
                        "preClose": "1480.00",
                        "trends": [
                            "2026-11-30 09:31,1481.00,1482.50,1483.00,1480.00,100",
                            "2026-12-01 15:00,1495.00,1500.00,1502.00,1490.00,200",
                        ],
                    }
                }
            ).encode()
        upstream_calls["kline"] += 1
        return json.dumps(
            {
                "data": {
                    "klines": [
                        "2026-11-30,1480.00,1490.00,1495.00,1475.00,12345",
                        "2026-12-01,1492.00,1508.50,1512.00,1488.00,23456",
                    ]
                }
            }
        ).encode()

    provider = ChartDataProvider(transport=transport, now=lambda: closed_now)
    service = ChartDataService(provider, network_enabled=True)
    monkeypatch.setattr(market, "chart_data_provider", provider)
    monkeypatch.setattr(market, "chart_data_service", service)
    application = create_app(create_tables=False)

    def override_db():
        """每个请求提供独立数据库会话。"""
        with factory() as session:
            yield session

    from tests.auth_helpers import attach_default_admin_auth

    application.dependency_overrides[get_db] = override_db
    with factory() as setup_session:
        attach_default_admin_auth(application, setup_session)
    with TestClient(application) as client:
        yield client, upstream_calls, provider
    engine.dispose()


def test_chart_api_kline_persistence_and_validation(chart_client, monkeypatch) -> None:
    """校验日/周/月/季 K 线响应结构、休市持久化命中以及非法参数拦截。"""
    client, upstream_calls, provider = chart_client
    created = client.post(
        "/api/v1/securities",
        json={"market": "SH", "symbol": "600519", "name": "贵州茅台"},
    )
    assert created.status_code == 201
    security_id = created.json()["id"]

    # 1. 日 K 首次请求写 SQLite 持久化缓存
    resp_day = client.get(f"/api/v1/securities/{security_id}/chart?period=day")
    assert resp_day.status_code == 200
    body_day = resp_day.json()
    assert body_day["seriesKind"] == "kline"
    assert body_day["adjust"] == "qfq"
    assert len(body_day["bars"]) == 2
    assert body_day["bars"][1]["close"] == "1508.500000"
    assert body_day["bars"][1]["volume"] == "23456"
    assert upstream_calls["kline"] == 1

    # 2. 模拟服务重启（替换空内存 Service），再次请求日 K 命中 SQLite，零上游调用
    monkeypatch.setattr(market, "chart_data_service", ChartDataService(provider, network_enabled=True))
    resp_day_cached = client.get(f"/api/v1/securities/{security_id}/chart?period=day")
    assert resp_day_cached.status_code == 200
    assert resp_day_cached.json()["bars"] == body_day["bars"]
    assert upstream_calls["kline"] == 1

    # 3. 非法周期（含已移除的 5d）返回 422
    assert client.get(f"/api/v1/securities/{security_id}/chart?period=5d").status_code == 422
    assert client.get(f"/api/v1/securities/{security_id}/chart?period=year").status_code == 422


def test_benchmark_api_whitelist_cache_and_mock_isolation(chart_client, monkeypatch) -> None:
    """校验沪深300基准分时/K 线只读接口、白名单 422、mock 禁网与不污染业务表。"""
    from app.market_data.security_info import IntradayService, SecurityInfoProvider

    client, upstream_calls, _provider = chart_client
    trading_now = datetime(2026, 12, 1, 2, 15, tzinfo=UTC)
    intraday_calls = {"count": 0}

    def intraday_transport(request, _timeout: float) -> bytes:
        """离线响应沪深300分时请求。"""
        assert "secid=1.000300" in request.full_url
        intraday_calls["count"] += 1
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

    bench_provider = SecurityInfoProvider(transport=intraday_transport, now=lambda: trading_now)
    monkeypatch.setattr(
        market,
        "benchmark_intraday_service",
        IntradayService(bench_provider, max_cached=16, network_enabled=True),
    )

    # 1. 白名单内基准分时与 K 线正常返回并命中缓存
    resp_intra = client.get("/api/v1/market/benchmark/intraday?symbol=SH:000300")
    assert resp_intra.status_code == 200
    body_intra = resp_intra.json()
    assert body_intra["symbol"] == "SH:000300"
    assert body_intra["name"] == "沪深300"
    assert len(body_intra["points"]) == 2
    assert body_intra["quote"]["prevClose"] == "3900.000000"
    assert intraday_calls["count"] == 1

    # 再次请求命中 2.5s 内存缓存
    assert client.get("/api/v1/market/benchmark/intraday").status_code == 200
    assert intraday_calls["count"] == 1

    resp_chart = client.get("/api/v1/market/benchmark/chart?period=day&symbol=SH:000300")
    assert resp_chart.status_code == 200
    body_chart = resp_chart.json()
    assert body_chart["symbol"] == "SH:000300"
    assert body_chart["name"] == "沪深300"
    assert len(body_chart["bars"]) == 2
    assert upstream_calls["kline"] == 1

    # 二次请求命中进程内存缓存
    assert client.get("/api/v1/market/benchmark/chart?period=day").status_code == 200
    assert upstream_calls["kline"] == 1

    # 不向公共 securities 表写入 SH:000300
    sec_list = client.get("/api/v1/securities")
    assert sec_list.status_code == 200
    assert all(item["symbol"] != "000300" for item in sec_list.json())

    # 2. 非白名单代码返回 422
    assert client.get("/api/v1/market/benchmark/intraday?symbol=SH:600519").status_code == 422
    assert client.get("/api/v1/market/benchmark/chart?period=day&symbol=US:AAPL").status_code == 422
    assert client.get("/api/v1/market/benchmark/chart?period=invalid").status_code == 422

    # 3. mock 模式（network_enabled=False）严禁访问公网
    monkeypatch.setattr(
        market,
        "benchmark_intraday_service",
        IntradayService(bench_provider, max_cached=16, network_enabled=False),
    )
    monkeypatch.setattr(
        market,
        "chart_data_service",
        ChartDataService(_provider, network_enabled=False),
    )
    resp_mock_intra = client.get("/api/v1/market/benchmark/intraday")
    assert resp_mock_intra.status_code == 200
    assert resp_mock_intra.json()["provider"] == "mock"
    assert resp_mock_intra.json()["points"] == []
    assert intraday_calls["count"] == 1

    resp_mock_chart = client.get("/api/v1/market/benchmark/chart?period=week")
    assert resp_mock_chart.status_code == 200
    assert resp_mock_chart.json()["provider"] == "mock"
    assert resp_mock_chart.json()["bars"] == []
    assert upstream_calls["kline"] == 1
