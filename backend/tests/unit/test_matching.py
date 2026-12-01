from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.domain.exceptions import InsufficientLotQtyError, ValidationError
from app.services.matching import MatchingService


def _lot(
    identifier: str,
    *,
    qty: str,
    executed_at: datetime,
    price: str = "10",
    created_at: datetime | None = None,
    status: str = "OPEN",
    account_id: str = "account",
    security_id: str = "security",
    strategy_id: str = "strategy",
) -> SimpleNamespace:
    """构造自动配对测试所需的最小批次对象。"""
    remaining = Decimal(qty)
    unit_price = Decimal(price)
    return SimpleNamespace(
        id=identifier,
        account_id=account_id,
        security_id=security_id,
        strategy_id=strategy_id,
        original_qty=remaining,
        original_cost=remaining * unit_price,
        remaining_qty=remaining,
        remaining_cost=remaining * unit_price,
        unit_cost=unit_price,
        purchase_price=unit_price,
        executed_at=executed_at,
        created_at=created_at or executed_at,
        status=status,
    )


def test_lifo_preview_uses_newest_lot_then_previous_lot() -> None:
    """最近买入优先应跨批次补足卖出数量。"""
    older = _lot("older", qty="10", executed_at=datetime(2026, 11, 1, tzinfo=UTC))
    newer = _lot("newer", qty="4", executed_at=datetime(2026, 11, 2, tzinfo=UTC))

    requests = MatchingService.lifo_preview([older, newer], "6")

    assert [(request.lot_id, request.matched_qty) for request in requests] == [
        ("newer", Decimal("4.0000")),
        ("older", Decimal("2.0000")),
    ]


def test_lifo_preview_is_deterministic_for_equal_execution_time() -> None:
    """相同买入时间应按创建时间和编号稳定地从新到旧排序。"""
    first_at = datetime(2026, 11, 2, tzinfo=UTC)
    second_at = datetime(2026, 11, 2, 1, tzinfo=UTC)
    first = _lot("a", qty="2", executed_at=first_at, created_at=first_at)
    second = _lot("b", qty="2", executed_at=first_at, created_at=second_at)

    requests = MatchingService.lifo_preview([first, second], "3")

    assert [(request.lot_id, request.matched_qty) for request in requests] == [
        ("b", Decimal("2.0000")),
        ("a", Decimal("1.0000")),
    ]


def test_lifo_preview_excludes_ineligible_lots_and_reports_shortfall() -> None:
    """已结清、范围不符、零数量和未来买入不得参与自动配对。"""
    sell_at = datetime(2026, 11, 5, tzinfo=UTC)
    eligible = _lot("eligible", qty="3", executed_at=datetime(2026, 11, 1, tzinfo=UTC))
    future = _lot("future", qty="10", executed_at=datetime(2026, 11, 6, tzinfo=UTC))
    closed = _lot(
        "closed",
        qty="10",
        executed_at=datetime(2026, 11, 2, tzinfo=UTC),
        status="CLOSED",
    )
    empty = _lot("empty", qty="0", executed_at=datetime(2026, 11, 3, tzinfo=UTC))
    other_account = _lot(
        "other-account",
        qty="10",
        executed_at=datetime(2026, 11, 4, tzinfo=UTC),
        account_id="other",
    )
    other_security = _lot(
        "other-security",
        qty="10",
        executed_at=datetime(2026, 11, 4, 1, tzinfo=UTC),
        security_id="other-security",
    )
    other_strategy = _lot(
        "other-strategy",
        qty="10",
        executed_at=datetime(2026, 11, 4, 2, tzinfo=UTC),
        strategy_id="other-strategy",
    )
    lots = [eligible, future, closed, empty, other_account, other_security, other_strategy]

    requests = MatchingService.auto_preview(
        lots,
        "3",
        method="LIFO",
        sell_executed_at=sell_at,
        account_id="account",
        security_id="security",
        strategy_id="strategy",
    )
    assert [request.lot_id for request in requests] == ["eligible"]

    with pytest.raises(InsufficientLotQtyError):
        MatchingService.auto_preview(
            lots,
            "4",
            method="LIFO",
            sell_executed_at=sell_at,
            account_id="account",
            security_id="security",
            strategy_id="strategy",
        )

    with pytest.raises(ValidationError):
        MatchingService.auto_preview(lots, "1", method="MANUAL")


def test_fifo_preview_remains_the_compatible_default() -> None:
    """未指定新策略时仍按最早买入优先配对。"""
    older = _lot("older", qty="2", executed_at=datetime(2026, 11, 1, tzinfo=UTC))
    newer = _lot("newer", qty="2", executed_at=datetime(2026, 11, 2, tzinfo=UTC))

    requests = MatchingService.auto_preview([newer, older], "1")

    assert requests[0].lot_id == "older"


