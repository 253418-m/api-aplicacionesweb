"""Añade identidad de proyecto a Documents y clasifica los POST históricos."""

from alembic import op
import sqlalchemy as sa


revision = "0004_add_document_site_key"
down_revision = "0003_simplify_documents"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("site_key", sa.String(), nullable=True))
    # Los POST operativos de 0003 se gestionaban únicamente en el blog.
    op.execute("UPDATE documents SET site_key = 'personal-blog' WHERE content_type = 'POST'")
    op.create_check_constraint(
        op.f("ck_documents_site_key_content_type"),
        "documents",
        "site_key IS NULL OR "
        "(site_key = 'personal-landing' AND content_type IN ('LANDING')) OR "
        "(site_key = 'personal-blog' AND content_type IN ('POST')) OR "
        "(site_key = 'cms-product' AND content_type IN ('LANDING'))",
    )
    op.create_index("ix_documents_site_key", "documents", ["site_key"])


def downgrade() -> None:
    # Una asignación de LANDING no se puede recuperar del esquema anterior.
    op.execute("LOCK TABLE documents IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM documents
                WHERE site_key IS NOT NULL AND site_key <> 'personal-blog'
            ) THEN
                RAISE EXCEPTION 'El downgrade perdería asignaciones de proyectos.';
            END IF;
        END $$;
    """)
    op.drop_index("ix_documents_site_key", table_name="documents")
    op.drop_constraint(op.f("ck_documents_site_key_content_type"), "documents", type_="check")
    op.drop_column("documents", "site_key")
