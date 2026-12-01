"""新增策略档位到价推送去重表 strategy_alert_deliveries。"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0010_strategy_alert_deliveries"
down_revision = "0009_security_strategy_rows"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """无损创建 strategy_alert_deliveries 表与唯一去重约束，兼容 SQLite 与 MySQL。"""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "strategy_alert_deliveries" not in existing_tables:
        op.create_table(
            "strategy_alert_deliveries",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column(
                "user_id",
                sa.String(36),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "security_id",
                sa.String(36),
                sa.ForeignKey("securities.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "strategy_row_id",
                sa.String(36),
                sa.ForeignKey("security_strategy_rows.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("alert_side", sa.String(16), nullable=False),
            sa.Column("target_signature", sa.String(128), nullable=False),
            sa.Column("trigger_date", sa.String(10), nullable=False),
            sa.Column("channel_type", sa.String(32), nullable=False),
            sa.Column("triggered_price", sa.String(64), nullable=False),
            sa.Column("target_price", sa.String(64), nullable=False),
            sa.Column(
                "is_estimated",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
            sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint(
                "user_id",
                "strategy_row_id",
                "alert_side",
                "target_signature",
                "trigger_date",
                "channel_type",
                name="uq_strategy_alert_deliveries_dedup",
            ),
        )
        op.create_index(
            "ix_strategy_alert_deliveries_user_date",
            "strategy_alert_deliveries",
            ["user_id", "trigger_date"],
        )


def downgrade() -> None:
    """回退删除 strategy_alert_deliveries 表与索引。"""
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_tables = set(inspector.get_table_names())

    if "strategy_alert_deliveries" in existing_tables:
        op.drop_index(
            "ix_strategy_alert_deliveries_user_date",
            table_name="strategy_alert_deliveries",
        )
        op.drop_table("strategy_alert_deliveries")
