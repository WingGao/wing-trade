"""基于账户费率配置的纯 Decimal 自动费率计算服务。"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.domain.enums import FeeChargeSide, TradeSide
from app.domain.models import Fees
from app.domain.precision import ensure_decimal, round_amount, round_price, round_qty

_FEE_CENT_SCALE = Decimal("0.01")
_ZERO_AMOUNT = Decimal("0.0000")


@dataclass(frozen=True)
class AccountFeeCalculation:
    """单笔成交按账户 A 股费率配置自动计算的结果。"""

    applicable: bool
    has_rate_config: bool
    commission: Decimal
    stamp_duty: Decimal


@dataclass(frozen=True)
class ResolvedImportFees:
    """导入单笔交易合并自动计算与显式覆盖后的最终费用明细。"""

    fees: Fees
    commission_auto: bool
    stamp_duty_auto: bool


def _read_attr(obj: object, name: str, default: object = None) -> object:
    """兼容 ORM 对象、数据类与字典的属性读取辅助函数。"""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _round_fee_cent(value: Decimal) -> Decimal:
    """按 HALF_UP 四舍五入保留 2 位小数（分），并规整为账务 4 位金额精度。"""
    return round_amount(value.quantize(_FEE_CENT_SCALE, rounding=ROUND_HALF_UP))


def is_fund_security(security: object) -> bool:
    """判断证券是否为场外基金（市场为 OF 或类型为 FUND）。"""
    market = str(_read_attr(security, "market", "") or "").strip().upper()
    security_type = str(_read_attr(security, "security_type", "") or "").strip().upper()
    return market == "OF" or security_type == "FUND"


def is_cn_stock_fee_applicable(account: object, security: object) -> bool:
    """判断账户与标的组合是否适用 CNY A 股自动费率计算（CNY 账户且非场外基金）。"""
    currency = str(_read_attr(account, "currency", "") or "").strip().upper()
    return currency == "CNY" and not is_fund_security(security)


def matches_fee_charge_side(rule: FeeChargeSide | str | None, side: TradeSide | str) -> bool:
    """判断费用收取方向规则是否适用于指定买卖方向。"""
    normalized_side = TradeSide(str(side).strip().upper())
    if rule is None or str(rule).strip() == "":
        return True
    normalized_rule = FeeChargeSide(str(rule).strip().upper())
    if normalized_rule == FeeChargeSide.BOTH:
        return True
    return normalized_rule.value == normalized_side.value


def has_configured_cn_fee_rates(account: object) -> bool:
    """判断 CNY 账户是否配置了任意非零佣金率或印花税率。"""
    currency = str(_read_attr(account, "currency", "") or "").strip().upper()
    if currency != "CNY":
        return False
    comm_rate = ensure_decimal(
        _read_attr(account, "commission_rate", Decimal("0")) or Decimal("0"),
        field="commission_rate",
    )
    stamp_rate = ensure_decimal(
        _read_attr(account, "stamp_duty_rate", Decimal("0")) or Decimal("0"),
        field="stamp_duty_rate",
    )
    return comm_rate > 0 or stamp_rate > 0


def calculate_account_trade_fees(
    *,
    account: object,
    security: object,
    side: TradeSide | str,
    qty: object,
    price: object,
) -> AccountFeeCalculation:
    """按账户 A 股费率配置精确计算单笔交易的佣金与印花税（与前端 accountFees.ts 完全同口径）。"""
    if not is_cn_stock_fee_applicable(account, security):
        return AccountFeeCalculation(
            applicable=False,
            has_rate_config=False,
            commission=_ZERO_AMOUNT,
            stamp_duty=_ZERO_AMOUNT,
        )

    has_rate_config = has_configured_cn_fee_rates(account)
    quantity = round_qty(qty)
    unit_price = round_price(price)
    if quantity <= 0 or unit_price <= 0:
        return AccountFeeCalculation(
            applicable=True,
            has_rate_config=has_rate_config,
            commission=_ZERO_AMOUNT,
            stamp_duty=_ZERO_AMOUNT,
        )

    # 保持与前端一致：使用原始精确数量与价格乘积计算毛成交额，避免二次舍入偏差。
    gross = quantity * unit_price

    commission = _ZERO_AMOUNT
    comm_rate = ensure_decimal(
        _read_attr(account, "commission_rate", Decimal("0")) or Decimal("0"),
        field="commission_rate",
    )
    comm_min = ensure_decimal(
        _read_attr(account, "commission_min", Decimal("0")) or Decimal("0"),
        field="commission_min",
    )
    comm_side = _read_attr(account, "commission_side", FeeChargeSide.BOTH.value)
    if comm_rate > 0 and matches_fee_charge_side(str(comm_side), side):
        raw_comm = gross * comm_rate
        if comm_min > 0 and comm_min > raw_comm:
            raw_comm = comm_min
        commission = _round_fee_cent(raw_comm)

    stamp_duty = _ZERO_AMOUNT
    stamp_rate = ensure_decimal(
        _read_attr(account, "stamp_duty_rate", Decimal("0")) or Decimal("0"),
        field="stamp_duty_rate",
    )
    stamp_side = _read_attr(account, "stamp_duty_side", FeeChargeSide.SELL.value)
    if stamp_rate > 0 and matches_fee_charge_side(str(stamp_side), side):
        stamp_duty = _round_fee_cent(gross * stamp_rate)

    return AccountFeeCalculation(
        applicable=True,
        has_rate_config=has_rate_config,
        commission=commission,
        stamp_duty=stamp_duty,
    )


def resolve_import_trade_fees(
    *,
    account: object,
    security: object,
    side: TradeSide | str,
    qty: object,
    price: object,
    commission: object | None = None,
    stamp_duty: object | None = None,
    transfer_fee: object | None = None,
    other_fee: object | None = None,
) -> ResolvedImportFees:
    """合并导入行的显式费用与账户自动费率计算结果：显式非空覆盖，留空自动计算。"""
    auto = calculate_account_trade_fees(
        account=account,
        security=security,
        side=side,
        qty=qty,
        price=price,
    )
    if commission is None:
        final_commission = auto.commission
        commission_auto = auto.applicable and auto.has_rate_config
    else:
        final_commission = round_amount(commission)
        commission_auto = False

    if stamp_duty is None:
        final_stamp_duty = auto.stamp_duty
        stamp_duty_auto = auto.applicable and auto.has_rate_config
    else:
        final_stamp_duty = round_amount(stamp_duty)
        stamp_duty_auto = False

    final_transfer_fee = _ZERO_AMOUNT if transfer_fee is None else round_amount(transfer_fee)
    final_other_fee = _ZERO_AMOUNT if other_fee is None else round_amount(other_fee)

    return ResolvedImportFees(
        fees=Fees(
            commission=final_commission,
            stamp_duty=final_stamp_duty,
            transfer_fee=final_transfer_fee,
            other_fee=final_other_fee,
        ),
        commission_auto=commission_auto,
        stamp_duty_auto=stamp_duty_auto,
    )
