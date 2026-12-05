"""Registra la procedencia histórica y la selección de la landing."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0011_adopt_historical_posts"
down_revision = "0010_add_media_library"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("documents", sa.Column("historical_source_sha256", sa.String(64)))
    op.add_column("documents", sa.Column("featured_article_ids", postgresql.JSONB(none_as_null=True)))


def downgrade():
    op.drop_column("documents", "featured_article_ids")
    op.drop_column("documents", "historical_source_sha256")
