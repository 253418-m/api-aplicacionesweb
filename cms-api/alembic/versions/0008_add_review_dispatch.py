"""Añade despacho durable a los encargos de revisión existentes."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0008_add_review_dispatch"
down_revision = "0007_add_template_retirement"
branch_labels = None
depends_on = None

_TABLE = "review_requests"
_INDEX = "ix_review_requests_dispatch_due"
_CHECKS = {
    "dispatch_status": "dispatch_status IN ('pending', 'delivered', 'failed', 'cancelled', 'obsolete')",
    "dispatch_lease": "(lease_token IS NULL) = (lease_until IS NULL)",
    "dispatch_report": "(pending_report IS NULL) = (callback_key IS NULL)",
    "dispatch_attempts": "analysis_attempts >= 0 AND delivery_attempts >= 0",
}


def upgrade() -> None:
    with op.batch_alter_table(_TABLE) as batch:
        batch.add_column(sa.Column("dispatch_status", sa.String(16), nullable=False, server_default="pending"))
        batch.add_column(sa.Column("analysis_attempts", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("delivery_attempts", sa.Integer(), nullable=False, server_default="0"))
        batch.add_column(sa.Column("next_attempt_at", sa.DateTime(timezone=True)))
        batch.add_column(sa.Column("lease_token", postgresql.UUID(as_uuid=True)))
        batch.add_column(sa.Column("lease_until", sa.DateTime(timezone=True)))
        batch.add_column(sa.Column("pending_report", postgresql.JSONB()))
        batch.add_column(sa.Column("callback_key", sa.String(128)))
        batch.add_column(sa.Column("dispatch_error", sa.String(80)))
        for name, rule in _CHECKS.items():
            batch.create_check_constraint(op.f(f"ck_review_requests_{name}"), rule)
    op.create_index(_INDEX, _TABLE, [sa.text("coalesce(next_attempt_at, requested_at)"), "request_id"],
                    postgresql_where=sa.text("dispatch_status = 'pending' AND "
                                             "(completed_at IS NULL OR pending_report IS NOT NULL OR analysis_attempts > 0)"))


def downgrade() -> None:
    op.execute("LOCK TABLE review_requests IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM review_requests WHERE analysis_attempts <> 0 OR delivery_attempts <> 0
                       OR dispatch_status <> 'pending' OR pending_report IS NOT NULL) THEN
                RAISE EXCEPTION 'El downgrade perdería información durable del despacho.';
            END IF;
        END $$;
    """)
    op.drop_index(_INDEX, table_name=_TABLE)
    with op.batch_alter_table(_TABLE) as batch:
        for name in _CHECKS:
            batch.drop_constraint(op.f(f"ck_review_requests_{name}"), type_="check")
        for name in ("dispatch_status", "analysis_attempts", "delivery_attempts", "next_attempt_at",
                     "lease_token", "lease_until", "pending_report", "callback_key", "dispatch_error"):
            batch.drop_column(name)
