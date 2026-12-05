"""Backfill y reversión de 0003 exclusivamente sobre Documents temporales."""

import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from uuid6 import uuid7

from tests.test_templates import TemplateHTTPTestCase


class DocumentMigrationTests(TemplateHTTPTestCase):
    def setUp(self):
        super().setUp()
        path = Path(__file__).resolve().parents[1] / "alembic/versions/0003_simplify_documents.py"
        spec = importlib.util.spec_from_file_location("document_migration_fixture", path)
        self.migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.migration)

    def apply(self, operation):
        with Operations.context(MigrationContext.configure(self.connection)):
            operation()

    def test_backfill_preserves_historical_document(self):
        template = self.seed()
        self.add_document(template)
        self.connection.execute(text("ALTER TABLE pg_temp.documents DROP COLUMN content, DROP COLUMN created_at"))
        before = self.connection.execute(text("SELECT * FROM pg_temp.documents")).mappings().one()
        self.apply(self.migration.upgrade)
        after = dict(self.connection.execute(text("SELECT * FROM pg_temp.documents")).mappings().one())
        self.assertEqual(after.pop("content"), "")
        self.assertEqual(after.pop("created_at"), before["updated_at"])
        self.assertEqual(after, dict(before))

    def test_downgrade_refuses_to_discard_existing_documents(self):
        self.add_document(self.seed())
        before = self.connection.execute(text("SELECT * FROM pg_temp.documents")).mappings().all()
        with self.assertRaises(DBAPIError):
            with self.connection.begin_nested():
                self.apply(self.migration.downgrade)
        self.assertEqual(self.connection.execute(text("SELECT * FROM pg_temp.documents")).mappings().all(), before)

    def test_empty_downgrade_upgrade_preserves_template_and_foreign_key(self):
        self.seed()
        before = self.rows()
        self.apply(self.migration.downgrade)
        self.apply(self.migration.upgrade)
        self.assertEqual(self.rows(), before)
        self.assertEqual(self.connection.scalar(text(
            "SELECT count(*) FROM pg_constraint WHERE conrelid='pg_temp.documents'::regclass AND contype='f'"
        )), 1)


