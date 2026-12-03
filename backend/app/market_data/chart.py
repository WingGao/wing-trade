"""多周期股价图（日K、周K、月K、季K）行情拉取与分层持久化缓存服务。"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Literal
from urllib.parse import urlencode
from urllib.request import Request

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.precision import ensure_decimal, round_price
from app.models.ledger import Security, SecurityChartCache

from .calendar import AShareTradingCalendar, USTradingCalendar
from .longbridge_adapter import (
    _normalize_timestamp as normalize_longbridge_timestamp,
    is_longbridge_supported_symbol,
)
from .provider import (
    EastmoneyQuoteProvider,
    USMarketResolver,
    canonical_symbol,
    shared_us_market_resolver,
)

logger = logging.getLogger("ashare_ledger.market_data.chart")

ChartPeriod = Literal["day", "week", "month", "quarter"]

_ASHARE_MARKETS = frozenset({"SH", "SZ", "BJ"})
_US_SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,11}$")
_US_UPSTREAM_MARKETS = ("105", "106", "107")
_US_MARKET_TO_TENCENT_SUFFIX = {"105": ".OQ", "106": ".N", "107": ".AM"}
_TENCENT_SUFFIX_TO_US_MARKET = {".OQ": "105", ".N": "106", ".AM": "107"}
_TENCENT_US_SUFFIX_ORDER = (".OQ", ".N", ".AM")
_EASTMONEY_KLT: dict[ChartPeriod, str] = {
    "day": "101",
    "week": "102",
    "month": "103",
    "quarter": "104",
}
_DEFAULT_KLINE_LIMITS: dict[ChartPeriod, int] = {
    "day": 120,
    "week": 80,
    "month": 60,
    "quarter": 32,
}
_KLINE_TRADING_TTL: dict[ChartPeriod, timedelta] = {
    "day": timedelta(seconds=60),
    "week": timedelta(minutes=5),
    "month": timedelta(minutes=5),
    "quarter": timedelta(minutes=5),
}
_FAILURE_COOLDOWN = timedelta(seconds=30)
_DEFAULT_ADJUST = "qfq"


def _now_utc() -> datetime:
    """返回带 UTC 时区的当前时间。"""
    return datetime.now(UTC)


def _as_utc(value: datetime) -> datetime:
    """将无时区或其它时区时间规整为 UTC。"""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _round_pct(value: Decimal) -> Decimal:
    """将百分比数值按四舍五入规整至 2 位小数。"""
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True, slots=True)
class ChartBar:
    """单根前复权 OHLC K 线数据及相对前收涨跌幅与振幅。"""

    date: str
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int
    prev_close: Decimal | None = None
    change_pct: Decimal | None = None
    amplitude_pct: Decimal | None = None


@dataclass(frozen=True, slots=True)
class ChartSnapshot:
    """多周期 K 线图表统一返回快照。"""

    symbol: str
    period: ChartPeriod
    series_kind: Literal["kline"]
    fetched_at: datetime
    provider: str
    adjust: str = _DEFAULT_ADJUST
    trading_date: str | None = None
    as_of_date: str | None = None
    bars: tuple[ChartBar, ...] = ()
    is_stale: bool = False
    error: str | None = None


def finalize_kline_bars(
    raw_bars: Sequence[tuple[str, Decimal, Decimal, Decimal, Decimal, int]],
    *,
    limit: int | None = None,
) -> tuple[ChartBar, ...]:
    """按日期升序去重规整 K 线，并基于前一根收盘价精确计算涨跌幅与振幅。"""
    by_date: dict[str, tuple[Decimal, Decimal, Decimal, Decimal, int]] = {}
    for bar_date, open_p, high_p, low_p, close_p, volume in raw_bars:
        if (
            open_p <= 0
            or high_p <= 0
            or low_p <= 0
            or close_p <= 0
            or high_p < low_p
        ):
            continue
        by_date[bar_date] = (
            round_price(open_p),
            round_price(high_p),
            round_price(low_p),
            round_price(close_p),
            max(0, int(volume)),
        )
    ordered_dates = sorted(by_date)
    if limit is not None and limit > 0 and len(ordered_dates) > limit:
        calc_dates = ordered_dates[-(limit + 1) :]
        drop_first = len(calc_dates) > limit
    else:
        calc_dates = ordered_dates
        drop_first = False

    bars: list[ChartBar] = []
    prev_close: Decimal | None = None
    for bar_date in calc_dates:
        open_p, high_p, low_p, close_p, volume = by_date[bar_date]
        change_pct: Decimal | None = None
        amplitude_pct: Decimal | None = None
        if prev_close is not None and prev_close > 0:
            change_pct = _round_pct((close_p - prev_close) / prev_close * Decimal("100"))
            amplitude_pct = _round_pct((high_p - low_p) / prev_close * Decimal("100"))
        bars.append(
            ChartBar(
                date=bar_date,
                open=open_p,
                high=high_p,
                low=low_p,
                close=close_p,
                volume=volume,
                prev_close=prev_close,
                change_pct=change_pct,
                amplitude_pct=amplitude_pct,
            )
        )
        prev_close = close_p
    if drop_first and len(bars) > 1:
        bars = bars[1:]
    return tuple(bars)


def aggregate_monthly_to_quarterly(
    monthly_bars: Sequence[tuple[str, Decimal, Decimal, Decimal, Decimal, int]],
    *,
    limit: int | None = None,
) -> tuple[ChartBar, ...]:
    """将按日期升序排列的月 K 线确定性聚合为季 K 线。"""
    grouped: dict[tuple[int, int], list[tuple[str, Decimal, Decimal, Decimal, Decimal, int]]] = {}
    for row in sorted(monthly_bars, key=lambda item: item[0]):
        try:
            parsed = datetime.strptime(row[0][:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        quarter_key = (parsed.year, (parsed.month - 1) // 3 + 1)
        grouped.setdefault(quarter_key, []).append(row)

    aggregated: list[tuple[str, Decimal, Decimal, Decimal, Decimal, int]] = []
    for quarter_key in sorted(grouped):
        rows = grouped[quarter_key]
        first_open = rows[0][1]
        max_high = max(item[2] for item in rows)
        min_low = min(item[3] for item in rows)
        last_close = rows[-1][4]
        total_volume = sum(max(0, int(item[5])) for item in rows)
        last_date = rows[-1][0]
        aggregated.append((last_date, first_open, max_high, min_low, last_close, total_volume))
    return finalize_kline_bars(aggregated, limit=limit)


def serialize_bars_json(bars: Sequence[ChartBar]) -> str:
    """将 K 线序列序列化为紧凑 JSON 字符串用于 SQLite 持久化缓存。"""
    payload = [
        {
            "d": bar.date,
            "o": format(bar.open, ".6f"),
            "h": format(bar.high, ".6f"),
            "l": format(bar.low, ".6f"),
            "c": format(bar.close, ".6f"),
            "v": bar.volume,
            "p": format(bar.prev_close, ".6f") if bar.prev_close is not None else None,
            "cp": format(bar.change_pct, ".2f") if bar.change_pct is not None else None,
            "ap": format(bar.amplitude_pct, ".2f") if bar.amplitude_pct is not None else None,
        }
        for bar in bars
    ]
    return json.dumps(payload, separators=(",", ":"), ensure_ascii=False)


def deserialize_bars_json(raw_json: str) -> tuple[ChartBar, ...]:
    """从 SQLite 持久化 JSON 反序列化 K 线序列，遇到损坏数据时返回空元组。"""
    try:
        items = json.loads(
            raw_json,
            parse_float=Decimal,
            parse_constant=EastmoneyQuoteProvider._reject_json_constant,
        )
    except Exception:
        return ()
    if not isinstance(items, list):
        return ()
    result: list[ChartBar] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        try:
            bar_date = str(item["d"])
            open_p = round_price(ensure_decimal(item["o"], field="open"))
            high_p = round_price(ensure_decimal(item["h"], field="high"))
            low_p = round_price(ensure_decimal(item["l"], field="low"))
            close_p = round_price(ensure_decimal(item["c"], field="close"))
            volume = max(0, int(item.get("v") or 0))
            prev_raw = item.get("p")
            prev_close = round_price(ensure_decimal(prev_raw, field="prev_close")) if prev_raw else None
            cp_raw = item.get("cp")
            change_pct = _round_pct(ensure_decimal(cp_raw, field="change_pct")) if cp_raw is not None else None
            ap_raw = item.get("ap")
            amplitude_pct = (
                _round_pct(ensure_decimal(ap_raw, field="amplitude_pct")) if ap_raw is not None else None
            )
        except (KeyError, TypeError, ValueError):
            continue
        if open_p <= 0 or high_p <= 0 or low_p <= 0 or close_p <= 0 or high_p < low_p:
            continue
        result.append(
            ChartBar(
                date=bar_date,
                open=open_p,
                high=high_p,
                low=low_p,
                close=close_p,
                volume=volume,
                prev_close=prev_close,
                change_pct=change_pct,
                amplitude_pct=amplitude_pct,
            )
        )
    return tuple(result)


class ChartDataProvider:
    """从长桥（主源）、腾讯（美股备源）与东方财富拉取日/周/月/季前复权 K 线。"""

    _eastmoney_kline_url = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
    _tencent_us_kline_url = "https://web.ifzq.gtimg.cn/appstock/app/usfqkline/get"
    _max_response_bytes = 2 * 1024 * 1024

    def __init__(
        self,
        *,
        transport: Callable[[Request, float], bytes] | None = None,
        timeout_seconds: Decimal | str | int | float = Decimal("5"),
        now: Callable[[], datetime] | None = None,
        a_calendar: AShareTradingCalendar | None = None,
        us_calendar: USTradingCalendar | None = None,
        us_resolver: USMarketResolver | None = None,
        longbridge_candlesticks_fetcher: Callable[[str, str, int], Sequence[Any]] | None = None,
    ) -> None:
        """初始化多周期 K 线拉取器，支持注入离线传输层、时钟、美股市场码解析器与长桥拉取器。"""
        timeout = (
            Decimal(str(timeout_seconds))
            if isinstance(timeout_seconds, float)
            else ensure_decimal(timeout_seconds, field="timeout_seconds")
        )
        if not timeout.is_finite() or timeout <= 0:
            raise ValueError("timeout_seconds must be a finite positive number")
        self.timeout_seconds = float(timeout)
        self._transport = transport or EastmoneyQuoteProvider()._default_transport
        self._now = now or _now_utc
        self.a_calendar = a_calendar or AShareTradingCalendar()
        self.us_calendar = us_calendar or USTradingCalendar()
        self._us_resolver = (
            us_resolver
            if us_resolver is not None
            else (
                USMarketResolver(transport=transport, timeout_seconds=timeout)
                if transport is not None
                else shared_us_market_resolver()
            )
        )
        self._longbridge_candlesticks_fetcher = longbridge_candlesticks_fetcher

    def set_longbridge_candlesticks_fetcher(
        self,
        fetcher: Callable[[str, str, int], Sequence[Any]] | None,
    ) -> None:
        """动态绑定或解除长桥多周期前复权 K 线拉取器。"""
        self._longbridge_candlesticks_fetcher = fetcher

    def now(self) -> datetime:
        """返回规范 UTC 当前时间。"""
        return _as_utc(self._now())

    @staticmethod
    def supports_symbol(symbol: str) -> bool:
        """判断是否支持股票 K 线图表（仅 A 股 SH/SZ/BJ 与美股 US，排除场外基金 OF）。"""
        canonical = canonical_symbol(symbol)
        if ":" not in canonical:
            return False
        market, code = canonical.split(":", 1)
        if market in _ASHARE_MARKETS:
            return len(code) == 6 and code.isdigit()
        if market == "US":
            return bool(_US_SYMBOL_RE.match(code))
        return False

    def calendar_for_market(self, market: str) -> AShareTradingCalendar:
        """按市场返回对应交易日历（US 用美东日历，其余用 A 股日历）。"""
        return self.us_calendar if market.upper() == "US" else self.a_calendar

    def expected_closed_date(self, market: str, now: datetime) -> date:
        """推算指定市场理论最近一个已收盘交易日，用于判断休市缓存是否新鲜。"""
        current = _as_utc(now)
        normalized_market = market.upper()
        calendar = self.calendar_for_market(normalized_market)
        local = current.astimezone(calendar.timezone)
        close_cutoff = time(16, 0) if normalized_market == "US" else time(15, 0)
        candidate = (
            local.date() - timedelta(days=1)
            if calendar.is_trading_day(local) and local.time().replace(tzinfo=None) < close_cutoff
            else local.date()
        )
        for _ in range(14):
            if calendar.is_trading_day(candidate):
                return candidate
            candidate -= timedelta(days=1)
        return candidate

    def _request_json(
        self,
        url: str,
        *,
        referer: str = "https://quote.eastmoney.com/",
    ) -> Mapping[str, object]:
        """发起有界 HTTP GET 请求并按精确 Decimal 解析 JSON 对象。"""
        request = Request(
            url,
            headers={
                "Accept": "application/json, text/plain, */*",
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/126.0.0.0 Safari/537.36"
                ),
                "Referer": referer,
                "Connection": "close",
            },
        )
        body = self._transport(request, self.timeout_seconds)
        if len(body) > self._max_response_bytes:
            raise ValueError("图表行情响应超过大小限制")
        text = body.decode("utf-8-sig") if isinstance(body, bytes) else str(body)
        payload = json.loads(
            text,
            parse_float=Decimal,
            parse_int=int,
            parse_constant=EastmoneyQuoteProvider._reject_json_constant,
        )
        if not isinstance(payload, Mapping):
            raise ValueError("图表行情响应格式无效")
        return payload

    @staticmethod
    def _parse_date(raw: object) -> str | None:
        """解析 YYYY-MM-DD 日期字符串，格式无效返回 None。"""
        text = str(raw or "").strip()[:10]
        if len(text) != 10:
            return None
        try:
            return datetime.strptime(text, "%Y-%m-%d").date().isoformat()
        except ValueError:
            return None

    @staticmethod
    def _parse_volume(raw: object) -> int:
        """将成交量字段安全解析为非负整数。"""
        if raw is None or raw == "":
            return 0
        try:
            value = ensure_decimal(raw, field="volume")
            return max(0, int(value))
        except (TypeError, ValueError):
            return 0

    def _resolve_eastmoney_us_markets(self, code: str) -> list[str]:
        """按已缓存交易所优先返回待尝试的东财美股市场码顺序（105/106/107）。"""
        cached = self._us_resolver.get_cached(code)
        if cached is None:
            cached = self._us_resolver.resolve(
                code,
                transport=self._transport,
                timeout_seconds=self.timeout_seconds,
            )
        candidates: list[str] = []
        if cached in _US_UPSTREAM_MARKETS:
            candidates.append(cached)
        for market_code in _US_UPSTREAM_MARKETS:
            if market_code not in candidates:
                candidates.append(market_code)
        return candidates

    def _fetch_longbridge_raw_bars(
        self,
        canonical: str,
        *,
        market: str,
        period: ChartPeriod,
        limit: int,
    ) -> list[tuple[str, Decimal, Decimal, Decimal, Decimal, int]]:
        """通过长桥多周期拉取器解析 OHLCV 原始行列表。"""
        if self._longbridge_candlesticks_fetcher is None:
            return []
        if not is_longbridge_supported_symbol(canonical):
            return []
        candles = self._longbridge_candlesticks_fetcher(canonical, period, limit)
        if not candles:
            return []

        market_tz = self.calendar_for_market(market).timezone
        rows: list[tuple[str, Decimal, Decimal, Decimal, Decimal, int]] = []
        for item in candles:
            ts = normalize_longbridge_timestamp(getattr(item, "timestamp", None))
            if ts is None:
                continue
            bar_date = ts.astimezone(market_tz).date().isoformat()
            try:
                open_p = EastmoneyQuoteProvider._optional_decimal(getattr(item, "open", None), field_name="open")
                high_p = EastmoneyQuoteProvider._optional_decimal(getattr(item, "high", None), field_name="high")
                low_p = EastmoneyQuoteProvider._optional_decimal(getattr(item, "low", None), field_name="low")
                close_p = EastmoneyQuoteProvider._optional_decimal(getattr(item, "close", None), field_name="close")
            except (TypeError, ValueError):
                continue
            if (
                open_p is None
                or high_p is None
                or low_p is None
                or close_p is None
                or open_p <= 0
                or high_p <= 0
                or low_p <= 0
                or close_p <= 0
                or high_p < low_p
            ):
                continue
            volume = self._parse_volume(getattr(item, "volume", 0))
            rows.append((bar_date, open_p, high_p, low_p, close_p, volume))
        return rows

    def _fetch_eastmoney_kline_raw(
        self,
        secid: str,
        *,
        period: ChartPeriod,
        limit: int,
    ) -> list[tuple[str, Decimal, Decimal, Decimal, Decimal, int]]:
        """从东方财富 kline/get 拉取前复权 OHLCV 原始行列表。"""
        query = urlencode(
            {
                "secid": secid,
                "klt": _EASTMONEY_KLT[period],
                "fqt": "1",
                "lmt": str(limit + 1),
                "end": "20500101",
                "fields1": "f1,f2,f3,f4,f5,f6",
                "fields2": "f51,f52,f53,f54,f55,f56",
            }
        )
        payload = self._request_json(f"{self._eastmoney_kline_url}?{query}")
        data = payload.get("data")
        if not isinstance(data, Mapping):
            return []
        klines = data.get("klines")
        if not isinstance(klines, list):
            return []
        rows: list[tuple[str, Decimal, Decimal, Decimal, Decimal, int]] = []
        for item in klines:
            if not isinstance(item, str):
                continue
            parts = item.split(",")
            if len(parts) < 5:
                continue
            bar_date = self._parse_date(parts[0])
            if bar_date is None:
                continue
            try:
                open_p = EastmoneyQuoteProvider._optional_decimal(parts[1], field_name="open")
                close_p = EastmoneyQuoteProvider._optional_decimal(parts[2], field_name="close")
                high_p = EastmoneyQuoteProvider._optional_decimal(parts[3], field_name="high")
                low_p = EastmoneyQuoteProvider._optional_decimal(parts[4], field_name="low")
            except (TypeError, ValueError):
                continue
            if (
                open_p is None
                or close_p is None
                or high_p is None
                or low_p is None
                or open_p <= 0
                or close_p <= 0
                or high_p <= 0
                or low_p <= 0
                or high_p < low_p
            ):
                continue
            volume = self._parse_volume(parts[5] if len(parts) >= 6 else 0)
            rows.append((bar_date, open_p, high_p, low_p, close_p, volume))
        return rows

    def _fetch_tencent_us_kline_raw(
        self,
        code: str,
        *,
        period: Literal["day", "week", "month"],
        limit: int,
    ) -> list[tuple[str, Decimal, Decimal, Decimal, Decimal, int]]:
        """从腾讯美股前复权 K 线接口探测后缀并拉取日/周/月 OHLCV 原始行列表。"""
        preferred = self._us_resolver.get_cached(code)
        suffixes: list[str] = []
        if preferred and preferred in _US_MARKET_TO_TENCENT_SUFFIX:
            suffixes.append(_US_MARKET_TO_TENCENT_SUFFIX[preferred])
        for suffix in _TENCENT_US_SUFFIX_ORDER:
            if suffix not in suffixes:
                suffixes.append(suffix)

        for suffix in suffixes:
            tencent_symbol = f"us{code}{suffix}"
            try:
                query = urlencode({"param": f"{tencent_symbol},{period},,,{limit + 1},qfq"})
                payload = self._request_json(
                    f"{self._tencent_us_kline_url}?{query}",
                    referer="https://gu.qq.com/",
                )
            except Exception:
                continue
            data = payload.get("data")
            if not isinstance(data, Mapping):
                continue
            symbol_node = data.get(tencent_symbol)
            if not isinstance(symbol_node, Mapping):
                continue
            raw_list = symbol_node.get(f"qfq{period}") or symbol_node.get(period)
            if not isinstance(raw_list, list) or not raw_list:
                continue
            rows: list[tuple[str, Decimal, Decimal, Decimal, Decimal, int]] = []
            for item in raw_list:
                if not isinstance(item, list) or len(item) < 5:
                    continue
                bar_date = self._parse_date(item[0])
                if bar_date is None:
                    continue
                try:
                    open_p = EastmoneyQuoteProvider._optional_decimal(item[1], field_name="open")
                    close_p = EastmoneyQuoteProvider._optional_decimal(item[2], field_name="close")
                    high_p = EastmoneyQuoteProvider._optional_decimal(item[3], field_name="high")
                    low_p = EastmoneyQuoteProvider._optional_decimal(item[4], field_name="low")
                except (TypeError, ValueError):
                    continue
                if (
                    open_p is None
                    or close_p is None
                    or high_p is None
                    or low_p is None
                    or open_p <= 0
                    or close_p <= 0
                    or high_p <= 0
                    or low_p <= 0
                    or high_p < low_p
                ):
                    continue
                volume = self._parse_volume(item[5] if len(item) >= 6 else 0)
                rows.append((bar_date, open_p, high_p, low_p, close_p, volume))
            if rows:
                mapped_market = _TENCENT_SUFFIX_TO_US_MARKET.get(suffix)
                if mapped_market:
                    self._us_resolver.remember(code, mapped_market)
                return rows
        return []

    def fetch_kline(
        self,
        symbol: str,
        period: ChartPeriod,
        *,
        allow_longbridge: bool = True,
    ) -> ChartSnapshot:
        """按优先级（长桥主源 -> 东财/腾讯备源）拉取指定周期前复权 K 线，支持跳过长桥。"""
        canonical = canonical_symbol(symbol)
        if not self.supports_symbol(canonical):
            raise ValueError("K 线图仅支持沪深北和美股证券")
        market, code = canonical.split(":", 1)
        limit = _DEFAULT_KLINE_LIMITS[period]
        now = self.now()
        bars: tuple[ChartBar, ...] = ()
        provider_name = "eastmoney-kline"
        last_error: Exception | None = None

        if (
            allow_longbridge
            and self._longbridge_candlesticks_fetcher is not None
            and is_longbridge_supported_symbol(canonical)
        ):
            try:
                if period == "quarter":
                    raw = self._fetch_longbridge_raw_bars(
                        canonical, market=market, period="quarter", limit=limit + 1
                    )
                    if raw:
                        bars = finalize_kline_bars(raw, limit=limit)
                    else:
                        monthly_raw = self._fetch_longbridge_raw_bars(
                            canonical, market=market, period="month", limit=(limit + 2) * 3
                        )
                        if monthly_raw:
                            bars = aggregate_monthly_to_quarterly(monthly_raw, limit=limit)
                else:
                    raw = self._fetch_longbridge_raw_bars(
                        canonical, market=market, period=period, limit=limit + 1
                    )
                    if raw:
                        bars = finalize_kline_bars(raw, limit=limit)
                if bars:
                    provider_name = "longbridge-kline"
            except Exception as exc:
                last_error = exc

        if not bars and market in _ASHARE_MARKETS:
            upstream_market = "1" if market == "SH" else "0"
            try:
                raw = self._fetch_eastmoney_kline_raw(
                    f"{upstream_market}.{code}", period=period, limit=limit
                )
                if raw:
                    bars = finalize_kline_bars(raw, limit=limit)
                    provider_name = "eastmoney-kline"
            except Exception as exc:
                last_error = exc

        if not bars and market == "US":
            try:
                if period == "quarter":
                    monthly_raw = self._fetch_tencent_us_kline_raw(
                        code, period="month", limit=(limit + 2) * 3
                    )
                    if monthly_raw:
                        bars = aggregate_monthly_to_quarterly(monthly_raw, limit=limit)
                        provider_name = "tencent-us-kline"
                else:
                    raw = self._fetch_tencent_us_kline_raw(code, period=period, limit=limit)
                    if raw:
                        bars = finalize_kline_bars(raw, limit=limit)
                        provider_name = "tencent-us-kline"
            except Exception as exc:
                last_error = exc

            if not bars:
                for upstream_market in self._resolve_eastmoney_us_markets(code):
                    try:
                        raw = self._fetch_eastmoney_kline_raw(
                            f"{upstream_market}.{code}", period=period, limit=limit
                        )
                        if raw:
                            self._us_resolver.remember(code, upstream_market)
                            bars = finalize_kline_bars(raw, limit=limit)
                            provider_name = "eastmoney-kline"
                            break
                    except Exception as exc:
                        last_error = exc

        if not bars:
            if last_error is not None:
                raise last_error
            raise ValueError("暂无该周期 K 线数据")

        calendar = self.calendar_for_market(market)
        if calendar.is_session_open(now):
            as_of_date = now.astimezone(calendar.timezone).date().isoformat()
        else:
            expected = self.expected_closed_date(market, now).isoformat()
            as_of_date = max(bars[-1].date, expected)

        return ChartSnapshot(
            symbol=canonical,
            period=period,
            series_kind="kline",
            adjust=_DEFAULT_ADJUST,
            fetched_at=now,
            provider=provider_name,
            trading_date=bars[-1].date,
            as_of_date=as_of_date,
            bars=bars,
            is_stale=False,
            error=None,
        )


class ChartDataService:
    """多周期 K 线缓存与持久化协调器：内存 LRU + SQLite 双层缓存。"""

    def __init__(
        self,
        provider: ChartDataProvider,
        *,
        max_cached: int = 128,
        network_enabled: bool = True,
    ) -> None:
        """初始化内存缓存、失败冷却表与按标的周期粒度的单飞锁。"""
        if max_cached <= 0:
            raise ValueError("max_cached must be positive")
        self.provider = provider
        self.max_cached = max_cached
        self.network_enabled = network_enabled
        self._memory: OrderedDict[tuple[str, ChartPeriod], ChartSnapshot] = OrderedDict()
        self._failed_at: dict[tuple[str, ChartPeriod], datetime] = {}
        self._locks: dict[tuple[str, ChartPeriod], asyncio.Lock] = {}

    def _lock_for(self, key: tuple[str, ChartPeriod]) -> asyncio.Lock:
        """返回指定 (证券, 周期) 键的并发单飞锁。"""
        lock = self._locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[key] = lock
        return lock

    def _remember(self, key: tuple[str, ChartPeriod], snapshot: ChartSnapshot) -> ChartSnapshot:
        """写入有界内存 LRU 缓存。"""
        self._memory[key] = snapshot
        self._memory.move_to_end(key)
        while len(self._memory) > self.max_cached:
            oldest, _ = self._memory.popitem(last=False)
            self._failed_at.pop(oldest, None)
        return snapshot

    def _is_kline_fresh(
        self,
        snapshot: ChartSnapshot,
        *,
        market: str,
        period: ChartPeriod,
        now: datetime,
    ) -> bool:
        """判断 K 线缓存是否新鲜：休市覆盖最新已收盘日零请求，交易时段按周期 TTL 复用。"""
        if not snapshot.bars:
            return False
        calendar = self.provider.calendar_for_market(market)
        if calendar.is_session_open(now):
            ttl = _KLINE_TRADING_TTL[period]
            return timedelta(0) <= now - _as_utc(snapshot.fetched_at) < ttl
        expected_closed = self.provider.expected_closed_date(market, now).isoformat()
        covered_date = snapshot.as_of_date or snapshot.bars[-1].date
        return covered_date >= expected_closed

    def _load_persisted_kline(
        self,
        session: Session,
        security: Security,
        period: ChartPeriod,
    ) -> ChartSnapshot | None:
        """从 SQLite security_chart_cache 读取历史持久化 K 线快照。"""
        row = session.scalar(
            select(SecurityChartCache).where(
                SecurityChartCache.security_id == security.id,
                SecurityChartCache.period == period,
                SecurityChartCache.adjust == _DEFAULT_ADJUST,
            )
        )
        if row is None:
            return None
        bars = deserialize_bars_json(row.payload_json)
        if not bars:
            return None
        canonical = canonical_symbol(f"{security.market}:{security.symbol}")
        return ChartSnapshot(
            symbol=canonical,
            period=period,
            series_kind="kline",
            adjust=row.adjust,
            fetched_at=_as_utc(row.fetched_at),
            provider=row.provider,
            trading_date=bars[-1].date,
            as_of_date=row.as_of_date,
            bars=bars,
            is_stale=False,
            error=None,
        )

    def _save_persisted_kline(
        self,
        session: Session,
        security: Security,
        period: ChartPeriod,
        snapshot: ChartSnapshot,
    ) -> None:
        """将最新有效 K 线快照写入或更新至 SQLite security_chart_cache。"""
        if not snapshot.bars:
            return
        payload_json = serialize_bars_json(snapshot.bars)
        as_of_date = snapshot.as_of_date or snapshot.bars[-1].date
        row = session.scalar(
            select(SecurityChartCache).where(
                SecurityChartCache.security_id == security.id,
                SecurityChartCache.period == period,
                SecurityChartCache.adjust == _DEFAULT_ADJUST,
            )
        )
        if row is None:
            row = SecurityChartCache(
                security_id=security.id,
                period=period,
                adjust=_DEFAULT_ADJUST,
                as_of_date=as_of_date,
                payload_json=payload_json,
                provider=snapshot.provider,
                fetched_at=_as_utc(snapshot.fetched_at),
            )
            session.add(row)
        else:
            row.as_of_date = as_of_date
            row.payload_json = payload_json
            row.provider = snapshot.provider
            row.fetched_at = _as_utc(snapshot.fetched_at)
        try:
            session.commit()
        except Exception:
            session.rollback()
            logger.warning("持久化 K 线缓存失败: security=%s period=%s", security.id, period)

    async def read(
        self,
        session: Session,
        security: Security,
        period: ChartPeriod,
    ) -> ChartSnapshot:
        """读取指定证券与周期的 K 线快照，自动应用内存缓存、SQLite 持久化与失败降级。"""
        canonical = canonical_symbol(f"{security.market}:{security.symbol}")
        now = self.provider.now()
        if not self.provider.supports_symbol(canonical):
            return ChartSnapshot(
                symbol=canonical,
                period=period,
                series_kind="kline",
                adjust=_DEFAULT_ADJUST,
                fetched_at=now,
                provider="unsupported",
                is_stale=False,
                error="当前证券暂不支持该股票周期图表",
            )

        key = (canonical, period)
        async with self._lock_for(key):
            now = self.provider.now()
            cached = self._memory.get(key)
            if cached is None:
                persisted = self._load_persisted_kline(session, security, period)
                if persisted is not None:
                    cached = self._remember(key, persisted)

            if cached is not None and self._is_kline_fresh(
                cached, market=security.market, period=period, now=now
            ):
                self._memory.move_to_end(key)
                return cached

            if not self.network_enabled:
                if cached is not None:
                    return replace(cached, is_stale=True)
                return ChartSnapshot(
                    symbol=canonical,
                    period=period,
                    series_kind="kline",
                    adjust=_DEFAULT_ADJUST,
                    fetched_at=now,
                    provider="mock",
                    is_stale=True,
                    error="当前为模拟行情模式，暂无公网图表数据",
                )

            failed_at = self._failed_at.get(key)
            if failed_at is not None and timedelta(0) <= now - failed_at < _FAILURE_COOLDOWN:
                if cached is not None:
                    return replace(cached, is_stale=True, error=cached.error or "行情刷新暂不可用，显示历史缓存")
                return ChartSnapshot(
                    symbol=canonical,
                    period=period,
                    series_kind="kline",
                    adjust=_DEFAULT_ADJUST,
                    fetched_at=now,
                    provider="eastmoney",
                    is_stale=True,
                    error="行情刷新冷却中，请稍后重试",
                )

            try:
                fresh = await asyncio.to_thread(self.provider.fetch_kline, canonical, period)
            except Exception as exc:
                self._failed_at[key] = now
                error_msg = str(exc) or "图表行情拉取失败"
                if cached is not None:
                    degraded = replace(cached, is_stale=True, error=error_msg)
                    return self._remember(key, degraded)
                return ChartSnapshot(
                    symbol=canonical,
                    period=period,
                    series_kind="kline",
                    adjust=_DEFAULT_ADJUST,
                    fetched_at=now,
                    provider="eastmoney",
                    is_stale=True,
                    error=error_msg,
                )

            self._failed_at.pop(key, None)
            self._save_persisted_kline(session, security, period, fresh)
            return self._remember(key, fresh)

    async def read_symbol(
        self,
        symbol: str,
        period: ChartPeriod,
        *,
        allow_longbridge: bool = True,
    ) -> ChartSnapshot:
        """按规范证券代码读取多周期 K 线（仅使用进程级内存缓存，不依赖 securities 表）。"""
        canonical = canonical_symbol(symbol)
        now = self.provider.now()
        if not self.provider.supports_symbol(canonical):
            return ChartSnapshot(
                symbol=canonical,
                period=period,
                series_kind="kline",
                adjust=_DEFAULT_ADJUST,
                fetched_at=now,
                provider="unsupported",
                is_stale=False,
                error="当前证券暂不支持该股票周期图表",
            )

        market, _ = canonical.split(":", 1)
        key = (canonical, period)
        async with self._lock_for(key):
            now = self.provider.now()
            cached = self._memory.get(key)
            if cached is not None and self._is_kline_fresh(
                cached, market=market, period=period, now=now
            ):
                self._memory.move_to_end(key)
                return cached

            if not self.network_enabled:
                if cached is not None:
                    return replace(cached, is_stale=True)
                return ChartSnapshot(
                    symbol=canonical,
                    period=period,
                    series_kind="kline",
                    adjust=_DEFAULT_ADJUST,
                    fetched_at=now,
                    provider="mock",
                    is_stale=True,
                    error="当前为模拟行情模式，暂无公网图表数据",
                )

            failed_at = self._failed_at.get(key)
            if failed_at is not None and timedelta(0) <= now - failed_at < _FAILURE_COOLDOWN:
                if cached is not None:
                    return replace(
                        cached,
                        is_stale=True,
                        error=cached.error or "行情刷新暂不可用，显示历史缓存",
                    )
                return ChartSnapshot(
                    symbol=canonical,
                    period=period,
                    series_kind="kline",
                    adjust=_DEFAULT_ADJUST,
                    fetched_at=now,
                    provider="eastmoney",
                    is_stale=True,
                    error="行情刷新冷却中，请稍后重试",
                )

            try:
                fresh = await asyncio.to_thread(
                    self.provider.fetch_kline,
                    canonical,
                    period,
                    allow_longbridge=allow_longbridge,
                )
            except Exception as exc:
                self._failed_at[key] = now
                error_msg = str(exc) or "图表行情拉取失败"
                if cached is not None:
                    degraded = replace(cached, is_stale=True, error=error_msg)
                    return self._remember(key, degraded)
                return ChartSnapshot(
                    symbol=canonical,
                    period=period,
                    series_kind="kline",
                    adjust=_DEFAULT_ADJUST,
                    fetched_at=now,
                    provider="eastmoney",
                    is_stale=True,
                    error=error_msg,
                )

            self._failed_at.pop(key, None)
            return self._remember(key, fresh)
