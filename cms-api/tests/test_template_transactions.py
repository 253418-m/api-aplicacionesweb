"""Confirmación transaccional y exclusión entre conexiones, sin datos persistentes."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Barrier
from time import monotonic
from unittest.mock import MagicMock, Mock, patch

from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from uuid6 import uuid7

from app.core.exceptions import DomainConflict, ResourceNotFound
from app.infrastructure.database.models import ReviewReportModel, ReviewRequestModel
from app.infrastructure.database.template_repository import SQLAlchemyTemplateRepository
from app.repositories.interfaces import TemplateRepository
from app.schemas.document import DocumentCreateRequest
from app.schemas.review import ReviewReportSchema
from app.schemas.template import TemplateCreateRequest, TemplateUpdateRequest
from app.services.document_service import DocumentService
from app.services.review_service import ReviewService
from app.services.template_service import TemplateService, TemplateStorageUnavailable
from tests.postgresql import PostgreSQLTestCase, TEST_DATABASE_URL


class TemplateCommitTests(unittest.TestCase):
    def test_commit_failure_does_not_return_created_template(self):
        session = MagicMock(spec=Session)
        session.__enter__.return_value = session
        session.begin.return_value.__exit__.side_effect = SQLAlchemyError("private-commit-fixture")
        repository = Mock(spec=TemplateRepository)
        repository.get_by_name.return_value = None
        repository.get_default.return_value = None
        repository.count.return_value = 0
        request = TemplateCreateRequest(
            name="Commit fixture", target_type="POST", is_default=True, allow_published_edit=False,
            metadata_contract=[{"field_key": "title", "expected_type": "STRING", "is_required": True}],
            layout_structure={},
        )
        with patch("app.services.template_service.SQLAlchemyTemplateRepository", return_value=repository):
            with self.assertRaises(TemplateStorageUnavailable) as raised:
                TemplateService(lambda: session).create_template(request)
        self.assertNotIn("private-commit-fixture", str(raised.exception))


class TemplateLockTests(PostgreSQLTestCase):
    def test_catalog_write_lock_excludes_competing_connection_without_writing_rows(self):
        SQLAlchemyTemplateRepository(self.session).lock_catalog()
        with self.engine.connect() as competitor:
            with self.assertRaises(OperationalError) as raised:
                with competitor.begin():
                    competitor.execute(text("LOCK TABLE public.templates IN SHARE ROW EXCLUSIVE MODE NOWAIT"))
        self.assertEqual(raised.exception.orig.sqlstate, "55P03")


class TemplateConcurrencyTests(PostgreSQLTestCase):
    def setUp(self):
        super().setUp()
        schema = "catalog_fixture_" + uuid7().hex
        self.addCleanup(self.drop_schema, schema)
        with self.engine.begin() as connection:
            connection.execute(text(f"CREATE SCHEMA {schema}"))
            for table in ("templates", "documents", "canvas_blocks", "review_requests", "review_reports",
                          "review_idempotency"):
                connection.execute(text(f"CREATE TABLE {schema}.{table} (LIKE public.{table} INCLUDING ALL)"))
            connection.execute(text(f"""
                ALTER TABLE {schema}.documents ADD CONSTRAINT fk_documents_template_id_templates
                FOREIGN KEY (template_id) REFERENCES {schema}.templates(template_id) ON DELETE RESTRICT
            """))
        isolated_engine = create_engine(TEST_DATABASE_URL, connect_args={
            "options": f"-csearch_path={schema} -cstatement_timeout=8000",
        })
        self.addCleanup(isolated_engine.dispose)
        self.sessions = sessionmaker(bind=isolated_engine, expire_on_commit=False, autoflush=False)
        self.templates = TemplateService(self.sessions)
        self.documents = DocumentService(self.sessions)
        self.reviews = ReviewService(self.sessions)
        self.admin_id = uuid7()

    def drop_schema(self, schema):
        with self.engine.begin() as connection:
            connection.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))

    def create_template(self, name, *, is_default=True, allow_published_edit=False):
        return self.templates.create_template(TemplateCreateRequest(
            name=name, target_type="LANDING", is_default=is_default, allow_published_edit=allow_published_edit,
            metadata_contract=[{"field_key": "title", "expected_type": "STRING", "is_required": True}],
            layout_structure={"name": name},
        ))

    def create_document(self, template):
        return self.documents.create_document(DocumentCreateRequest(
            title="Landing de prueba", slug="landing-ficticia", template_id=template.template_id,
            content_type="LANDING", site_key="cms-product", content="Texto de prueba", metadata_values={"title": "CMS"},
        ))

    @staticmethod
    def race(*operations):
        start = Barrier(len(operations))

        def compete(operation):
            start.wait(timeout=5)
            try:
                return operation()
            except (DomainConflict, ResourceNotFound) as error:
                return error

        with ThreadPoolExecutor(max_workers=len(operations)) as pool:
            futures = [pool.submit(compete, operation) for operation in operations]
            return [future.result(timeout=12) for future in futures]

    def test_concurrent_initial_defaults_and_deletes_preserve_an_active_default(self):
        left, right = self.race(lambda: self.create_template("A"), lambda: self.create_template("B"))
        items = self.templates.list_templates().items
        self.assertEqual(len(items), 2)
        self.assertEqual(sum(item.is_default for item in items), 1)
        deleted = self.race(lambda: self.templates.delete_template(left.template_id),
                            lambda: self.templates.delete_template(right.template_id))
        self.assertEqual(sum(isinstance(result, DomainConflict) for result in deleted), 1)
        active, = self.templates.list_templates().items
        self.assertTrue(active.is_default)

    def test_create_document_and_delete_template_serialize_without_dangling_reference(self):
        fallback = self.create_template("Predeterminada")
        source = self.create_template("Origen", is_default=False)
        created, deletion = self.race(lambda: self.create_document(source),
                                      lambda: self.templates.delete_template(source.template_id))
        self.assertFalse(deletion.retired)
        if isinstance(created, ResourceNotFound):
            self.assertEqual(deletion.reassigned_drafts_count, 0)
            self.assertEqual(self.documents.list_documents(), [])
        else:
            self.assertEqual(deletion.reassigned_drafts_count, 1)
            self.assertEqual(self.documents.get_document(created.document_id).template_id, fallback.template_id)

    def test_publication_and_delete_freeze_the_template_that_commits_first(self):
        fallback = self.create_template("Predeterminada")
        source = self.create_template("Origen", is_default=False, allow_published_edit=True)
        document = self.create_document(source)
        published, deletion = self.race(lambda: self.documents.publish_document(document.document_id),
                                        lambda: self.templates.delete_template(source.template_id))
        snapshot_template = source if deletion.retired else fallback
        self.assertEqual(published.status, "PUBLICADO")
        self.assertEqual(published.template_id, snapshot_template.template_id)
        self.assertEqual(published.frozen_template.layout_structure, snapshot_template.layout_structure)
        self.assertEqual(published.frozen_template.allow_published_edit, snapshot_template.allow_published_edit)
        self.assertEqual(deletion.reassigned_drafts_count, 0 if deletion.retired else 1)
        self.assertEqual(self.documents.get_document(document.document_id).frozen_template, published.frozen_template)

    def test_callback_competing_with_retirement_keeps_accepted_report_only_as_history(self):
        fallback = self.create_template("Predeterminada")
        source = self.create_template("Origen", is_default=False)
        document = self.create_document(source)
        request = self.reviews.submit(document.document_id, self.admin_id, "submit", monotonic() + 8)
        report = ReviewReportSchema(report_id=uuid7(), findings=[], audited_at=datetime.now(timezone.utc))
        response, deletion = self.race(
            lambda: self.reviews.receive(document.document_id, request.request_id, request.editorial_version,
                                         report, "callback", monotonic() + 8),
            lambda: self.templates.delete_template(source.template_id),
        )
        self.assertTrue(deletion.retired)
        current = self.documents.get_document(document.document_id)
        self.assertEqual((current.status, current.template_id, current.latest_review),
                         ("BORRADOR", fallback.template_id, None))
        with self.sessions() as session:
            review = session.get(ReviewRequestModel, request.request_id)
            self.assertIsNotNone(review.invalidated_at)
            self.assertEqual(review.snapshot["template_id"], str(source.template_id))
            stored_report = session.get(ReviewReportModel, report.report_id)
            self.assertEqual(stored_report is not None, not isinstance(response, DomainConflict))

    def test_layout_mutation_and_review_submission_use_one_lock_order(self):
        source = self.create_template("Origen")
        document = self.create_document(source)
        request = TemplateUpdateRequest(name=source.name, is_default=True, metadata_contract=source.metadata_contract,
                                        layout_structure={"sections": ["new"]})
        accepted, updated = self.race(
            lambda: self.reviews.submit(document.document_id, self.admin_id, "submit", monotonic() + 8),
            lambda: self.templates.update_template(source.template_id, request),
        )
        self.assertEqual(updated.layout_structure, request.layout_structure)
        current = self.documents.get_document(document.document_id)
        with self.sessions() as session:
            invalidated = session.scalar(select(ReviewRequestModel.invalidated_at).where(
                ReviewRequestModel.request_id == accepted.request_id))
        self.assertEqual((current.status, current.pending_review_request_id),
                         ("BORRADOR", None) if invalidated is not None else ("EN_REVISION", accepted.request_id))
