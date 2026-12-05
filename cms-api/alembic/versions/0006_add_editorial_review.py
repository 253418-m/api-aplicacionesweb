"""Vincula dictámenes nuevos a encargos verificables y guarda recibos de revisión."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0006_add_editorial_review"
down_revision = "0005_backfill_canvas_blocks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "review_requests",
        sa.Column("request_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("document_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("editorial_version", sa.String(64), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("requested_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("invalidated_at", sa.DateTime(timezone=True)),
        sa.PrimaryKeyConstraint("request_id", name="pk_review_requests"),
        sa.ForeignKeyConstraint(
            ["document_id"], ["documents.document_id"],
            name="fk_review_requests_document_id_documents", ondelete="CASCADE",
        ),
        sa.UniqueConstraint("request_id", "document_id", name="uq_review_requests_request_document"),
    )
    op.create_index("ix_review_requests_document_id", "review_requests", ["document_id"])
    op.create_index("uq_review_requests_active_document", "review_requests", ["document_id"], unique=True,
                    postgresql_where=sa.text("invalidated_at IS NULL"))
    op.create_table(
        "review_idempotency",
        sa.Column("scope_hash", sa.String(64), nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("response", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("scope_hash", name="pk_review_idempotency"),
    )
    op.add_column("review_reports", sa.Column("request_id", postgresql.UUID(as_uuid=True)))
    op.create_unique_constraint("uq_review_reports_request_id", "review_reports", ["request_id"])
    op.create_foreign_key(
        "fk_review_reports_request_document", "review_reports", "review_requests",
        ["request_id", "document_id"], ["request_id", "document_id"], ondelete="CASCADE",
    )


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM review_requests) OR EXISTS (SELECT 1 FROM review_idempotency) THEN
                RAISE EXCEPTION 'El downgrade perdería solicitudes, correlaciones o recibos de revisión.';
            END IF;
        END $$;
    """)
    op.drop_constraint("fk_review_reports_request_document", "review_reports", type_="foreignkey")
    op.drop_constraint("uq_review_reports_request_id", "review_reports", type_="unique")
    op.drop_column("review_reports", "request_id")
    op.drop_table("review_idempotency")
    op.drop_table("review_requests")
