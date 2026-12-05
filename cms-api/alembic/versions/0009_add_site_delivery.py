"""Añade el outbox editorial y el cursor del destino Quarto compartido."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0009_add_site_delivery"
down_revision = "0008_add_review_dispatch"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "delivery_destinations",
        sa.Column("deployment_key", sa.String(40), primary_key=True),
        sa.Column("desired_revision", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("public_revision", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("public_operation_id", sa.Uuid()),
        sa.Column("binding", sa.String(64)),
        sa.Column("reserved_routes", postgresql.JSONB()),
        sa.Column("asset_digests", postgresql.JSONB()),
        sa.CheckConstraint("desired_revision >= public_revision AND public_revision >= 0", name="revisions"),
        sa.CheckConstraint("(public_revision = 0) = (public_operation_id IS NULL)", name="public_pointer"),
        sa.CheckConstraint("(binding IS NULL) = (reserved_routes IS NULL) AND "
                           "(binding IS NULL) = (asset_digests IS NULL)", name="binding"),
    )
    op.execute("INSERT INTO delivery_destinations (deployment_key) VALUES ('shared-quarto')")
    op.create_table(
        "delivery_operations",
        sa.Column("operation_id", sa.Uuid(), primary_key=True),
        sa.Column("document_id", sa.Uuid(), sa.ForeignKey("documents.document_id", ondelete="RESTRICT"), nullable=False),
        sa.Column("deployment_key", sa.String(40), sa.ForeignKey("delivery_destinations.deployment_key"), nullable=False),
        sa.Column("manifest_revision", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(12), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("delivery_state", sa.String(12), nullable=False),
        sa.Column("build_id", sa.Uuid()),
        sa.Column("build_state", sa.String(12)),
        sa.Column("artifact_sha256", sa.String(64)),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("lease_token", sa.Uuid()),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("error_code", sa.String(80)),
        sa.UniqueConstraint("deployment_key", "manifest_revision"),
        sa.CheckConstraint("manifest_revision > 0 AND attempts >= 0", name="revision_attempts"),
        sa.CheckConstraint("action IN ('publish', 'withdraw')", name="action"),
        sa.CheckConstraint("delivery_state IN ('PENDING', 'LIVE', 'WITHDRAWN', 'FAILED', 'SUPERSEDED')", name="state"),
        sa.CheckConstraint("(lease_token IS NULL) = (lease_until IS NULL)", name="lease"),
        sa.CheckConstraint("delivery_state = 'PENDING' OR lease_token IS NULL", name="terminal"),
        sa.CheckConstraint("artifact_sha256 IS NULL OR build_id IS NOT NULL", name="artifact"),
    )
    op.create_index("ix_delivery_operations_document_id", "delivery_operations", ["document_id"])


def downgrade() -> None:
    op.execute("LOCK TABLE delivery_destinations, delivery_operations IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM delivery_operations) THEN
                RAISE EXCEPTION 'El downgrade perdería operaciones de entrega.';
            END IF;
        END $$;
    """)
    op.drop_table("delivery_operations")
    op.drop_table("delivery_destinations")
