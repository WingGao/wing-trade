"""账户自动费率计算与导入费用覆盖的纯 Decimal 单元测试。"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from app.domain.enums import TradeSide
from app.services.account_fees import (
    calculate_account_trade_fees,
    resolve_import_trade_fees,
)


def _cn_account(
    *,
    commission_rate: str = "0.0002",
    commission_min: str = "5",
    commission_side: str = "BOTH",
    stamp_duty_rate: str = "0.0005",
    stamp_duty_side: str = "SELL",
) -> SimpleNamespace:
    """构造测试用 CNY A 股账户对象。"""
    return SimpleNamespace(
        currency="CNY",
        commission_rate=Decimal(commission_rate),
        commission_min=Decimal(commission_min),
        commission_side=commission_side,
        stamp_duty_rate=Decimal(stamp_duty_rate),
        stamp_duty_side=stamp_duty_side,
    )


def test_cn_stock_buy_and_sell_auto_fee_calculation() -> None:
    """验证 CNY 个股买卖的最低佣金保底、按比例计算及印花税仅卖出规则。"""
    account = _cn_account()
    stock = SimpleNamespace(market="CN", security_type="STOCK")

    # 小额买入：1000 * 10 = 10000，万2 = 2 元 < 最低 5 元 -> 佣金 5.0000，印花税 0.0000
    buy_small = calculate_account_trade_fees(
        account=account,
        security=stock,
        side=TradeSide.BUY,
        qty=Decimal("1000"),
        price=Decimal("10"),
    )
    assert buy_small.applicable is True
    assert buy_small.has_rate_config is True
    assert buy_small.commission == Decimal("5.0000")
    assert buy_small.stamp_duty == Decimal("0.0000")

    # 大额卖出：5000 * 12.345 = 61725，万2 = 12.345 -> 四舍五入 12.3500；万5 = 30.8625 -> 30.8600
    sell_large = calculate_account_trade_fees(
        account=account,
        security=stock,
        side=TradeSide.SELL,
        qty=Decimal("5000"),
        price=Decimal("12.345"),
    )
    assert sell_large.commission == Decimal("12.3500")
    assert sell_large.stamp_duty == Decimal("30.8600")


def test_cn_stock_waived_minimum_and_directional_sides() -> None:
    """验证免五账户与单向收费（仅买/仅卖）方向控制。"""
    account = _cn_account(
        commission_rate="0.00015",
        commission_min="0",
        commission_side="BUY",
        stamp_duty_rate="0.001",
        stamp_duty_side="BOTH",
    )
    stock = SimpleNamespace(market="CN", security_type="STOCK")

    buy_res = calculate_account_trade_fees(
        account=account,
        security=stock,
        side=TradeSide.BUY,
        qty=Decimal("100"),
        price=Decimal("10"),
    )
    assert buy_res.commission == Decimal("0.1500")
    assert buy_res.stamp_duty == Decimal("1.0000")

    sell_res = calculate_account_trade_fees(
        account=account,
        security=stock,
        side=TradeSide.SELL,
        qty=Decimal("100"),
        price=Decimal("10"),
    )
    assert sell_res.commission == Decimal("0.0000")
    assert sell_res.stamp_duty == Decimal("1.0000")


def test_usd_and_fund_are_not_applicable_for_cn_auto_fees() -> None:
    """验证美股账户与场外基金不适用 CNY 自动费率，费用默认 0。"""
    cn_account = _cn_account()
    usd_account = SimpleNamespace(
        currency="USD",
        commission_rate=Decimal("0.0002"),
        commission_min=Decimal("5"),
        commission_side="BOTH",
        stamp_duty_rate=Decimal("0.0005"),
        stamp_duty_side="SELL",
    )
    of_fund = SimpleNamespace(market="OF", security_type="FUND")
    us_stock = SimpleNamespace(market="US", security_type="STOCK")

    fund_res = calculate_account_trade_fees(
        account=cn_account,
        security=of_fund,
        side=TradeSide.SELL,
        qty=Decimal("1000"),
        price=Decimal("1.5"),
    )
    assert fund_res.applicable is False
    assert fund_res.commission == Decimal("0.0000")
    assert fund_res.stamp_duty == Decimal("0.0000")

    us_res = calculate_account_trade_fees(
        account=usd_account,
        security=us_stock,
        side=TradeSide.SELL,
        qty=Decimal("10"),
        price=Decimal("200"),
    )
    assert us_res.applicable is False
    assert us_res.commission == Decimal("0.0000")
    assert us_res.stamp_duty == Decimal("0.0000")


def test_resolve_import_trade_fees_merges_auto_and_explicit_overrides() -> None:
    """验证导入行留空费用走自动计算，显式提供数值时精确覆盖。"""
    account = _cn_account()
    stock = SimpleNamespace(market="CN", security_type="STOCK")

    # 全部留空 -> 自动计算
    auto_only = resolve_import_trade_fees(
        account=account,
        security=stock,
        side=TradeSide.SELL,
        qty=Decimal("1000"),
        price=Decimal("20"),
    )
    assert auto_only.commission_auto is True
    assert auto_only.stamp_duty_auto is True
    assert auto_only.fees.commission == Decimal("5.0000")
    assert auto_only.fees.stamp_duty == Decimal("10.0000")
    assert auto_only.fees.transfer_fee == Decimal("0.0000")
    assert auto_only.fees.other_fee == Decimal("0.0000")

    # 显式覆盖佣金和过户费，印花税继续自动计算
    mixed = resolve_import_trade_fees(
        account=account,
        security=stock,
        side=TradeSide.SELL,
        qty=Decimal("1000"),
        price=Decimal("20"),
        commission=Decimal("3.20"),
        transfer_fee=Decimal("0.40"),
    )
    assert mixed.commission_auto is False
    assert mixed.stamp_duty_auto is True
    assert mixed.fees.commission == Decimal("3.2000")
    assert mixed.fees.stamp_duty == Decimal("10.0000")
    assert mixed.fees.transfer_fee == Decimal("0.4000")
    assert mixed.fees.total == Decimal("13.6000")