class DocumentSiteKeyMigrationTests(TemplateHTTPTestCase):
    def test_upgrade_classifies_only_posts_and_preserves_historical_fields(self):
        path = Path(__file__).resolve().parents[1] / "alembic/versions/0004_add_document_site_key.py"
        spec = importlib.util.spec_from_file_location("site_key_migration_fixture", path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        post_template = self.seed()
        landing_template = self.seed(name="Landing histórica", target_type="LANDING", is_default=False)
        self.add_document(post_template, status="PUBLICADO")
        self.add_document(landing_template, status="ARCHIVADO")
        self.connection.execute(text(
            "UPDATE pg_temp.documents SET content_type = 'LANDING' WHERE template_id = :template"
        ), {"template": landing_template["template_id"]})
        self.connection.execute(text("ALTER TABLE pg_temp.documents DROP COLUMN site_key"))
        query = text("SELECT * FROM pg_temp.documents ORDER BY document_id")
        before = [dict(row) for row in self.connection.execute(query).mappings()]
        with Operations.context(MigrationContext.configure(self.connection)):
            migration.upgrade()
        after = [dict(row) for row in self.connection.execute(query).mappings()]
        self.assertEqual({row["content_type"]: row.pop("site_key") for row in after},
                         {"POST": "personal-blog", "LANDING": None})
        self.assertEqual(after, before)


class DocumentCanvasMigrationTests(TemplateHTTPTestCase):
    def test_backfill_keeps_historical_fields_existing_canvas_and_empty_content(self):
        path = Path(__file__).resolve().parents[1] / "alembic/versions/0005_backfill_canvas_blocks.py"
        spec = importlib.util.spec_from_file_location("canvas_migration_fixture", path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        self.connection.execute(text("CREATE TEMP TABLE canvas_blocks (LIKE public.canvas_blocks INCLUDING ALL)"))
        template = self.seed()
        for status in ("BORRADOR", "PUBLICADO", "ARCHIVADO"):
            self.add_document(template, status=status)
        markdown = "# Histórico\r\n\r\nTexto  \r\n"
        self.connection.execute(text("UPDATE documents SET content=:markdown WHERE status='PUBLICADO'"),
                                {"markdown": markdown})
        self.connection.execute(text("UPDATE documents SET content='' WHERE status='BORRADOR'"))
        existing_id = uuid7()
        self.connection.execute(text("""
            INSERT INTO canvas_blocks (block_id, document_id, block_type, order_index, content_payload, style_config)
            SELECT :block, document_id, 'OLDER_KIND', 0, '{"original": true}', '{"color": "blue"}'
            FROM documents WHERE status='ARCHIVADO'
        """), {"block": existing_id})
        docs = text("SELECT * FROM documents ORDER BY document_id")
        blocks = text("SELECT * FROM canvas_blocks ORDER BY block_id")
        before = self.connection.execute(docs).mappings().all()
        old_block = self.connection.execute(blocks).mappings().one()

        with Operations.context(MigrationContext.configure(self.connection)):
            migration.upgrade()

        self.assertEqual(self.connection.execute(docs).mappings().all(), before)
        retained, inserted = self.connection.execute(blocks).mappings().all()
        self.assertEqual(retained, old_block)
        published = next(row for row in before if row["status"] == "PUBLICADO")
        self.assertEqual(inserted["document_id"], published["document_id"])
        self.assertEqual(inserted["block_id"].version, 7)
        self.assertEqual((inserted["block_type"], inserted["order_index"]), ("MARKDOWN_LEGACY", 1))
        self.assertEqual(inserted["content_payload"], {"markdown": markdown})


class DocumentReviewMigrationTests(TemplateHTTPTestCase):
    def test_review_upgrade_preserves_historical_report_without_inventing_provenance(self):
        path = Path(__file__).resolve().parents[1] / "alembic/versions/0006_add_editorial_review.py"
        spec = importlib.util.spec_from_file_location("review_migration_fixture", path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        self.add_document(self.seed(), status="PUBLICADO")
        # El esquema propio se elimina con el rollback exterior del test.
        schema = "review_migration_" + uuid7().hex
        self.connection.execute(text(f"CREATE SCHEMA {schema}"))
        self.connection.execute(text(f"CREATE TABLE {schema}.documents (LIKE pg_temp.documents INCLUDING ALL)"))
        self.connection.execute(text(f"INSERT INTO {schema}.documents SELECT * FROM pg_temp.documents"))
        self.connection.execute(text(f"CREATE TABLE {schema}.review_reports (LIKE public.review_reports INCLUDING ALL)"))
        self.connection.execute(text(f"ALTER TABLE {schema}.review_reports DROP COLUMN request_id"))
        self.connection.execute(text(f"""
            INSERT INTO {schema}.review_reports (report_id, document_id, findings, audited_at)
            SELECT :report_id, document_id, '[{{"line": 1, "issue": "Texto histórico"}}]', updated_at
            FROM {schema}.documents
        """), {"report_id": uuid7()})
        documents = self.connection.execute(text(f"SELECT * FROM {schema}.documents")).mappings().all()
        report = dict(self.connection.execute(text(f"SELECT * FROM {schema}.review_reports")).mappings().one())
        self.connection.execute(text(f"SET LOCAL search_path TO {schema}, pg_temp"))
        with Operations.context(MigrationContext.configure(self.connection)):
            migration.upgrade()
        stored = dict(self.connection.execute(text(f"SELECT * FROM {schema}.review_reports")).mappings().one())
        self.assertIsNone(stored.pop("request_id"))
        self.assertEqual(stored, report)
        self.assertEqual(self.connection.execute(text(f"SELECT * FROM {schema}.documents")).mappings().all(), documents)
        for table in ("review_requests", "review_idempotency"):
            self.assertEqual(self.connection.scalar(text(f"SELECT count(*) FROM {schema}.{table}")), 0)
