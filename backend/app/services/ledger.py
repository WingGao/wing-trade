from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, selectinload

from app.domain.enums import MatchingMethod, TradeSide, TradeSource, TradeStatus
from app.domain.exceptions import (
    FutureLotError,
    InsufficientLotQtyError,
    InvalidQuantityError,
    LotHasActiveMatchesError,
    LotOwnershipError,
    MatchQuantityMismatchError,
    TradeNotEditableError,
    TradeNotFoundError,
    TradeRevisionConflictError,
    ValidationError,
)
from app.domain.models import Fees, MatchRequest
from app.domain.precision import ensure_decimal, round_amount, round_qty
from app.domain.time import assume_utc
from app.models.ledger import AuditEvent, Lot, Trade, TradeMatch
from app.services.accounting import AccountingService
from app.services.cycle import CycleService
from app.services.matching import MatchingService
from app.services.position_refresh import PositionRefreshService


class TradeLedgerService:
    """Transactional ledger operations.

    Methods flush by default and can commit when used as a standalone service.
    Callers composing a larger transaction can pass ``commit=False`` and own
    the surrounding transaction themselves.
    """

    def __init__(self, session: Session, *, actor: str | None = None) -> None:
        self.session = session
        self.actor = actor

    @staticmethod
    def _fees(fees: Fees | None, values: dict[str, object]) -> Fees:
        """将兼容调用的费用参数显式校验为精确十进制。"""
        if fees is not None:
            return fees
        return Fees(
            commission=ensure_decimal(values.get("commission", Decimal("0"))),
            stamp_duty=ensure_decimal(values.get("stamp_duty", Decimal("0"))),
            transfer_fee=ensure_decimal(values.get("transfer_fee", Decimal("0"))),
            other_fee=ensure_decimal(values.get("other_fee", Decimal("0"))),
        )

    def _finish(self, *, commit: bool) -> None:
        self.session.flush()
        if commit:
            self.session.commit()

    def _check_duplicate(self, account_id: str, client_request_id: str | None) -> Trade | None:
        if not client_request_id:
            return None
        return self.session.scalar(
            select(Trade).where(
                Trade.account_id == account_id,
                Trade.client_request_id == client_request_id,
            )
        )

    def _audit(
        self,
        entity_type: str,
        entity_id: str,
        action: str,
        *,
        before: object | None = None,
        after: object | None = None,
        reason: str | None = None,
    ) -> None:
        def encode(value: object | None) -> str | None:
            if value is None:
                return None
            if isinstance(value, dict):
                return json.dumps(value, default=str, sort_keys=True)
            return json.dumps({"value": str(value)}, sort_keys=True)

        self.session.add(
            AuditEvent(
                entity_type=entity_type,
                entity_id=entity_id,
                action=action,
                before_json=encode(before),
                after_json=encode(after),
                actor=self.actor,
                reason=reason,
            )
        )

    @staticmethod
    def _lot_snapshot(lot: Lot) -> dict[str, str | None]:
        return {
            "id": lot.id,
            "cycle_id": lot.cycle_id,
            "status": lot.status,
            "remaining_qty": str(lot.remaining_qty),
            "remaining_cost": str(lot.remaining_cost),
        }

    @staticmethod
    def _cycle_snapshot(cycle: object) -> dict[str, str | None]:
        closed_at = getattr(cycle, "closed_at", None)
        return {
            "id": getattr(cycle, "id", None),
            "status": getattr(cycle, "status", None),
            "closed_at": closed_at.isoformat() if closed_at is not None else None,
        }

    def _audit_change(
        self,
        entity_type: str,
        entity_id: str,
        action: str,
        before: dict[str, str | None] | None,
        after: dict[str, str | None],
    ) -> None:
        """只在快照变化时追加实体审计，兼容首次创建时没有旧快照。"""
        if before != after:
            self._audit(entity_type, entity_id, action, before=before, after=after)

    def buy(
        self,
        *,
        account_id: str,
        security_id: str,
        strategy_id: str,
        executed_at: datetime,
        qty: object,
        price: object,
        fees: Fees | None = None,
        client_request_id: str | None = None,
        source: TradeSource | str = TradeSource.MANUAL,
        external_trade_id: str | None = None,
        import_batch_id: str | None = None,
        memo: str | None = None,
        commit: bool = True,
        **fee_values: object,
    ) -> Trade:
        duplicate = self._check_duplicate(account_id, client_request_id)
        if duplicate is not None:
            return duplicate
        executed_at = assume_utc(executed_at)
        actual_fees = self._fees(fees, fee_values)
        calculation = AccountingService.calculate_buy(qty, price, actual_fees)
        existing_cycle = CycleService.get_open_cycle(
            self.session, account_id, security_id, strategy_id
        )
        cycle = CycleService.get_or_create_open_cycle(
            self.session, account_id, security_id, strategy_id, executed_at
        )
        cycle_created = existing_cycle is None
        trade = Trade(
            account_id=account_id,
            security_id=security_id,
            strategy_id=strategy_id,
            cycle_id=cycle.id,
            side=TradeSide.BUY.value,
            executed_at=executed_at,
            qty=calculation.qty,
            price=calculation.price,
            gross_amount=calculation.gross,
            commission=actual_fees.commission,
            stamp_duty=actual_fees.stamp_duty,
            transfer_fee=actual_fees.transfer_fee,
            other_fee=actual_fees.other_fee,
            fees_total=actual_fees.total,
            source=str(source),
            external_trade_id=external_trade_id,
            import_batch_id=import_batch_id,
            memo=memo,
            status=TradeStatus.ACTIVE.value,
            client_request_id=client_request_id,
            revision=1,
        )
        self.session.add(trade)
        self.session.flush()
        lot = Lot(
            buy_trade_id=trade.id,
            account_id=account_id,
            security_id=security_id,
            strategy_id=strategy_id,
            cycle_id=cycle.id,
            original_qty=calculation.qty,
            original_cost=calculation.cash_out,
            remaining_qty=calculation.qty,
            remaining_cost=calculation.cash_out,
            unit_cost=calculation.unit_cost,
            executed_at=executed_at,
            status="OPEN",
        )
        self.session.add(lot)
        self.session.flush()
        self._audit("LOT", lot.id, "LOT_CREATED", after=self._lot_snapshot(lot))
        if cycle_created:
            self._audit("CYCLE", cycle.id, "CYCLE_CREATED", after=self._cycle_snapshot(cycle))
        self._audit("TRADE", trade.id, "BUY_RECORDED", after={"qty": calculation.qty, "cash_out": calculation.cash_out})
        self._finish(commit=commit)
        return trade

    record_buy = buy

    def sell(
        self,
        *,
        account_id: str,
        security_id: str,
        strategy_id: str,
        executed_at: datetime,
        qty: object,
        price: object,
        matches: Iterable[MatchRequest | dict[str, object] | tuple[str, object]] | None = None,
        matching_method: MatchingMethod = MatchingMethod.FIFO,
        fees: Fees | None = None,
        client_request_id: str | None = None,
        source: TradeSource | str = TradeSource.MANUAL,
        external_trade_id: str | None = None,
        import_batch_id: str | None = None,
        memo: str | None = None,
        commit: bool = True,
        **fee_values: object,
    ) -> Trade:
        """按明确批次或指定自动策略记录卖出并更新批次与周期。"""
        duplicate = self._check_duplicate(account_id, client_request_id)
        if duplicate is not None:
            return duplicate
        executed_at = assume_utc(executed_at)
        actual_fees = self._fees(fees, fee_values)
        calculation = AccountingService.calculate_sell(qty, price, actual_fees)
        cycle = CycleService.get_open_cycle(self.session, account_id, security_id, strategy_id)
        if cycle is None:
            raise ValidationError("cannot sell without an open cycle")
        lots = list(
            self.session.scalars(
                select(Lot)
                .options(selectinload(Lot.buy_trade))
                .where(
                    Lot.cycle_id == cycle.id,
                    Lot.status == "OPEN",
                )
                .with_for_update()
            )
        )
        # ExactDecimal is stored as fixed-scale text on SQLite. Filter the
        # loaded Decimal values in Python instead of relying on SQL text
        # comparison semantics for the remaining quantity.
        lots = [lot for lot in lots if lot.remaining_qty > 0]
        lots_by_id = {lot.id: lot for lot in lots}
        lot_before = {lot.id: self._lot_snapshot(lot) for lot in lots}
        cycle_before = self._cycle_snapshot(cycle)
        if matches is None:
            method = MatchingMethod(matching_method)
            requests = MatchingService.auto_preview(
                lots,
                calculation.qty,
                method=method,
                sell_executed_at=executed_at,
                account_id=account_id,
                security_id=security_id,
                strategy_id=strategy_id,
            )
        else:
            requests = MatchingService.normalize_requests(matches)
            method = MatchingMethod.MANUAL
        allocations = MatchingService.allocate(
            lots_by_id,
            requests,
            sell_qty=calculation.qty,
            sell_cash_in=calculation.cash_in,
            method=method,
            account_id=account_id,
            security_id=security_id,
            strategy_id=strategy_id,
            sell_executed_at=executed_at,
        )
        trade = Trade(
            account_id=account_id,
            security_id=security_id,
            strategy_id=strategy_id,
            cycle_id=cycle.id,
            side=TradeSide.SELL.value,
            executed_at=executed_at,
            qty=calculation.qty,
            price=calculation.price,
            gross_amount=calculation.gross,
            commission=actual_fees.commission,
            stamp_duty=actual_fees.stamp_duty,
            transfer_fee=actual_fees.transfer_fee,
            other_fee=actual_fees.other_fee,
            fees_total=actual_fees.total,
            source=str(source),
            external_trade_id=external_trade_id,
            import_batch_id=import_batch_id,
            memo=memo,
            status=TradeStatus.ACTIVE.value,
            client_request_id=client_request_id,
            revision=1,
        )
        self.session.add(trade)
        self.session.flush()
        for allocation in allocations:
            self.session.add(
                TradeMatch(
                    sell_trade_id=trade.id,
                    lot_id=allocation.lot_id,
                    matched_qty=allocation.matched_qty,
                    allocated_buy_cost=allocation.allocated_buy_cost,
                    allocated_sell_net=allocation.allocated_sell_net,
                    realized_pnl=allocation.realized_pnl,
                    matching_method=allocation.method.value,
                )
            )
            lot = lots_by_id[allocation.lot_id]
            self._audit_change(
                "LOT",
                lot.id,
                "LOT_UPDATED",
                lot_before[lot.id],
                self._lot_snapshot(lot),
            )
        self._audit(
            "TRADE", trade.id, "SELL_RECORDED", after={"qty": calculation.qty, "cash_in": calculation.cash_in}
        )
        CycleService.refresh_cycle(self.session, cycle, at=executed_at)
        self._audit_change(
            "CYCLE",
            cycle.id,
            "CYCLE_UPDATED",
            cycle_before,
            self._cycle_snapshot(cycle),
        )
        self._finish(commit=commit)
        return trade

    record_sell = sell

    @staticmethod
    def _trade_edit_snapshot(trade: Trade) -> dict[str, object]:
        """将完整可编辑事实规整为可比较和可审计的快照。"""
        normalized = assume_utc(trade.executed_at)
        return {
            "executed_at": normalized.isoformat(),
            "qty": trade.qty,
            "price": trade.price,
            "commission": trade.commission,
            "stamp_duty": trade.stamp_duty,
            "transfer_fee": trade.transfer_fee,
            "other_fee": trade.other_fee,
            "memo": trade.memo,
            "gross_amount": trade.gross_amount,
            "fees_total": trade.fees_total,
        }

    @staticmethod
    def _matches_snapshot(matches: Iterable[tuple[str, Decimal]]) -> list[dict[str, str]]:
        """将卖出关联批次明细规范化为按 lot_id 排序的可比较快照。"""
        return [
            {"lot_id": lot_id, "matched_qty": str(round_qty(qty))}
            for lot_id, qty in sorted(matches, key=lambda item: item[0])
        ]

    def _validate_edit_matches(
        self,
        trade: Trade,
        requests: Iterable[MatchRequest | dict[str, object] | tuple[str, object]],
        *,
        sell_qty: Decimal,
        sell_executed_at: datetime,
    ) -> tuple[list[MatchRequest], dict[str, Lot]]:
        """校验编辑卖出交易时提交的关联买入批次，确保归属、状态、时间和数量合法。"""
        normalized = MatchingService.normalize_requests(requests)
        if not normalized:
            raise ValidationError("关联买入批次不能为空")
        seen: set[str] = set()
        total = Decimal("0")
        lot_ids: list[str] = []
        for req in normalized:
            if req.lot_id in seen:
                raise MatchQuantityMismatchError("同一买入批次不能重复关联")
            seen.add(req.lot_id)
            if req.matched_qty <= 0:
                raise InvalidQuantityError("关联数量必须大于 0")
            lot_ids.append(req.lot_id)
            total = round_qty(total + req.matched_qty)
        if total != round_qty(sell_qty):
            raise MatchQuantityMismatchError(
                "关联买入批次总数量必须等于卖出数量",
                details={"matched": str(total), "sell": str(round_qty(sell_qty))},
            )
        lots = list(
            self.session.scalars(
                select(Lot)
                .options(selectinload(Lot.buy_trade))
                .where(Lot.id.in_(lot_ids))
            )
        )
        lots_by_id = {lot.id: lot for lot in lots}
        for req in normalized:
            lot = lots_by_id.get(req.lot_id)
            if lot is None:
                raise InsufficientLotQtyError(f"买入批次 {req.lot_id} 不存在")
            if (
                lot.account_id != trade.account_id
                or lot.security_id != trade.security_id
                or lot.strategy_id != trade.strategy_id
            ):
                raise LotOwnershipError("关联的买入批次不属于当前账户、标的或策略")
            if lot.buy_trade is None or lot.buy_trade.status != TradeStatus.ACTIVE.value:
                raise ValidationError("不能关联已撤销的买入批次")
            if assume_utc(lot.executed_at) > sell_executed_at:
                raise FutureLotError("不能关联晚于卖出时间的买入批次")
            if req.matched_qty > round_qty(lot.original_qty):
                raise InsufficientLotQtyError(
                    "关联数量不能超过买入批次原始数量",
                    details={"lot_id": lot.id, "original_qty": str(lot.original_qty)},
                )
        return normalized, lots_by_id

    def edit_trade(
        self,
        trade_id: str,
        *,
        revision: int,
        changes: Mapping[str, object],
        matches: Iterable[MatchRequest | dict[str, object] | tuple[str, object]] | None = None,
        reason: str | None = None,
        commit: bool = True,
    ) -> Trade:
        """原子更正原交易、卖出关联批次及待刷新状态，保留 ID 直至主动重算。"""
        trade = self.session.get(Trade, trade_id)
        if trade is None:
            raise TradeNotFoundError(f"trade {trade_id} was not found")
        if trade.status != TradeStatus.ACTIVE.value:
            raise TradeNotEditableError("已撤销的交易不可编辑")
        if trade.revision != revision:
            raise TradeRevisionConflictError(
                "交易已被修改，请重新加载后编辑", details={"revision": trade.revision}
            )
        if matches is not None and trade.side != TradeSide.SELL.value:
            raise ValidationError("只有卖出交易可以修改关联买入批次")
        editable = {
            "executed_at", "qty", "price", "commission", "stamp_duty",
            "transfer_fee", "other_fee", "memo",
        }
        if set(changes) - editable:
            raise ValidationError("包含不可编辑的交易字段")
        if any(value is None and name != "memo" for name, value in changes.items()):
            raise ValidationError("成交字段不能为空")
        executed_at = changes.get("executed_at", trade.executed_at)
        if not isinstance(executed_at, datetime):
            raise ValidationError("成交时间无效")
        executed_at = assume_utc(executed_at)
        memo = changes.get("memo", trade.memo)
        if memo is not None and not isinstance(memo, str):
            raise ValidationError("备注必须是文本或空值")
        fees = self._fees(None, {
            name: changes.get(name, getattr(trade, name))
            for name in ("commission", "stamp_duty", "transfer_fee", "other_fee")
        })
        calculate = (
            AccountingService.calculate_buy
            if trade.side == TradeSide.BUY.value
            else AccountingService.calculate_sell
        )
        calculation = calculate(
            changes.get("qty", trade.qty), changes.get("price", trade.price), fees
        )
        validated_matches: list[MatchRequest] | None = None
        matched_lots_by_id: dict[str, Lot] = {}
        matches_changed = False
        before_matches = self._matches_snapshot(
            (item.lot_id, item.matched_qty) for item in trade.matches
        )
        after_matches = before_matches
        if matches is not None:
            validated_matches, matched_lots_by_id = self._validate_edit_matches(
                trade,
                matches,
                sell_qty=calculation.qty,
                sell_executed_at=executed_at,
            )
            after_matches = self._matches_snapshot(
                (req.lot_id, req.matched_qty) for req in validated_matches
            )
            matches_changed = after_matches != before_matches
        before = self._trade_edit_snapshot(trade)
        after: dict[str, object] = {
            "executed_at": executed_at.isoformat(),
            "qty": calculation.qty,
            "price": calculation.price,
            "commission": fees.commission,
            "stamp_duty": fees.stamp_duty,
            "transfer_fee": fees.transfer_fee,
            "other_fee": fees.other_fee,
            "memo": memo,
            "gross_amount": calculation.gross,
            "fees_total": fees.total,
        }
        if before == after and not matches_changed:
            return trade
        original_revision = trade.revision
        trade.executed_at = executed_at
        trade.qty = calculation.qty
        trade.price = calculation.price
        trade.gross_amount = calculation.gross
        trade.commission = fees.commission
        trade.stamp_duty = fees.stamp_duty
        trade.transfer_fee = fees.transfer_fee
        trade.other_fee = fees.other_fee
        trade.fees_total = fees.total
        trade.memo = memo
        trade.revision += 1
        if matches_changed and validated_matches is not None:
            # 替换该笔卖出的关联批次明细，待重算时保留新关联并统一刷新所有批次余额。
            self.session.execute(
                delete(TradeMatch).where(TradeMatch.sell_trade_id == trade.id),
                execution_options={"synchronize_session": "fetch"},
            )
            self.session.flush()
            allocated_net = Decimal("0.0000")
            for index, req in enumerate(validated_matches):
                lot = matched_lots_by_id[req.lot_id]
                buy_cost = AccountingService.allocate_buy_cost(
                    round_qty(lot.original_qty),
                    round_amount(lot.original_cost),
                    round_qty(lot.original_qty),
                    req.matched_qty,
                    round_amount(lot.original_cost),
                )
                if index == len(validated_matches) - 1:
                    sell_net = round_amount(calculation.cash_in - allocated_net)
                else:
                    sell_net = AccountingService.allocate_sell_net(
                        calculation.cash_in, calculation.qty, req.matched_qty
                    )
                allocated_net = round_amount(allocated_net + sell_net)
                self.session.add(
                    TradeMatch(
                        sell_trade_id=trade.id,
                        lot_id=req.lot_id,
                        matched_qty=req.matched_qty,
                        allocated_buy_cost=buy_cost,
                        allocated_sell_net=sell_net,
                        realized_pnl=round_amount(sell_net - buy_cost),
                        matching_method=MatchingMethod.MANUAL.value,
                    )
                )
            self.session.flush()
            self.session.expire(trade, ["matches"])
        audit_before: dict[str, object] = {**before, "revision": original_revision}
        audit_after: dict[str, object] = {**after, "revision": trade.revision}
        if matches_changed:
            audit_before["matches"] = before_matches
            audit_after["matches"] = after_matches
        self._audit(
            "TRADE", trade.id, "TRADE_UPDATED",
            before=audit_before,
            after=audit_after,
            reason=reason,
        )
        PositionRefreshService.mark(
            self.session, account_id=trade.account_id,
            security_id=trade.security_id, strategy_id=trade.strategy_id,
        )
        self._finish(commit=commit)
        return trade

    def void_trade(self, trade_id: str, *, reason: str | None = None, commit: bool = True) -> Trade:
        trade = self.session.get(Trade, trade_id)
        if trade is None:
            raise TradeNotFoundError(f"trade {trade_id} was not found")
        if trade.status == TradeStatus.VOIDED.value:
            return trade
        cycle_before = self._cycle_snapshot(trade.cycle) if trade.cycle is not None else None
        if trade.side == TradeSide.BUY.value:
            lot = trade.lot
            if lot is not None and any(
                match.sell_trade is not None and match.sell_trade.status == TradeStatus.ACTIVE.value
                for match in lot.matches
            ):
                raise LotHasActiveMatchesError("cannot void a buy trade with active matches")
            if lot is not None:
                lot_before = self._lot_snapshot(lot)
                lot.status = "CLOSED"
                lot.remaining_qty = Decimal("0.0000")
                lot.remaining_cost = Decimal("0.0000")
                self._audit_change(
                    "LOT", lot.id, "LOT_UPDATED", lot_before, self._lot_snapshot(lot)
                )
        elif trade.side == TradeSide.SELL.value:
            for match in list(trade.matches):
                lot = match.lot
                lot_before = self._lot_snapshot(lot)
                lot.remaining_qty = round_qty(lot.remaining_qty + match.matched_qty)
                lot.remaining_cost = round_amount(lot.remaining_cost + match.allocated_buy_cost)
                lot.status = "OPEN"
                self._audit_change(
                    "LOT", lot.id, "LOT_UPDATED", lot_before, self._lot_snapshot(lot)
                )
        before = {"status": trade.status}
        trade.status = TradeStatus.VOIDED.value
        trade.revision += 1
        if trade.cycle is not None:
            CycleService.refresh_cycle(self.session, trade.cycle, at=datetime.now(timezone.utc))
            self._audit_change(
                "CYCLE",
                trade.cycle.id,
                "CYCLE_UPDATED",
                cycle_before,
                self._cycle_snapshot(trade.cycle),
            )
        self._audit("TRADE", trade.id, "TRADE_VOIDED", before=before, after={"status": trade.status}, reason=reason)
        self._finish(commit=commit)
        return trade

    void = void_trade

