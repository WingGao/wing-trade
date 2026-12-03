"""个股与账户级交易 CSV 批量导入的只读试算预览与单事务原子提交服务。"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any, TypeVar
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from app.api.schemas.trade import (
    AccountTradeImportRequest,
    AccountTradeImportRowInput,
    TradeImportRequest,
    TradeImportRowInput,
)
from app.domain.enums import MatchingMethod, TradeSide, TradeSource, TradeStatus
from app.domain.exceptions import (
    DomainError,
    EntityNotFoundError,
    InsufficientLotQtyError,
    ValidationError,
)
from app.domain.markets import MARKET_CURRENCY, currency_for_market
from app.domain.precision import round_amount, round_price, round_qty
from app.domain.time import assume_utc, format_beijing_iso
from app.market_data.security_info import SecurityCandidate
from app.models.ledger import Account, Cycle, Lot, ProfitTarget, Security, Trade, TradeMatch
from app.models.notification import ProfitAlertDelivery
from app.services.account_fees import (
    has_configured_cn_fee_rates,
    is_cn_stock_fee_applicable,
    is_fund_security,
    resolve_import_trade_fees,
)
from app.services.accounting import AccountingService
from app.services.cycle import CycleService
from app.services.ledger import TradeLedgerService
from app.services.matching import MatchingService
from app.services.position_refresh import PositionRefreshService

ALLOWED_IMPORT_MATCHING_METHODS = frozenset(
    {MatchingMethod.LOWEST_PRICE, MatchingMethod.HIGHEST_PRICE}
)
_KNOWN_SUFFIX_MARKETS = frozenset({"SH", "SZ", "BJ", "OF", "US", "HK", "SS"})
_US_TICKER_PATTERN = re.compile(r"^[A-Z][A-Z0-9.\-]{0,11}$")
_CN_SIX_DIGIT_PATTERN = re.compile(r"^\d{6}$")
_RowT = TypeVar("_RowT", bound=TradeImportRowInput)
ExternalSecurityLookup = Callable[[str], Sequence[SecurityCandidate]]


@dataclass(frozen=True)
class ImportRowError:
    """导入单行校验或模拟配对时产生的错误描述。"""

    row_number: int
    code: str
    message: str


@dataclass(frozen=True)
class ImportCommitResult:
    """导入提交成功后的批次汇总结果。"""

    import_batch_id: str
    account_id: str
    security_id: str
    strategy_id: str
    matching_method: MatchingMethod
    trades: list[Trade]
    buy_count: int
    sell_count: int


@dataclass(frozen=True)
class ResolvedImportSecurity:
    """账户级导入中完成市场与证券目录解析后的标的描述。"""

    market: str
    symbol: str
    name: str
    security_type: str
    existing_security: Security | None
    is_new: bool

    @property
    def id(self) -> str | None:
        """返回已建档证券主键，未建档标的返回 None。"""
        return self.existing_security.id if self.existing_security is not None else None

    @property
    def key(self) -> tuple[str, str]:
        """返回规范化的 (market, symbol) 分组键。"""
        return (self.market, self.symbol)

    def label(self) -> str:
        """返回用于错误提示和日志的「市场:代码 名称」标签。"""
        if self.name and self.name != self.symbol:
            return f"{self.market}:{self.symbol} {self.name}"
        return f"{self.market}:{self.symbol}"


@dataclass(frozen=True)
class AccountImportCommitResult:
    """账户级多标的批量导入提交成功后的批次汇总结果。"""

    import_batch_id: str
    account_id: str
    strategy_id: str
    matching_method: MatchingMethod
    trades: list[Trade]
    created_securities: list[Security]
    security_count: int
    buy_count: int
    sell_count: int


@dataclass(frozen=True)
class _SecuritySimulationResult:
    """单标的只读模拟的内部聚合结果，供个股与账户级预览复用。"""

    errors: list[ImportRowError]
    items: list[dict[str, Any]]
    total_count: int
    buy_count: int
    sell_count: int
    total_fees: Decimal
    realized_pnl: Decimal
    ending_qty: Decimal


@dataclass(frozen=True)
class ClearSecurityTradesResult:
    """清空指定账户/标的/策略下全部交易流水及派生持仓的结果汇总。"""

    account_id: str
    security_id: str
    strategy_id: str
    deleted_trades: int
    deleted_lots: int
    deleted_matches: int
    deleted_cycles: int


def _fmt(value: Decimal | None, scale: int = 4) -> str | None:
    """将精确 Decimal 格式化为指定小数位字符串。"""
    return None if value is None else f"{value:.{scale}f}"


def _requires_integer_qty(security: object) -> bool:
    """判断标的是否要求整数股数（A 股非基金股票要求整数，美股与场外基金支持小数）。"""
    market = str(getattr(security, "market", "") or "").strip().upper()
    if market == "US" or is_fund_security(security):
        return False
    return True


def _sort_import_rows(rows: Sequence[_RowT]) -> list[_RowT]:
    """按成交时间升序、同时间买入先于卖出、原始行号升序稳定排序。"""
    return sorted(
        rows,
        key=lambda row: (
            assume_utc(row.executed_at),
            0 if row.side == TradeSide.BUY else 1,
            row.row_number,
        ),
    )


def _normalize_market_token(raw_market: str) -> str:
    """规范化市场缩写（如 SS 归一为 SH），保留未知市场交由上层报错。"""
    token = raw_market.strip().upper()
    if token == "SS":
        return "SH"
    return token


def _parse_symbol_and_market(
    *,
    row_number: int,
    raw_symbol: str,
    raw_market: str | None,
) -> tuple[str | None, str, ImportRowError | None]:
    """拆解证券代码中的市场前缀/后缀并与可选市场列交叉校验。"""
    cleaned_symbol = raw_symbol.strip().upper()
    cleaned_market = _normalize_market_token(raw_market) if raw_market and raw_market.strip() else None

    symbol_market: str | None = None
    code = cleaned_symbol

    if ":" in cleaned_symbol:
        prefix, rest = cleaned_symbol.split(":", 1)
        symbol_market = _normalize_market_token(prefix)
        code = rest.strip()
    elif "." in cleaned_symbol:
        base, suffix = cleaned_symbol.rsplit(".", 1)
        normalized_suffix = suffix.strip().upper()
        if normalized_suffix in _KNOWN_SUFFIX_MARKETS and base.strip():
            symbol_market = _normalize_market_token(normalized_suffix)
            code = base.strip()

    if not code:
        return (
            None,
            "",
            ImportRowError(
                row_number=row_number,
                code="INVALID_SYMBOL",
                message=f"第 {row_number} 行证券代码为空或格式无效：{raw_symbol}",
            ),
        )

    if symbol_market is not None and symbol_market not in MARKET_CURRENCY:
        return (
            None,
            code,
            ImportRowError(
                row_number=row_number,
                code="UNSUPPORTED_MARKET",
                message=(
                    f"第 {row_number} 行市场「{symbol_market}」不受支持"
                    "（仅支持 SH / SZ / BJ / OF / US）"
                ),
            ),
        )

    if cleaned_market is not None and cleaned_market not in MARKET_CURRENCY:
        return (
            None,
            code,
            ImportRowError(
                row_number=row_number,
                code="UNSUPPORTED_MARKET",
                message=(
                    f"第 {row_number} 行市场列「{cleaned_market}」不受支持"
                    "（仅支持 SH / SZ / BJ / OF / US）"
                ),
            ),
        )

    if symbol_market is not None and cleaned_market is not None and symbol_market != cleaned_market:
        return (
            None,
            code,
            ImportRowError(
                row_number=row_number,
                code="SECURITY_MARKET_CONFLICT",
                message=(
                    f"第 {row_number} 行证券代码市场「{symbol_market}」"
                    f"与市场列「{cleaned_market}」不一致"
                ),
            ),
        )

    return (symbol_market or cleaned_market), code, None


def _infer_cn_market_by_code(symbol: str) -> tuple[str, str] | None:
    """按明确 A 股/场内 ETF 号段推断市场与类型；存在歧义的号段返回 None。"""
    if not _CN_SIX_DIGIT_PATTERN.match(symbol):
        return None
    if symbol.startswith(("60", "68")):
        return ("SH", "STOCK")
    if symbol.startswith(("51", "56", "58")):
        return ("SH", "ETF")
    if symbol.startswith("30"):
        return ("SZ", "STOCK")
    if symbol.startswith(("15", "16")):
        return ("SZ", "ETF")
    if symbol.startswith(("43", "83", "87", "92")):
        return ("BJ", "STOCK")
    return None


class TradeImportService:
    """提供个股交易 CSV 批量导入的只读试算与单事务原子写入能力。"""

    def __init__(self, session: Session, *, actor: str | None = None) -> None:
        """初始化服务，事务边界由调用方统一管理。"""
        self.session = session
        self.actor = actor

    def _load_existing_latest_trade_meta(
        self,
        *,
        account_id: str,
        security_id: str,
        strategy_id: str | None,
    ) -> tuple[datetime | None, bool]:
        """读取当前范围已有最新有效交易的时间，以及该时刻是否存在卖出交易。"""
        if not strategy_id:
            return None, False
        existing_trades = list(
            self.session.scalars(
                select(Trade).where(
                    Trade.account_id == account_id,
                    Trade.security_id == security_id,
                    Trade.strategy_id == strategy_id,
                    Trade.status == TradeStatus.ACTIVE.value,
                )
            )
        )
        if not existing_trades:
            return None, False
        latest_dt = max(assume_utc(trade.executed_at) for trade in existing_trades)
        has_sell_at_latest = any(
            assume_utc(trade.executed_at) == latest_dt and trade.side == TradeSide.SELL.value
            for trade in existing_trades
        )
        return latest_dt, has_sell_at_latest

    def _load_existing_open_lot_copies(
        self,
        *,
        account_id: str,
        security_id: str,
        strategy_id: str | None,
    ) -> list[SimpleNamespace]:
        """读取当前开放周期内可卖出的未结清批次并复制为只读内存对象。"""
        if not strategy_id:
            return []
        cycle = CycleService.get_open_cycle(self.session, account_id, security_id, strategy_id)
        if cycle is None:
            return []
        cycle_lots = self.session.scalars(
            select(Lot)
            .options(selectinload(Lot.buy_trade))
            .where(Lot.cycle_id == cycle.id, Lot.status == "OPEN")
        )
        copies: list[SimpleNamespace] = []
        for lot in cycle_lots:
            if round_qty(lot.remaining_qty) <= 0:
                continue
            buy_trade = lot.buy_trade
            lot_buy_price = (
                round_price(buy_trade.price)
                if buy_trade is not None
                else round_price(lot.unit_cost)
            )
            lot_buy_time = (
                assume_utc(buy_trade.executed_at)
                if buy_trade is not None
                else assume_utc(lot.executed_at)
            )
            lot_buy_qty = (
                round_qty(buy_trade.qty)
                if buy_trade is not None
                else round_qty(lot.original_qty)
            )
            copies.append(
                SimpleNamespace(
                    id=lot.id,
                    buy_trade_id=lot.buy_trade_id,
                    account_id=lot.account_id,
                    security_id=lot.security_id,
                    strategy_id=lot.strategy_id,
                    executed_at=assume_utc(lot.executed_at),
                    created_at=assume_utc(lot.created_at),
                    original_qty=round_qty(lot.original_qty),
                    original_cost=round_amount(lot.original_cost),
                    remaining_qty=round_qty(lot.remaining_qty),
                    remaining_cost=round_amount(lot.remaining_cost),
                    unit_cost=round_price(lot.unit_cost),
                    purchase_price=lot_buy_price,
                    status="OPEN",
                    buy_trade=SimpleNamespace(
                        price=lot_buy_price,
                        executed_at=lot_buy_time,
                        qty=lot_buy_qty,
                    ),
                    source_row_number=None,
                )
            )
        return copies

    def _validate_rows_static(
        self,
        *,
        rows: Sequence[TradeImportRowInput],
        security: object,
        latest_existing_dt: datetime | None,
        has_sell_at_latest: bool,
        security_label: str | None = None,
    ) -> list[ImportRowError]:
        """校验单行静态规则：A 股整数股数及仅追加时间顺序约束。"""
        errors: list[ImportRowError] = []
        require_int = _requires_integer_qty(security)
        latest_label = (
            format_beijing_iso(latest_existing_dt) if latest_existing_dt is not None else ""
        )
        scope_prefix = f"（{security_label}）" if security_label else ""
        for row in rows:
            qty = round_qty(row.qty)
            if require_int and qty != qty.to_integral_value():
                errors.append(
                    ImportRowError(
                        row_number=row.row_number,
                        code="INVALID_QUANTITY",
                        message=(
                            f"第 {row.row_number} 行{scope_prefix}数量 {row.qty} 须为正整数"
                            "（A 股不支持小数股数）"
                        ),
                    )
                )
            row_utc = assume_utc(row.executed_at)
            if latest_existing_dt is not None:
                if row_utc < latest_existing_dt:
                    errors.append(
                        ImportRowError(
                            row_number=row.row_number,
                            code="HISTORICAL_TRADE_NOT_ALLOWED",
                            message=(
                                f"第 {row.row_number} 行{scope_prefix}成交时间早于当前标的已有最新交易时间"
                                f"（{latest_label}），仅支持追加模式导入"
                            ),
                        )
                    )
                elif (
                    row_utc == latest_existing_dt
                    and has_sell_at_latest
                    and row.side == TradeSide.BUY
                ):
                    errors.append(
                        ImportRowError(
                            row_number=row.row_number,
                            code="HISTORICAL_TRADE_NOT_ALLOWED",
                            message=(
                                f"第 {row.row_number} 行{scope_prefix}买入时间与已有最新卖出时间"
                                f"（{latest_label}）相同，请将成交时间调整为晚于最新交易"
                            ),
                        )
                    )
        return errors

    def _simulate_security_rows(
        self,
        *,
        account: Account,
        security: object,
        existing_security_id: str | None,
        strategy_id: str | None,
        matching_method: MatchingMethod,
        rows: Sequence[TradeImportRowInput],
        security_label: str | None = None,
    ) -> _SecuritySimulationResult:
        """对单一标的的一组导入行执行静态校验、自动费率计算与内存卖出配对模拟。"""
        sorted_rows = _sort_import_rows(rows)
        if existing_security_id is not None:
            latest_existing_dt, has_sell_at_latest = self._load_existing_latest_trade_meta(
                account_id=account.id,
                security_id=existing_security_id,
                strategy_id=strategy_id,
            )
            open_lots = self._load_existing_open_lot_copies(
                account_id=account.id,
                security_id=existing_security_id,
                strategy_id=strategy_id,
            )
        else:
            latest_existing_dt, has_sell_at_latest = None, False
            open_lots = []

        errors = self._validate_rows_static(
            rows=sorted_rows,
            security=security,
            latest_existing_dt=latest_existing_dt,
            has_sell_at_latest=has_sell_at_latest,
            security_label=security_label,
        )

        virtual_strategy_id = strategy_id or "__PREVIEW_DEFAULT__"
        virtual_security_id = (
            existing_security_id
            or f"__PREVIEW_SEC_{getattr(security, 'market', '')}_{getattr(security, 'symbol', '')}"
        )
        base_created_at = max(
            (lot.created_at for lot in open_lots),
            default=datetime(2020, 1, 1, tzinfo=assume_utc(sorted_rows[0].executed_at).tzinfo),
        )
        scope_prefix = f"（{security_label}）" if security_label else ""

        preview_items: list[dict[str, Any]] = []
        total_fees = Decimal("0.0000")
        total_realized_pnl = Decimal("0.0000")
        buy_count = 0
        sell_count = 0
        simulation_broken = False

        for idx, row in enumerate(sorted_rows, start=1):
            resolved_fees = resolve_import_trade_fees(
                account=account,
                security=security,
                side=row.side,
                qty=row.qty,
                price=row.price,
                commission=row.commission,
                stamp_duty=row.stamp_duty,
                transfer_fee=row.transfer_fee,
                other_fee=row.other_fee,
            )
            row_utc = assume_utc(row.executed_at)
            memo = row.memo.strip() if row.memo is not None and row.memo.strip() != "" else None

            if row.side == TradeSide.BUY:
                buy_count += 1
                buy_calc = AccountingService.calculate_buy(row.qty, row.price, resolved_fees.fees)
                total_fees = round_amount(total_fees + resolved_fees.fees.total)
                virtual_lot = SimpleNamespace(
                    id=f"import-row-{row.row_number}",
                    buy_trade_id=f"import-trade-{row.row_number}",
                    account_id=account.id,
                    security_id=virtual_security_id,
                    strategy_id=virtual_strategy_id,
                    executed_at=row_utc,
                    created_at=base_created_at + timedelta(microseconds=idx),
                    original_qty=buy_calc.qty,
                    original_cost=buy_calc.cash_out,
                    remaining_qty=buy_calc.qty,
                    remaining_cost=buy_calc.cash_out,
                    unit_cost=buy_calc.unit_cost,
                    purchase_price=buy_calc.price,
                    status="OPEN",
                    buy_trade=SimpleNamespace(
                        price=buy_calc.price,
                        executed_at=row_utc,
                        qty=buy_calc.qty,
                    ),
                    source_row_number=row.row_number,
                )
                open_lots.append(virtual_lot)
                preview_items.append(
                    {
                        "rowNumber": row.row_number,
                        "orderIndex": idx,
                        "executedAt": format_beijing_iso(row_utc),
                        "side": TradeSide.BUY.value,
                        "qty": _fmt(buy_calc.qty),
                        "price": _fmt(buy_calc.price, 6),
                        "grossAmount": _fmt(buy_calc.gross),
                        "commission": _fmt(resolved_fees.fees.commission),
                        "stampDuty": _fmt(resolved_fees.fees.stamp_duty),
                        "transferFee": _fmt(resolved_fees.fees.transfer_fee),
                        "otherFee": _fmt(resolved_fees.fees.other_fee),
                        "feesTotal": _fmt(resolved_fees.fees.total),
                        "commissionAuto": resolved_fees.commission_auto,
                        "stampDutyAuto": resolved_fees.stamp_duty_auto,
                        "memo": memo,
                        "realizedPnl": None,
                        "matches": [],
                    }
                )
            else:
                sell_count += 1
                sell_calc = AccountingService.calculate_sell(row.qty, row.price, resolved_fees.fees)
                total_fees = round_amount(total_fees + resolved_fees.fees.total)
                matches_out: list[dict[str, Any]] = []
                row_realized_pnl: Decimal | None = None

                if not simulation_broken:
                    active_lots = [
                        lot
                        for lot in open_lots
                        if lot.status == "OPEN" and round_qty(lot.remaining_qty) > 0
                    ]
                    if not active_lots:
                        errors.append(
                            ImportRowError(
                                row_number=row.row_number,
                                code="INSUFFICIENT_LOT_QTY",
                                message=(
                                    f"第 {row.row_number} 行{scope_prefix}卖出数量 "
                                    f"{sell_calc.qty.normalize()} 时当前无可用持仓批次"
                                ),
                            )
                        )
                        simulation_broken = True
                    else:
                        lots_by_id = {lot.id: lot for lot in active_lots}
                        try:
                            requests = MatchingService.auto_preview(
                                active_lots,
                                sell_calc.qty,
                                method=matching_method,
                                sell_executed_at=row_utc,
                                account_id=account.id,
                                security_id=virtual_security_id,
                                strategy_id=virtual_strategy_id,
                            )
                            allocations = MatchingService.allocate(
                                lots_by_id,
                                requests,
                                sell_qty=sell_calc.qty,
                                sell_cash_in=sell_calc.cash_in,
                                method=matching_method,
                                account_id=account.id,
                                security_id=virtual_security_id,
                                strategy_id=virtual_strategy_id,
                                sell_executed_at=row_utc,
                            )
                            row_realized_pnl = Decimal("0.0000")
                            for alloc in allocations:
                                matched_lot = lots_by_id[alloc.lot_id]
                                row_realized_pnl = round_amount(
                                    row_realized_pnl + alloc.realized_pnl
                                )
                                buy_exec_iso = format_beijing_iso(matched_lot.executed_at)
                                matches_out.append(
                                    {
                                        "lotId": alloc.lot_id,
                                        "sourceRowNumber": matched_lot.source_row_number,
                                        "buyExecutedAt": buy_exec_iso,
                                        "buyPrice": _fmt(matched_lot.purchase_price, 6),
                                        "matchedQty": _fmt(alloc.matched_qty),
                                        "allocatedBuyCost": _fmt(alloc.allocated_buy_cost),
                                        "allocatedSellNet": _fmt(alloc.allocated_sell_net),
                                        "realizedPnl": _fmt(alloc.realized_pnl),
                                        "matchingMethod": alloc.method.value,
                                    }
                                )
                            total_realized_pnl = round_amount(
                                total_realized_pnl + row_realized_pnl
                            )
                            # 若当前周期内批次已全部扣完，清空开放批次列表以模拟周期闭仓。
                            if all(round_qty(lot.remaining_qty) <= 0 for lot in open_lots):
                                open_lots = []
                        except InsufficientLotQtyError as exc:
                            available_total = sum(
                                (
                                    round_qty(lot.remaining_qty)
                                    for lot in active_lots
                                    if assume_utc(lot.executed_at) <= row_utc
                                ),
                                Decimal("0.0000"),
                            )
                            errors.append(
                                ImportRowError(
                                    row_number=row.row_number,
                                    code=exc.code,
                                    message=(
                                        f"第 {row.row_number} 行{scope_prefix}卖出数量 "
                                        f"{sell_calc.qty.normalize()} "
                                        f"超过当时可用持仓 {available_total.normalize()}"
                                    ),
                                )
                            )
                            simulation_broken = True
                        except DomainError as exc:
                            errors.append(
                                ImportRowError(
                                    row_number=row.row_number,
                                    code=exc.code,
                                    message=(
                                        f"第 {row.row_number} 行{scope_prefix}卖出配对失败："
                                        f"{exc.message}"
                                    ),
                                )
                            )
                            simulation_broken = True

                preview_items.append(
                    {
                        "rowNumber": row.row_number,
                        "orderIndex": idx,
                        "executedAt": format_beijing_iso(row_utc),
                        "side": TradeSide.SELL.value,
                        "qty": _fmt(sell_calc.qty),
                        "price": _fmt(sell_calc.price, 6),
                        "grossAmount": _fmt(sell_calc.gross),
                        "commission": _fmt(resolved_fees.fees.commission),
                        "stampDuty": _fmt(resolved_fees.fees.stamp_duty),
                        "transferFee": _fmt(resolved_fees.fees.transfer_fee),
                        "otherFee": _fmt(resolved_fees.fees.other_fee),
                        "feesTotal": _fmt(resolved_fees.fees.total),
                        "commissionAuto": resolved_fees.commission_auto,
                        "stampDutyAuto": resolved_fees.stamp_duty_auto,
                        "memo": memo,
                        "realizedPnl": _fmt(row_realized_pnl),
                        "matches": matches_out,
                    }
                )

        ending_qty = round_qty(
            sum(
                (round_qty(lot.remaining_qty) for lot in open_lots if lot.status == "OPEN"),
                Decimal("0.0000"),
            )
        )
        return _SecuritySimulationResult(
            errors=errors,
            items=preview_items,
            total_count=len(sorted_rows),
            buy_count=buy_count,
            sell_count=sell_count,
            total_fees=total_fees,
            realized_pnl=total_realized_pnl,
            ending_qty=ending_qty,
        )

    def preview(
        self,
        *,
        account: Account,
        security: Security,
        strategy_id: str | None,
        payload: TradeImportRequest,
    ) -> dict[str, Any]:
        """在内存中完整模拟个股批量导入的费率计算与卖出配对，严格只读不写库。"""
        if payload.matching_method not in ALLOWED_IMPORT_MATCHING_METHODS:
            raise ValidationError("导入匹配策略仅支持最低优先或最高优先")

        sim = self._simulate_security_rows(
            account=account,
            security=security,
            existing_security_id=security.id,
            strategy_id=strategy_id,
            matching_method=payload.matching_method,
            rows=payload.rows,
        )
        return {
            "canImport": len(sim.errors) == 0,
            "accountId": account.id,
            "securityId": security.id,
            "strategyId": strategy_id,
            "currency": account.currency,
            "matchingMethod": payload.matching_method.value,
            "feeAutoApplicable": is_cn_stock_fee_applicable(account, security),
            "summary": {
                "totalCount": sim.total_count,
                "buyCount": sim.buy_count,
                "sellCount": sim.sell_count,
                "totalFees": _fmt(sim.total_fees),
                "realizedPnl": _fmt(sim.realized_pnl),
                "endingQty": _fmt(sim.ending_qty),
            },
            "errors": [
                {"rowNumber": err.row_number, "code": err.code, "message": err.message}
                for err in sim.errors
            ],
            "items": sim.items,
        }

    def commit(
        self,
        *,
        account: Account,
        security: Security,
        strategy_id: str,
        payload: TradeImportRequest,
    ) -> ImportCommitResult:
        """在调用方写事务中按序原子写入批量交易，任何行失败直接抛出异常回滚。"""
        if payload.matching_method not in ALLOWED_IMPORT_MATCHING_METHODS:
            raise ValidationError("导入匹配策略仅支持最低优先或最高优先")

        sorted_rows = _sort_import_rows(payload.rows)
        latest_existing_dt, has_sell_at_latest = self._load_existing_latest_trade_meta(
            account_id=account.id,
            security_id=security.id,
            strategy_id=strategy_id,
        )
        static_errors = self._validate_rows_static(
            rows=sorted_rows,
            security=security,
            latest_existing_dt=latest_existing_dt,
            has_sell_at_latest=has_sell_at_latest,
        )
        if static_errors:
            raise ValidationError(
                static_errors[0].message,
                details={
                    "errors": [
                        {"rowNumber": err.row_number, "code": err.code, "message": err.message}
                        for err in static_errors
                    ]
                },
            )

        import_batch_id = str(uuid4())
        ledger = TradeLedgerService(self.session, actor=self.actor)
        created_trades: list[Trade] = []
        buy_count = 0
        sell_count = 0

        for row in sorted_rows:
            resolved_fees = resolve_import_trade_fees(
                account=account,
                security=security,
                side=row.side,
                qty=row.qty,
                price=row.price,
                commission=row.commission,
                stamp_duty=row.stamp_duty,
                transfer_fee=row.transfer_fee,
                other_fee=row.other_fee,
            )
            memo = row.memo.strip() if row.memo is not None and row.memo.strip() != "" else None
            if row.side == TradeSide.BUY:
                trade = ledger.buy(
                    account_id=account.id,
                    security_id=security.id,
                    strategy_id=strategy_id,
                    executed_at=row.executed_at,
                    qty=row.qty,
                    price=row.price,
                    fees=resolved_fees.fees,
                    source=TradeSource.IMPORT,
                    import_batch_id=import_batch_id,
                    memo=memo,
                    commit=False,
                )
                buy_count += 1
            else:
                try:
                    trade = ledger.sell(
                        account_id=account.id,
                        security_id=security.id,
                        strategy_id=strategy_id,
                        executed_at=row.executed_at,
                        qty=row.qty,
                        price=row.price,
                        matches=None,
                        matching_method=payload.matching_method,
                        fees=resolved_fees.fees,
                        source=TradeSource.IMPORT,
                        import_batch_id=import_batch_id,
                        memo=memo,
                        commit=False,
                    )
                except DomainError as exc:
                    raise type(exc)(
                        f"第 {row.row_number} 行卖出失败：{exc.message}",
                        details={**(exc.details or {}), "rowNumber": row.row_number},
                    ) from exc
                sell_count += 1
            created_trades.append(trade)

        return ImportCommitResult(
            import_batch_id=import_batch_id,
            account_id=account.id,
            security_id=security.id,
            strategy_id=strategy_id,
            matching_method=payload.matching_method,
            trades=created_trades,
            buy_count=buy_count,
            sell_count=sell_count,
        )

    def _resolve_single_security_key(
        self,
        *,
        account: Account,
        explicit_market: str | None,
        symbol: str,
        csv_name: str | None,
        local_by_key: dict[tuple[str, str], Security],
        local_by_symbol: dict[str, list[Security]],
        external_lookup: ExternalSecurityLookup | None,
    ) -> tuple[ResolvedImportSecurity | None, tuple[str, str] | None]:
        """解析去重后的 (市场, 证券代码) 键；成功返回标的描述，失败返回 (错误码, 错误消息模板)。"""
        target_currency = account.currency.upper()

        # 情况 1：显式指定了市场（前缀、后缀或市场列）。
        if explicit_market is not None:
            sec_currency = currency_for_market(explicit_market)
            if sec_currency != target_currency:
                return (
                    None,
                    (
                        "CURRENCY_MISMATCH",
                        f"标的 {explicit_market}:{symbol} 属于 {sec_currency} 市场，"
                        f"与目标账户币种 {target_currency} 不匹配",
                    ),
                )
            existing = local_by_key.get((explicit_market, symbol))
            if existing is not None:
                return (
                    ResolvedImportSecurity(
                        market=existing.market.upper(),
                        symbol=existing.symbol.upper(),
                        name=existing.name or existing.symbol,
                        security_type=(existing.security_type or "STOCK").upper(),
                        existing_security=existing,
                        is_new=False,
                    ),
                    None,
                )

            ext_match: SecurityCandidate | None = None
            if external_lookup is not None:
                try:
                    candidates = external_lookup(f"{explicit_market}:{symbol}")
                except Exception:
                    candidates = ()
                for cand in candidates:
                    if (
                        cand.market.strip().upper() == explicit_market
                        and cand.symbol.strip().upper() == symbol
                    ):
                        ext_match = cand
                        break

            if ext_match is not None:
                resolved_type = (
                    "FUND"
                    if explicit_market == "OF"
                    else (ext_match.security_type or "STOCK").strip().upper()
                )
                resolved_name = (ext_match.name or "").strip() or csv_name or symbol
            else:
                resolved_type = "FUND" if explicit_market == "OF" else "STOCK"
                resolved_name = csv_name or symbol

            return (
                ResolvedImportSecurity(
                    market=explicit_market,
                    symbol=symbol,
                    name=resolved_name,
                    security_type=resolved_type,
                    existing_security=None,
                    is_new=True,
                ),
                None,
            )

        # 情况 2：未指定市场，优先匹配本地同币种证券目录。
        local_candidates = local_by_symbol.get(symbol, [])
        same_currency_locals = [
            sec
            for sec in local_candidates
            if sec.market.upper() in MARKET_CURRENCY
            and currency_for_market(sec.market) == target_currency
        ]
        if len(same_currency_locals) == 1:
            sec = same_currency_locals[0]
            return (
                ResolvedImportSecurity(
                    market=sec.market.upper(),
                    symbol=sec.symbol.upper(),
                    name=sec.name or sec.symbol,
                    security_type=(sec.security_type or "STOCK").upper(),
                    existing_security=sec,
                    is_new=False,
                ),
                None,
            )
        if len(same_currency_locals) > 1:
            labels = " / ".join(
                f"{sec.market}:{sec.symbol}" + (f" {sec.name}" if sec.name else "")
                for sec in same_currency_locals
            )
            return (
                None,
                (
                    "AMBIGUOUS_SECURITY",
                    f"代码 {symbol} 在本地证券库同时匹配多个标的（{labels}），"
                    "请补充市场前缀或填写市场列",
                ),
            )

        # 本地无同币种匹配时，尝试外部查名精确识别。
        ext_same_currency: dict[tuple[str, str], SecurityCandidate] = {}
        ext_other_currency: dict[tuple[str, str], SecurityCandidate] = {}
        if external_lookup is not None:
            try:
                candidates = external_lookup(symbol)
            except Exception:
                candidates = ()
            for cand in candidates:
                cand_market = cand.market.strip().upper()
                cand_symbol = cand.symbol.strip().upper()
                if cand_symbol != symbol or cand_market not in MARKET_CURRENCY:
                    continue
                if currency_for_market(cand_market) == target_currency:
                    ext_same_currency.setdefault((cand_market, cand_symbol), cand)
                else:
                    ext_other_currency.setdefault((cand_market, cand_symbol), cand)

        if len(ext_same_currency) == 1:
            (cand_market, cand_symbol), cand = next(iter(ext_same_currency.items()))
            existing = local_by_key.get((cand_market, cand_symbol))
            if existing is not None:
                return (
                    ResolvedImportSecurity(
                        market=existing.market.upper(),
                        symbol=existing.symbol.upper(),
                        name=existing.name or existing.symbol,
                        security_type=(existing.security_type or "STOCK").upper(),
                        existing_security=existing,
                        is_new=False,
                    ),
                    None,
                )
            resolved_type = (
                "FUND"
                if cand_market == "OF"
                else (cand.security_type or "STOCK").strip().upper()
            )
            resolved_name = (cand.name or "").strip() or csv_name or cand_symbol
            return (
                ResolvedImportSecurity(
                    market=cand_market,
                    symbol=cand_symbol,
                    name=resolved_name,
                    security_type=resolved_type,
                    existing_security=None,
                    is_new=True,
                ),
                None,
            )

        if len(ext_same_currency) > 1:
            labels = " / ".join(
                f"{cand.market}:{cand.symbol}" + (f" {cand.name}" if cand.name else "")
                for cand in ext_same_currency.values()
            )
            return (
                None,
                (
                    "AMBIGUOUS_SECURITY",
                    f"代码 {symbol} 同时匹配多个标的（{labels}），"
                    "请补充市场前缀（如 SZ: 或 OF:）或填写市场列",
                ),
            )

        # 若本地或其他市场外部查名明确指向另一币种，给出清晰币种冲突错误。
        other_currency_locals = [
            sec
            for sec in local_candidates
            if sec.market.upper() in MARKET_CURRENCY
            and currency_for_market(sec.market) != target_currency
        ]
        if other_currency_locals:
            other = other_currency_locals[0]
            other_cur = currency_for_market(other.market)
            return (
                None,
                (
                    "CURRENCY_MISMATCH",
                    f"标的 {other.market}:{other.symbol} 属于 {other_cur} 市场，"
                    f"与目标账户币种 {target_currency} 不匹配",
                ),
            )
        if ext_other_currency:
            other_cand = next(iter(ext_other_currency.values()))
            other_cur = currency_for_market(other_cand.market)
            return (
                None,
                (
                    "CURRENCY_MISMATCH",
                    f"标的 {other_cand.market}:{other_cand.symbol} 属于 {other_cur} 市场，"
                    f"与目标账户币种 {target_currency} 不匹配",
                ),
            )

        # 外部查名不可用或无匹配时的确定性号段兜底。
        if target_currency == "USD":
            if _US_TICKER_PATTERN.match(symbol):
                return (
                    ResolvedImportSecurity(
                        market="US",
                        symbol=symbol,
                        name=csv_name or symbol,
                        security_type="STOCK",
                        existing_security=None,
                        is_new=True,
                    ),
                    None,
                )
            if _CN_SIX_DIGIT_PATTERN.match(symbol):
                return (
                    None,
                    (
                        "CURRENCY_MISMATCH",
                        f"代码 {symbol} 为 6 位人民币市场代码，与目标账户币种 USD 不匹配",
                    ),
                )
            return (
                None,
                (
                    "UNRESOLVED_SECURITY",
                    f"无法识别美股代码「{symbol}」，请检查证券代码格式",
                ),
            )

        # CNY 账户号段兜底
        inferred = _infer_cn_market_by_code(symbol)
        if inferred is not None:
            inferred_market, inferred_type = inferred
            return (
                ResolvedImportSecurity(
                    market=inferred_market,
                    symbol=symbol,
                    name=csv_name or symbol,
                    security_type=inferred_type,
                    existing_security=None,
                    is_new=True,
                ),
                None,
            )
        if _US_TICKER_PATTERN.match(symbol):
            return (
                None,
                (
                    "CURRENCY_MISMATCH",
                    f"代码 {symbol} 为美股代码，与目标账户币种 CNY 不匹配",
                ),
            )
        return (
            None,
            (
                "UNRESOLVED_SECURITY",
                f"无法唯一确定代码「{symbol}」的市场归属（如 SZ 或 OF），"
                "请补充市场前缀（如 SZ:000001 / OF:005827）或填写市场列",
            ),
        )

    def _resolve_account_securities(
        self,
        *,
        account: Account,
        rows: Sequence[AccountTradeImportRowInput],
        external_lookup: ExternalSecurityLookup | None,
    ) -> tuple[
        dict[tuple[str, str], tuple[ResolvedImportSecurity, list[AccountTradeImportRowInput]]],
        list[ImportRowError],
    ]:
        """批量解析账户级导入行中的全部证券，按规范化 (market, symbol) 分组并返回解析错误。"""
        errors: list[ImportRowError] = []
        parsed_rows: list[tuple[AccountTradeImportRowInput, str | None, str]] = []
        unique_symbols: set[str] = set()
        csv_name_by_raw_key: dict[tuple[str | None, str], str] = {}

        for row in rows:
            explicit_market, code, parse_err = _parse_symbol_and_market(
                row_number=row.row_number,
                raw_symbol=row.symbol,
                raw_market=row.market,
            )
            if parse_err is not None:
                errors.append(parse_err)
                continue
            parsed_rows.append((row, explicit_market, code))
            unique_symbols.add(code)
            raw_key = (explicit_market, code)
            if raw_key not in csv_name_by_raw_key and row.security_name and row.security_name.strip():
                csv_name_by_raw_key[raw_key] = row.security_name.strip()

        local_by_key: dict[tuple[str, str], Security] = {}
        local_by_symbol: dict[str, list[Security]] = {}
        if unique_symbols:
            local_securities = list(
                self.session.scalars(select(Security).where(Security.symbol.in_(unique_symbols)))
            )
            for sec in local_securities:
                key = (sec.market.upper(), sec.symbol.upper())
                local_by_key[key] = sec
                local_by_symbol.setdefault(sec.symbol.upper(), []).append(sec)

        resolved_cache: dict[
            tuple[str | None, str],
            tuple[ResolvedImportSecurity | None, tuple[str, str] | None],
        ] = {}
        grouped: dict[
            tuple[str, str],
            tuple[ResolvedImportSecurity, list[AccountTradeImportRowInput]],
        ] = {}

        for row, explicit_market, code in parsed_rows:
            raw_key = (explicit_market, code)
            if raw_key not in resolved_cache:
                resolved_cache[raw_key] = self._resolve_single_security_key(
                    account=account,
                    explicit_market=explicit_market,
                    symbol=code,
                    csv_name=csv_name_by_raw_key.get(raw_key),
                    local_by_key=local_by_key,
                    local_by_symbol=local_by_symbol,
                    external_lookup=external_lookup,
                )
            resolved, err_info = resolved_cache[raw_key]
            if err_info is not None or resolved is None:
                err_code, err_msg = err_info or ("UNRESOLVED_SECURITY", f"无法解析标的 {code}")
                errors.append(
                    ImportRowError(
                        row_number=row.row_number,
                        code=err_code,
                        message=f"第 {row.row_number} 行{err_msg}",
                    )
                )
                continue
            group_key = resolved.key
            if group_key not in grouped:
                grouped[group_key] = (resolved, [row])
            else:
                existing_resolved, group_rows = grouped[group_key]
                # 若同一新标的在后续行提供了更完整的名称，补齐默认回退名。
                if (
                    existing_resolved.is_new
                    and existing_resolved.name == existing_resolved.symbol
                    and resolved.name
                    and resolved.name != resolved.symbol
                ):
                    existing_resolved = ResolvedImportSecurity(
                        market=existing_resolved.market,
                        symbol=existing_resolved.symbol,
                        name=resolved.name,
                        security_type=existing_resolved.security_type,
                        existing_security=None,
                        is_new=True,
                    )
                    grouped[group_key] = (existing_resolved, group_rows)
                group_rows.append(row)

        return grouped, errors

    def preview_account(
        self,
        *,
        account: Account,
        strategy_id: str | None,
        payload: AccountTradeImportRequest,
        external_lookup: ExternalSecurityLookup | None = None,
    ) -> dict[str, Any]:
        """在内存中只读试算账户级跨多标的 CSV 批量导入，绝不写入任何证券或交易记录。"""
        if payload.matching_method not in ALLOWED_IMPORT_MATCHING_METHODS:
            raise ValidationError("导入匹配策略仅支持最低优先或最高优先")

        grouped, resolution_errors = self._resolve_account_securities(
            account=account,
            rows=payload.rows,
            external_lookup=external_lookup,
        )

        all_errors: list[ImportRowError] = list(resolution_errors)
        all_items: list[dict[str, Any]] = []
        securities_out: list[dict[str, Any]] = []
        total_fees = Decimal("0.0000")
        total_realized_pnl = Decimal("0.0000")
        total_buy_count = 0
        total_sell_count = 0
        new_security_count = 0

        for resolved, group_rows in grouped.values():
            if resolved.is_new:
                new_security_count += 1
            sim = self._simulate_security_rows(
                account=account,
                security=resolved.existing_security or resolved,
                existing_security_id=resolved.id,
                strategy_id=strategy_id,
                matching_method=payload.matching_method,
                rows=group_rows,
                security_label=f"{resolved.market}:{resolved.symbol}",
            )
            all_errors.extend(sim.errors)
            total_fees = round_amount(total_fees + sim.total_fees)
            total_realized_pnl = round_amount(total_realized_pnl + sim.realized_pnl)
            total_buy_count += sim.buy_count
            total_sell_count += sim.sell_count

            securities_out.append(
                {
                    "securityId": resolved.id,
                    "market": resolved.market,
                    "symbol": resolved.symbol,
                    "name": resolved.name,
                    "securityType": resolved.security_type,
                    "isNewSecurity": resolved.is_new,
                    "totalCount": sim.total_count,
                    "buyCount": sim.buy_count,
                    "sellCount": sim.sell_count,
                    "totalFees": _fmt(sim.total_fees),
                    "realizedPnl": _fmt(sim.realized_pnl),
                    "endingQty": _fmt(sim.ending_qty),
                    "errorCount": len(sim.errors),
                }
            )
            for item in sim.items:
                enriched = dict(item)
                enriched["securityId"] = resolved.id
                enriched["market"] = resolved.market
                enriched["symbol"] = resolved.symbol
                enriched["securityName"] = resolved.name
                enriched["securityType"] = resolved.security_type
                enriched["isNewSecurity"] = resolved.is_new
                all_items.append(enriched)

        # 汇总视图按成交时间升序、同时间买入先于卖出、原始行号升序排布，便于对账核验。
        all_items.sort(
            key=lambda item: (
                item["executedAt"],
                0 if item["side"] == TradeSide.BUY.value else 1,
                item["rowNumber"],
            )
        )
        for idx, item in enumerate(all_items, start=1):
            item["orderIndex"] = idx

        all_errors.sort(key=lambda err: (err.row_number, err.code))

        return {
            "canImport": len(all_errors) == 0,
            "accountId": account.id,
            "strategyId": strategy_id,
            "currency": account.currency,
            "matchingMethod": payload.matching_method.value,
            "feeAutoApplicable": (
                account.currency.upper() == "CNY" and has_configured_cn_fee_rates(account)
            ),
            "summary": {
                "securityCount": len(securities_out),
                "newSecurityCount": new_security_count,
                "totalCount": len(all_items),
                "buyCount": total_buy_count,
                "sellCount": total_sell_count,
                "totalFees": _fmt(total_fees),
                "realizedPnl": _fmt(total_realized_pnl),
            },
            "securities": securities_out,
            "errors": [
                {"rowNumber": err.row_number, "code": err.code, "message": err.message}
                for err in all_errors
            ],
            "items": all_items,
        }

    def commit_account(
        self,
        *,
        account: Account,
        strategy_id: str,
        payload: AccountTradeImportRequest,
        external_lookup: ExternalSecurityLookup | None = None,
    ) -> AccountImportCommitResult:
        """在调用方单一写事务中原子建档缺失证券并导入账户级多标的流水，任一失败整批回滚。"""
        if payload.matching_method not in ALLOWED_IMPORT_MATCHING_METHODS:
            raise ValidationError("导入匹配策略仅支持最低优先或最高优先")

        grouped, resolution_errors = self._resolve_account_securities(
            account=account,
            rows=payload.rows,
            external_lookup=external_lookup,
        )

        # 先执行全量解析与静态规则校验，确保任一标的报错即整批拦截，不写任何证券或交易。
        all_static_errors: list[ImportRowError] = list(resolution_errors)
        sorted_groups: list[tuple[ResolvedImportSecurity, list[AccountTradeImportRowInput]]] = []
        for resolved, group_rows in grouped.values():
            sorted_rows = _sort_import_rows(group_rows)
            if resolved.id is not None:
                latest_existing_dt, has_sell_at_latest = self._load_existing_latest_trade_meta(
                    account_id=account.id,
                    security_id=resolved.id,
                    strategy_id=strategy_id,
                )
            else:
                latest_existing_dt, has_sell_at_latest = None, False
            static_errors = self._validate_rows_static(
                rows=sorted_rows,
                security=resolved.existing_security or resolved,
                latest_existing_dt=latest_existing_dt,
                has_sell_at_latest=has_sell_at_latest,
                security_label=f"{resolved.market}:{resolved.symbol}",
            )
            all_static_errors.extend(static_errors)
            sorted_groups.append((resolved, sorted_rows))

        if all_static_errors:
            all_static_errors.sort(key=lambda err: (err.row_number, err.code))
            raise ValidationError(
                all_static_errors[0].message,
                details={
                    "errors": [
                        {"rowNumber": err.row_number, "code": err.code, "message": err.message}
                        for err in all_static_errors
                    ]
                },
            )

        import_batch_id = str(uuid4())
        ledger = TradeLedgerService(self.session, actor=self.actor)
        created_securities: list[Security] = []
        resolved_security_models: dict[tuple[str, str], Security] = {}

        # 在同一事务内先幂等创建缺失证券，后续任意交易失败将连同新证券一并回滚。
        for resolved, _ in sorted_groups:
            if resolved.existing_security is not None:
                resolved_security_models[resolved.key] = resolved.existing_security
                continue
            existing = self.session.scalar(
                select(Security).where(
                    Security.market == resolved.market,
                    Security.symbol == resolved.symbol,
                )
            )
            if existing is not None:
                resolved_security_models[resolved.key] = existing
                continue
            new_security = Security(
                market=resolved.market,
                symbol=resolved.symbol,
                name=resolved.name,
                security_type=resolved.security_type,
            )
            self.session.add(new_security)
            self.session.flush()
            created_securities.append(new_security)
            resolved_security_models[resolved.key] = new_security

        created_trades: list[Trade] = []
        buy_count = 0
        sell_count = 0

        for resolved, sorted_rows in sorted_groups:
            security = resolved_security_models[resolved.key]
            for row in sorted_rows:
                resolved_fees = resolve_import_trade_fees(
                    account=account,
                    security=security,
                    side=row.side,
                    qty=row.qty,
                    price=row.price,
                    commission=row.commission,
                    stamp_duty=row.stamp_duty,
                    transfer_fee=row.transfer_fee,
                    other_fee=row.other_fee,
                )
                memo = (
                    row.memo.strip()
                    if row.memo is not None and row.memo.strip() != ""
                    else None
                )
                if row.side == TradeSide.BUY:
                    trade = ledger.buy(
                        account_id=account.id,
                        security_id=security.id,
                        strategy_id=strategy_id,
                        executed_at=row.executed_at,
                        qty=row.qty,
                        price=row.price,
                        fees=resolved_fees.fees,
                        source=TradeSource.IMPORT,
                        import_batch_id=import_batch_id,
                        memo=memo,
                        commit=False,
                    )
                    buy_count += 1
                else:
                    try:
                        trade = ledger.sell(
                            account_id=account.id,
                            security_id=security.id,
                            strategy_id=strategy_id,
                            executed_at=row.executed_at,
                            qty=row.qty,
                            price=row.price,
                            matches=None,
                            matching_method=payload.matching_method,
                            fees=resolved_fees.fees,
                            source=TradeSource.IMPORT,
                            import_batch_id=import_batch_id,
                            memo=memo,
                            commit=False,
                        )
                    except DomainError as exc:
                        raise type(exc)(
                            f"第 {row.row_number} 行（{security.market}:{security.symbol}）"
                            f"卖出失败：{exc.message}",
                            details={**(exc.details or {}), "rowNumber": row.row_number},
                        ) from exc
                    sell_count += 1
                created_trades.append(trade)

        return AccountImportCommitResult(
            import_batch_id=import_batch_id,
            account_id=account.id,
            strategy_id=strategy_id,
            matching_method=payload.matching_method,
            trades=created_trades,
            created_securities=created_securities,
            security_count=len(sorted_groups),
            buy_count=buy_count,
            sell_count=sell_count,
        )

    def clear_trades(
        self,
        *,
        account_id: str,
        security_id: str,
        strategy_id: str,
        reason: str | None = None,
    ) -> ClearSecurityTradesResult:
        """在调用方写事务中清空指定账户、标的与策略下的全部交易流水、持仓批次、配对与周期。"""
        session = self.session
        trade_ids = list(
            session.scalars(
                select(Trade.id).where(
                    Trade.account_id == account_id,
                    Trade.security_id == security_id,
                    Trade.strategy_id == strategy_id,
                )
            )
        )
        lot_ids = list(
            session.scalars(
                select(Lot.id).where(
                    Lot.account_id == account_id,
                    Lot.security_id == security_id,
                    Lot.strategy_id == strategy_id,
                )
            )
        )
        cycle_ids = list(
            session.scalars(
                select(Cycle.id).where(
                    Cycle.account_id == account_id,
                    Cycle.security_id == security_id,
                    Cycle.strategy_id == strategy_id,
                )
            )
        )

        match_count = 0
        if lot_ids or trade_ids:
            match_cond = (
                (TradeMatch.lot_id.in_(lot_ids) | TradeMatch.sell_trade_id.in_(trade_ids))
                if (lot_ids and trade_ids)
                else (
                    TradeMatch.lot_id.in_(lot_ids)
                    if lot_ids
                    else TradeMatch.sell_trade_id.in_(trade_ids)
                )
            )
            match_ids = list(session.scalars(select(TradeMatch.id).where(match_cond)))
            match_count = len(match_ids)
            if match_ids:
                session.execute(
                    delete(TradeMatch).where(TradeMatch.id.in_(match_ids)),
                    execution_options={"synchronize_session": "fetch"},
                )

        # 严格按外键依赖顺序删除：推送记录 -> 批次止盈目标 -> 批次 -> 交易 -> 周期。
        if lot_ids:
            session.execute(
                delete(ProfitAlertDelivery).where(ProfitAlertDelivery.lot_id.in_(lot_ids)),
                execution_options={"synchronize_session": "fetch"},
            )
            session.execute(
                delete(ProfitTarget).where(ProfitTarget.lot_id.in_(lot_ids)),
                execution_options={"synchronize_session": "fetch"},
            )
            session.execute(
                delete(Lot).where(Lot.id.in_(lot_ids)),
                execution_options={"synchronize_session": "fetch"},
            )
        if trade_ids:
            session.execute(
                delete(Trade).where(Trade.id.in_(trade_ids)),
                execution_options={"synchronize_session": "fetch"},
            )
        if cycle_ids:
            session.execute(
                delete(Cycle).where(Cycle.id.in_(cycle_ids)),
                execution_options={"synchronize_session": "fetch"},
            )

        PositionRefreshService.clear(
            session,
            account_id=account_id,
            security_id=security_id,
            strategy_id=strategy_id,
        )

        if trade_ids or lot_ids or match_count or cycle_ids:
            ledger = TradeLedgerService(session, actor=self.actor)
            ledger._audit(
                "SECURITY",
                security_id,
                "SECURITY_TRADES_CLEARED",
                before={
                    "account_id": account_id,
                    "security_id": security_id,
                    "strategy_id": strategy_id,
                    "trades": len(trade_ids),
                    "lots": len(lot_ids),
                    "matches": match_count,
                    "cycles": len(cycle_ids),
                },
                after={
                    "account_id": account_id,
                    "security_id": security_id,
                    "strategy_id": strategy_id,
                    "trades": 0,
                    "lots": 0,
                    "matches": 0,
                    "cycles": 0,
                },
                reason=reason,
            )

        session.flush()
        return ClearSecurityTradesResult(
            account_id=account_id,
            security_id=security_id,
            strategy_id=strategy_id,
            deleted_trades=len(trade_ids),
            deleted_lots=len(lot_ids),
            deleted_matches=match_count,
            deleted_cycles=len(cycle_ids),
        )


def resolve_readonly_strategy_id(
    session: Session,
    account_id: str,
    strategy_id: str | None,
) -> str | None:
    """只读解析账户下的策略 ID，不隐式创建 DEFAULT 策略以保证预览零写库。"""
    from app.models.ledger import Strategy

    if strategy_id:
        strategy = session.get(Strategy, strategy_id)
        if strategy is None or strategy.account_id != account_id:
            raise EntityNotFoundError(
                "strategy was not found", details={"strategy_id": strategy_id}
            )
        return strategy.id
    strategy = session.scalar(
        select(Strategy)
        .where(Strategy.account_id == account_id, Strategy.name == "DEFAULT")
        .limit(1)
    )
    return strategy.id if strategy is not None else None
