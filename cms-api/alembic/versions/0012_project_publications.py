"""Añade proyectos editoriales y destacados del portafolio."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0012_project_publications"
down_revision = "0011_adopt_historical_posts"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("documents", sa.Column("project_details", JSONB(none_as_null=True)))
    op.add_column("documents", sa.Column("featured_project_ids", JSONB(none_as_null=True)))


def downgrade():
    op.drop_column("documents", "featured_project_ids")
    op.drop_column("documents", "project_details")
