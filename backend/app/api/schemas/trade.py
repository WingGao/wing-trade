from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import ConfigDict, Field, model_validator

from app.domain.enums import MatchingMethod, TradeSide

from .common import APIModel, AwareDateTime


class FeeFields(APIModel):
    commission: Decimal = Decimal("0")
    stamp_duty: Decimal = Decimal("0")
    transfer_fee: Decimal = Decimal("0")
    other_fee: Decimal = Decimal("0")


class BuyTradeRequest(FeeFields):
    fees: FeeFields | None = None
    account_id: str | None = None
    security_id: str
    strategy_id: str | None = None
    executed_at: AwareDateTime
    qty: Decimal
    price: Decimal
    client_request_id: str | None = None
    source: str = "MANUAL"
    external_trade_id: str | None = None
    import_batch_id: str | None = None
    memo: str | None = None
    strategy_row_id: str | None = None


class MatchRequestRead(APIModel):
    lot_id: str
    matched_qty: Decimal | None = None
    qty: Decimal | None = None


class SellPreviewRequest(BuyTradeRequest):
    matches: list[MatchRequestRead] | None = None
    matching_method: MatchingMethod | None = None


class SellTradeRequest(SellPreviewRequest):
    strategy_row_ids: list[str] | None = None


class VoidTradeRequest(APIModel):
    reason: str | None = None


class TradeImportRowInput(APIModel):
    """个股 CSV 交易导入的单行结构化输入。"""

    model_config = ConfigDict(extra="forbid")

    row_number: int = Field(ge=1, strict=True)
    executed_at: AwareDateTime
    side: TradeSide
    price: Decimal = Field(gt=0, allow_inf_nan=False)
    qty: Decimal = Field(gt=0, allow_inf_nan=False)
    commission: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    stamp_duty: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    transfer_fee: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    other_fee: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    memo: str | None = Field(default=None, max_length=500)


class TradeImportRequest(APIModel):
    """个股交易 CSV 批量导入的预览与提交请求体。"""

    model_config = ConfigDict(extra="forbid")

    account_id: str | None = None
    strategy_id: str | None = None
    matching_method: MatchingMethod = MatchingMethod.LOWEST_PRICE
    rows: list[TradeImportRowInput] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def validate_matching_method(self) -> TradeImportRequest:
        """限制批量导入仅使用最低优先或最高优先匹配策略。"""
        if self.matching_method not in {
            MatchingMethod.LOWEST_PRICE,
            MatchingMethod.HIGHEST_PRICE,
        }:
            raise ValueError(
                "导入匹配策略仅支持 LOWEST_PRICE（最低优先）或 HIGHEST_PRICE（最高优先）"
            )
        return self


class AccountTradeImportRowInput(TradeImportRowInput):
    """账户级（跨多标的）CSV 交易导入的单行结构化输入。"""

    model_config = ConfigDict(extra="forbid")

    symbol: str = Field(min_length=1, max_length=64)
    market: str | None = Field(default=None, max_length=16)
    security_name: str | None = Field(default=None, max_length=120)


class AccountTradeImportRequest(APIModel):
    """账户级交易流水 CSV 批量导入的预览与提交请求体。"""

    model_config = ConfigDict(extra="forbid")

    strategy_id: str | None = None
    matching_method: MatchingMethod = MatchingMethod.LOWEST_PRICE
    rows: list[AccountTradeImportRowInput] = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def validate_matching_method(self) -> AccountTradeImportRequest:
        """限制账户级批量导入仅使用最低优先或最高优先匹配策略。"""
        if self.matching_method not in {
            MatchingMethod.LOWEST_PRICE,
            MatchingMethod.HIGHEST_PRICE,
        }:
            raise ValueError(
                "导入匹配策略仅支持 LOWEST_PRICE（最低优先）或 HIGHEST_PRICE（最高优先）"
            )
        return self


class TradeUpdateRequest(APIModel):
    """仅接收可更正的成交字段，省略与显式空值具有不同语义。"""

    model_config = ConfigDict(extra="forbid")

    revision: int = Field(ge=1, strict=True)
    executed_at: AwareDateTime | None = None
    qty: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    price: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    commission: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    stamp_duty: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    transfer_fee: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    other_fee: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    memo: str | None = None
    reason: str | None = None
    matches: list[MatchRequestRead] | None = None

    @model_validator(mode="after")
    def reject_null_accounting_fields(self) -> TradeUpdateRequest:
        """账务字段不能清空；备注可用 null 清空，未传字段保持原值。"""
        for name in self.model_fields_set - {"memo", "reason"}:
            if getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class TradeRead(APIModel):
    id: str
    account_id: str
    security_id: str
    market: str | None = None
    symbol: str | None = None
    name: str | None = None
    security_type: str | None = None
    strategy_id: str
    cycle_id: str | None = None
    side: str
    executed_at: datetime
    qty: Decimal
    price: Decimal
    gross_amount: Decimal
    commission: Decimal
    stamp_duty: Decimal
    transfer_fee: Decimal
    other_fee: Decimal
    fees_total: Decimal
    source: str
    external_trade_id: str | None = None
    import_batch_id: str | None = None
    memo: str | None = None
    status: str
    client_request_id: str | None = None
    revision: int
    created_at: datetime

