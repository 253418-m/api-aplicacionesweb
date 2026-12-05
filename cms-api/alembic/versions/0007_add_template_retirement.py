"""Registra retiros y protege la unicidad de la predeterminada activa."""

from alembic import op
import sqlalchemy as sa


revision = "0007_add_template_retirement"
down_revision = "0006_add_editorial_review"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("templates", sa.Column("retired_at", sa.DateTime(timezone=True)))
    # Conserva una default válida; si el catálogo legado es inconsistente,
    # prefiere una default existente y desempata por la creación más reciente.
    op.execute("""
        WITH preferred AS (
            SELECT template_id FROM templates
            ORDER BY is_default DESC, created_at DESC, template_id DESC LIMIT 1
        )
        UPDATE templates AS t
        SET is_default = (t.template_id = preferred.template_id)
        FROM preferred
        WHERE t.is_default IS DISTINCT FROM (t.template_id = preferred.template_id)
    """)
    op.create_check_constraint(
        op.f("ck_templates_retired_not_default"), "templates", "retired_at IS NULL OR NOT is_default",
    )
    op.create_index(
        "uq_templates_active_default", "templates", ["is_default"], unique=True,
        postgresql_where=sa.text("is_default AND retired_at IS NULL"),
    )


def downgrade() -> None:
    op.execute("LOCK TABLE templates IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM templates WHERE retired_at IS NOT NULL) THEN
                RAISE EXCEPTION 'El downgrade reactivaría plantillas retiradas.';
            END IF;
        END $$;
    """)
    op.drop_index("uq_templates_active_default", table_name="templates")
    op.drop_constraint(op.f("ck_templates_retired_not_default"), "templates", type_="check")
    op.drop_column("templates", "retired_at")
