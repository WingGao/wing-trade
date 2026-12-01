"""为 accounts 表新增 A 股佣金与印花税费率配置列。"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0011_account_fee_rates"
down_revision = "0010_strategy_alert_deliveries"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """无损为 accounts 表增量添加佣金与印花税费率配置列，存量账户默认 0。"""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_columns = {column["name"] for column in inspector.get_columns("accounts")}

    if "commission_rate" not in existing_columns:
        op.add_column(
            "accounts",
            sa.Column(
                "commission_rate",
                sa.Numeric(20, 6),
                nullable=False,
                server_default="0.000000",
            ),
        )
    if "commission_min" not in existing_columns:
        op.add_column(
            "accounts",
            sa.Column(
                "commission_min",
                sa.Numeric(20, 4),
                nullable=False,
                server_default="0.0000",
            ),
        )
    if "commission_side" not in existing_columns:
        op.add_column(
            "accounts",
            sa.Column(
                "commission_side",
                sa.String(8),
                nullable=False,
                server_default="BOTH",
            ),
        )
    if "stamp_duty_rate" not in existing_columns:
        op.add_column(
            "accounts",
            sa.Column(
                "stamp_duty_rate",
                sa.Numeric(20, 6),
                nullable=False,
                server_default="0.000000",
            ),
        )
    if "stamp_duty_side" not in existing_columns:
        op.add_column(
            "accounts",
            sa.Column(
                "stamp_duty_side",
                sa.String(8),
                nullable=False,
                server_default="SELL",
            ),
        )


def downgrade() -> None:
    """回退移除 accounts 表上的佣金与印花税费率配置列。"""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_columns = {column["name"] for column in inspector.get_columns("accounts")}
    columns_to_drop = [
        name
        for name in (
            "stamp_duty_side",
            "stamp_duty_rate",
            "commission_side",
            "commission_min",
            "commission_rate",
        )
        if name in existing_columns
    ]
    if not columns_to_drop:
        return
    with op.batch_alter_table("accounts") as batch_op:
        for column_name in columns_to_drop:
            batch_op.drop_column(column_name)
