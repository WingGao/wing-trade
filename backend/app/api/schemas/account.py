from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import ConfigDict, Field, field_validator, model_validator

from .common import APIModel

FeeChargeSideLiteral = Literal["BOTH", "BUY", "SELL"]


class AccountCreate(APIModel):
    """创建资金账户请求体，CNY 账户可选配置 A 股佣金与印花税费率。"""

    name: str = Field(min_length=1, max_length=128)
    currency: Literal["CNY", "USD"] = "CNY"
    broker: str | None = Field(default=None, max_length=128)
    commission_rate: Decimal = Field(default=Decimal("0"), ge=Decimal("0"), lt=Decimal("1"))
    commission_min: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    commission_side: FeeChargeSideLiteral = "BOTH"
    stamp_duty_rate: Decimal = Field(default=Decimal("0"), ge=Decimal("0"), lt=Decimal("1"))
    stamp_duty_side: FeeChargeSideLiteral = "SELL"

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        """去除账户名称首尾空白并校验非空。"""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("账户名称不能为空")
        return cleaned

    @field_validator("broker")
    @classmethod
    def _normalize_broker(cls, value: str | None) -> str | None:
        """去除券商名称首尾空白，空串归一化为 None。"""
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class AccountUpdate(APIModel):
    """编辑资金账户请求体，支持更新名称、券商及 CNY 账户费率配置。"""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=128)
    broker: str | None = Field(default=None, max_length=128)
    commission_rate: Decimal | None = Field(default=None, ge=Decimal("0"), lt=Decimal("1"))
    commission_min: Decimal | None = Field(default=None, ge=Decimal("0"))
    commission_side: FeeChargeSideLiteral | None = None
    stamp_duty_rate: Decimal | None = Field(default=None, ge=Decimal("0"), lt=Decimal("1"))
    stamp_duty_side: FeeChargeSideLiteral | None = None

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str | None) -> str | None:
        """校验显式传入的账户名称非空。"""
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("账户名称不能为空")
        return cleaned

    @field_validator("broker")
    @classmethod
    def _normalize_broker(cls, value: str | None) -> str | None:
        """规范化可选券商名称，空串转为 None。"""
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None

    @model_validator(mode="after")
    def _reject_null_non_nullable_fields(self) -> AccountUpdate:
        """拒绝将不可空字段显式置为 null。"""
        non_nullable = (
            "name",
            "commission_rate",
            "commission_min",
            "commission_side",
            "stamp_duty_rate",
            "stamp_duty_side",
        )
        for field_name in non_nullable:
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"{field_name} 不能为空")
        return self


class AccountRead(APIModel):
    """资金账户响应结构，包含账户基础信息及 A 股默认费率配置。"""

    id: str
    name: str
    currency: str
    broker: str | None = None
    commission_rate: Decimal = Decimal("0")
    commission_min: Decimal = Decimal("0")
    commission_side: FeeChargeSideLiteral = "BOTH"
    stamp_duty_rate: Decimal = Decimal("0")
    stamp_duty_side: FeeChargeSideLiteral = "SELL"
