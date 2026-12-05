"""Copia Markdown histórico a canvas_blocks cuando el documento aún no tiene lienzo."""

import logging

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from uuid6 import uuid7


revision = "0005_backfill_canvas_blocks"
down_revision = "0004_add_document_site_key"
branch_labels = None
depends_on = None
logger = logging.getLogger("alembic.runtime.migration")


def upgrade() -> None:
    if op.get_context().as_sql:
        raise RuntimeError("0005 requiere una conexión para identificar documentos sin bloques y generar UUIDv7.")
    connection = op.get_bind()
    connection.execute(sa.text("LOCK TABLE documents, canvas_blocks IN SHARE ROW EXCLUSIVE MODE"))
    blocks = sa.table(
        "canvas_blocks", sa.column("block_id", sa.Uuid()), sa.column("document_id", sa.Uuid()),
        sa.column("block_type", sa.String()), sa.column("order_index", sa.Integer()),
        sa.column("content_payload", JSONB()),
    )
    existing, mixed, non_positive = connection.execute(sa.text("""
        SELECT count(DISTINCT b.document_id),
               count(DISTINCT b.document_id) FILTER (WHERE d.content <> ''),
               count(*) FILTER (WHERE b.order_index <= 0)
        FROM canvas_blocks b JOIN documents d ON d.document_id = b.document_id
    """)).one()
    logger.info("Lienzos conservados=%s, con Markdown previo=%s, bloques de orden no positivo=%s",
                existing, mixed, non_positive)
    with connection.execute(sa.text("""
        SELECT d.document_id, d.content FROM documents d
        WHERE d.content <> ''
          AND NOT EXISTS (SELECT 1 FROM canvas_blocks b WHERE b.document_id = d.document_id)
    """).execution_options(yield_per=500)) as rows:
        for batch in rows.mappings().partitions(500):
            connection.execute(blocks.insert(), [
                {"block_id": uuid7(), "document_id": row["document_id"], "block_type": "MARKDOWN_LEGACY",
                 "order_index": 1, "content_payload": {"markdown": row["content"]}}
                for row in batch
            ])


def downgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM canvas_blocks) THEN
                RAISE EXCEPTION 'El downgrade deja sin soporte a los lienzos persistidos.';
            END IF;
        END $$;
    """)
