"""个股交易 CSV 批量导入的只读试算预览与单事务原子提交服务。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from app.api.schemas.trade import TradeImportRequest, TradeImportRowInput
from app.domain.enums import MatchingMethod, TradeSide, TradeSource, TradeStatus
from app.domain.exceptions import (
    DomainError,
    EntityNotFoundError,
    InsufficientLotQtyError,
    ValidationError,
)
from app.domain.precision import round_amount, round_price, round_qty
from app.domain.time import assume_utc, format_beijing_iso
from app.models.ledger import Account, Cycle, Lot, ProfitTarget, Security, Trade, TradeMatch
from app.models.notification import ProfitAlertDelivery
from app.services.account_fees import (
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


def _requires_integer_qty(security: Security) -> bool:
    """判断标的是否要求整数股数（A 股非基金股票要求整数，美股与场外基金支持小数）。"""
    market = (security.market or "").strip().upper()
    if market == "US" or is_fund_security(security):
        return False
    return True


def _sort_import_rows(rows: list[TradeImportRowInput]) -> list[TradeImportRowInput]:
    """按成交时间升序、同时间买入先于卖出、原始行号升序稳定排序。"""
    return sorted(
        rows,
        key=lambda row: (
            assume_utc(row.executed_at),
            0 if row.side == TradeSide.BUY else 1,
            row.row_number,
        ),
    )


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
        rows: list[TradeImportRowInput],
        security: Security,
        latest_existing_dt: datetime | None,
        has_sell_at_latest: bool,
    ) -> list[ImportRowError]:
        """校验单行静态规则：A 股整数股数及仅追加时间顺序约束。"""
        errors: list[ImportRowError] = []
        require_int = _requires_integer_qty(security)
        latest_label = (
            format_beijing_iso(latest_existing_dt) if latest_existing_dt is not None else ""
        )
        for row in rows:
            qty = round_qty(row.qty)
            if require_int and qty != qty.to_integral_value():
                errors.append(
                    ImportRowError(
                        row_number=row.row_number,
                        code="INVALID_QUANTITY",
                        message=(
                            f"第 {row.row_number} 行数量 {row.qty} 须为正整数"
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
                                f"第 {row.row_number} 行成交时间早于当前标的已有最新交易时间"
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
                                f"第 {row.row_number} 行买入时间与已有最新卖出时间"
                                f"（{latest_label}）相同，请将成交时间调整为晚于最新交易"
                            ),
                        )
                    )
        return errors

    def preview(
        self,
        *,
        account: Account,
        security: Security,
        strategy_id: str | None,
        payload: TradeImportRequest,
    ) -> dict[str, Any]:
        """在内存中完整模拟批量导入的费率计算与卖出配对，严格只读不写库。"""
        if payload.matching_method not in ALLOWED_IMPORT_MATCHING_METHODS:
            raise ValidationError("导入匹配策略仅支持最低优先或最高优先")

        sorted_rows = _sort_import_rows(payload.rows)
        latest_existing_dt, has_sell_at_latest = self._load_existing_latest_trade_meta(
            account_id=account.id,
            security_id=security.id,
            strategy_id=strategy_id,
        )
        errors = self._validate_rows_static(
            rows=sorted_rows,
            security=security,
            latest_existing_dt=latest_existing_dt,
            has_sell_at_latest=has_sell_at_latest,
        )

        # 内存批次模拟：完全遵循 LedgerService + MatchingService 的开放周期与扣减语义。
        virtual_strategy_id = strategy_id or "__PREVIEW_DEFAULT__"
        open_lots = self._load_existing_open_lot_copies(
            account_id=account.id,
            security_id=security.id,
            strategy_id=strategy_id,
        )
        base_created_at = max(
            (lot.created_at for lot in open_lots),
            default=datetime(2020, 1, 1, tzinfo=assume_utc(sorted_rows[0].executed_at).tzinfo),
        )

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
                    security_id=security.id,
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
                                    f"第 {row.row_number} 行卖出数量 {sell_calc.qty.normalize()} "
                                    "时当前无可用持仓批次"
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
                                method=payload.matching_method,
                                sell_executed_at=row_utc,
                                account_id=account.id,
                                security_id=security.id,
                                strategy_id=virtual_strategy_id,
                            )
                            allocations = MatchingService.allocate(
                                lots_by_id,
                                requests,
                                sell_qty=sell_calc.qty,
                                sell_cash_in=sell_calc.cash_in,
                                method=payload.matching_method,
                                account_id=account.id,
                                security_id=security.id,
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
                                        f"第 {row.row_number} 行卖出数量 "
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
                                    message=f"第 {row.row_number} 行卖出配对失败：{exc.message}",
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
        return {
            "canImport": len(errors) == 0,
            "accountId": account.id,
            "securityId": security.id,
            "strategyId": strategy_id,
            "currency": account.currency,
            "matchingMethod": payload.matching_method.value,
            "feeAutoApplicable": is_cn_stock_fee_applicable(account, security),
            "summary": {
                "totalCount": len(sorted_rows),
                "buyCount": buy_count,
                "sellCount": sell_count,
                "totalFees": _fmt(total_fees),
                "realizedPnl": _fmt(total_realized_pnl),
                "endingQty": _fmt(ending_qty),
            },
            "errors": [
                {"rowNumber": err.row_number, "code": err.code, "message": err.message}
                for err in errors
            ],
            "items": preview_items,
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
