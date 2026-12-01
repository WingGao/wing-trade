from __future__ import annotations

from enum import Enum


class _ValueEnum(str, Enum):
    def __str__(self) -> str:
        return self.value


class TradeSide(_ValueEnum):
    BUY = "BUY"
    SELL = "SELL"


class TradeStatus(_ValueEnum):
    ACTIVE = "ACTIVE"
    VOIDED = "VOIDED"


class TradeSource(_ValueEnum):
    MANUAL = "MANUAL"
    IMPORT = "IMPORT"


class LotStatus(_ValueEnum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"


class CycleStatus(_ValueEnum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"


class TargetStatus(_ValueEnum):
    ACTIVE = "ACTIVE"
    TRIGGERED = "TRIGGERED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    CONFLICT = "CONFLICT"


class CalcBasis(_ValueEnum):
    GROSS = "GROSS"
    NET = "NET"


class MatchingMethod(_ValueEnum):
    """卖出批次匹配策略枚举。"""

    FIFO = "FIFO"
    LIFO = "LIFO"
    EQUAL = "EQUAL"
    LOWEST_PRICE = "LOWEST_PRICE"
    HIGHEST_PRICE = "HIGHEST_PRICE"
    MANUAL = "MANUAL"


class UserRole(_ValueEnum):
    """用户角色：管理员或普通用户。"""

    ADMIN = "ADMIN"
    USER = "USER"


class UserStatus(_ValueEnum):
    """用户生命周期状态：待激活、正常或已禁用。"""

    INVITED = "INVITED"
    ACTIVE = "ACTIVE"
    DISABLED = "DISABLED"


class StrategyRowStatus(_ValueEnum):
    """个股策略表档位执行状态：待执行、已买入或已完成。"""

    PENDING = "PENDING"
    BOUGHT = "BOUGHT"
    COMPLETED = "COMPLETED"


class FeeChargeSide(_ValueEnum):
    """交易费用收取方向：双向、仅买入或仅卖出。"""

    BOTH = "BOTH"
    BUY = "BUY"
    SELL = "SELL"