@pytest.mark.parametrize(
    ("quantities", "sell_qty", "expected"),
    [
        (["10", "4"], "6", [("1", "3"), ("0", "3")]),
        (["10", "4"], "10", [("1", "4"), ("0", "6")]),
        (["4", "4", "4"], "10", [("2", "4"), ("1", "3"), ("0", "3")]),
        (["10", "10"], "3", [("1", "3")]),
        (["10", "1", "1"], "9", [("2", "1"), ("1", "1"), ("0", "7")]),
        (["1.5000", "0.5000"], "1.0001", [("1", "0.5"), ("0", "0.5001")]),
    ],
)
def test_equal_preview_conserves_quantity_with_capacity_and_integer_remainders(
    quantities: list[str],
    sell_qty: str,
    expected: list[tuple[str, str]],
) -> None:
    """等量策略只选最少新批次，容量不足继续均分且不丢失整数余股或旧小数股。"""
    lots = [
        _lot(str(index), qty=qty, executed_at=datetime(2026, 11, index + 1, tzinfo=UTC))
        for index, qty in enumerate(quantities)
    ]
    requests = MatchingService.auto_preview(lots, sell_qty, method="EQUAL")
    assert [(item.lot_id, item.matched_qty) for item in requests] == [
        (lot_id, Decimal(qty)) for lot_id, qty in expected
    ]
    assert sum((item.matched_qty for item in requests), Decimal("0")) == Decimal(sell_qty)


def test_equal_preview_rejects_insufficient_and_future_lots() -> None:
    """等量策略仍必须执行原有时间过滤和缺量校验。"""
    lots = [
        _lot("old", qty="2", executed_at=datetime(2026, 11, 1, tzinfo=UTC)),
        _lot("future", qty="10", executed_at=datetime(2026, 11, 3, tzinfo=UTC)),
    ]
    with pytest.raises(InsufficientLotQtyError):
        MatchingService.auto_preview(
            lots,
            "3",
            method="EQUAL",
            sell_executed_at=datetime(2026, 11, 2, tzinfo=UTC),
        )


def test_lowest_price_preview_prioritizes_low_price_then_newest_and_fills_sequentially() -> None:
    """最低优先应按买入价从低到高、同价按最近买入优先顺次扣满。"""
    high = _lot("high", qty="500", price="16.8", executed_at=datetime(2026, 11, 1, tzinfo=UTC))
    low_old = _lot("low-old", qty="500", price="16.5", executed_at=datetime(2026, 11, 2, tzinfo=UTC))
    low_new = _lot("low-new", qty="200", price="16.5", executed_at=datetime(2026, 11, 3, tzinfo=UTC))

    # 16.5x500 + 16.8x500 卖 600 -> 16.5x500, 16.8x100
    simple = MatchingService.auto_preview([high, low_old], "600", method="LOWEST_PRICE")
    assert [(item.lot_id, item.matched_qty) for item in simple] == [
        ("low-old", Decimal("500")),
        ("high", Decimal("100")),
    ]

    # 同价 16.5 时最近买入优先：先扣 low-new(200)，再扣 low-old(500)，最后扣 high(100)
    with_tie = MatchingService.auto_preview([high, low_old, low_new], "800", method="LOWEST_PRICE")
    assert [(item.lot_id, item.matched_qty) for item in with_tie] == [
        ("low-new", Decimal("200")),
        ("low-old", Decimal("500")),
        ("high", Decimal("100")),
    ]


def test_lowest_price_preview_rejects_insufficient_and_future_lots() -> None:
    """最低优先策略仍必须执行原有时间过滤和缺量校验。"""
    lots = [
        _lot("old", qty="200", price="16.8", executed_at=datetime(2026, 11, 1, tzinfo=UTC)),
        _lot("future-low", qty="500", price="16.0", executed_at=datetime(2026, 11, 3, tzinfo=UTC)),
    ]
    with pytest.raises(InsufficientLotQtyError):
        MatchingService.auto_preview(
            lots,
            "300",
            method="LOWEST_PRICE",
            sell_executed_at=datetime(2026, 11, 2, tzinfo=UTC),
        )


def test_highest_price_preview_prioritizes_high_price_then_newest_and_fills_sequentially() -> None:
    """最高优先应按买入价从高到低、同价按最近买入优先顺次扣满。"""
    low = _lot("low", qty="500", price="10.0", executed_at=datetime(2026, 11, 1, tzinfo=UTC))
    mid = _lot("mid", qty="300", price="12.0", executed_at=datetime(2026, 11, 2, tzinfo=UTC))
    high_old = _lot(
        "high-old", qty="400", price="15.0", executed_at=datetime(2026, 11, 3, tzinfo=UTC)
    )
    high_new = _lot(
        "high-new", qty="200", price="15.0", executed_at=datetime(2026, 11, 4, tzinfo=UTC)
    )

    # 15.0x200(新) -> 15.0x400(旧) -> 12.0x300 -> 10.0x100
    requests = MatchingService.highest_price_preview([low, mid, high_old, high_new], "1000")
    assert [(item.lot_id, item.matched_qty) for item in requests] == [
        ("high-new", Decimal("200")),
        ("high-old", Decimal("400")),
        ("mid", Decimal("300")),
        ("low", Decimal("100")),
    ]


def test_highest_price_preview_rejects_insufficient_and_future_lots() -> None:
    """最高优先策略仍必须执行原有时间过滤和缺量校验。"""
    lots = [
        _lot("old", qty="200", price="10.0", executed_at=datetime(2026, 11, 1, tzinfo=UTC)),
        _lot("future-high", qty="500", price="18.0", executed_at=datetime(2026, 11, 3, tzinfo=UTC)),
    ]
    with pytest.raises(InsufficientLotQtyError):
        MatchingService.auto_preview(
            lots,
            "300",
            method="HIGHEST_PRICE",
            sell_executed_at=datetime(2026, 11, 2, tzinfo=UTC),
        )
