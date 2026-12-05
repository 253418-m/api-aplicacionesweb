"""Biblioteca multimedia y portadas de artículos."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0010_add_media_library"
down_revision = "0009_add_site_delivery"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "media_assets",
        sa.Column("media_id", sa.Uuid(), primary_key=True),
        sa.Column("site_key", sa.String(32), nullable=False),
        sa.Column("name", sa.String(180), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("width", sa.Integer(), nullable=False),
        sa.Column("height", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retired_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("width > 0 AND height > 0 AND size > 0", name="media_positive_size"),
    )
    op.create_index("ix_media_assets_site_key", "media_assets", ["site_key"])
    op.create_table(
        "media_references",
        sa.Column("media_id", sa.Uuid(), sa.ForeignKey("media_assets.media_id", ondelete="RESTRICT"), primary_key=True),
        sa.Column("document_id", sa.Uuid(), sa.ForeignKey("documents.document_id", ondelete="RESTRICT"), primary_key=True),
    )
    op.add_column("documents", sa.Column("cover", postgresql.JSONB(none_as_null=True), nullable=True))


def downgrade():
    op.drop_column("documents", "cover")
    op.drop_table("media_references")
    op.drop_table("media_assets")
