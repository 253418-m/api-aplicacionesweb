"""Bloqueos reales entre sesiones independientes, sobre un esquema de prueba propio."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from tempfile import gettempdir
from threading import Barrier
from time import monotonic
from unittest.mock import patch

from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker
from uuid6 import uuid7

from app.core.delivery_config import DEPLOYMENT, DeliverySettings
from app.core.exceptions import DomainConflict
from app.infrastructure.database.models import DeliveryDestination, DeliveryOperation, DocumentModel, ReviewReportModel, ReviewRequestModel, TemplateModel
from app.schemas.document import DocumentCreateRequest, DocumentPublishRequest, DocumentUpdateRequest
from app.schemas.review import ReviewReportSchema
from app.services.delivery_queue import DeliveryQueue
from app.services.document_service import DocumentService, DocumentStorageUnavailable
from app.services.review_service import ReviewService
from tests.postgresql import PostgreSQLTestCase


class ReviewConcurrencyTests(PostgreSQLTestCase):
    def setUp(self):
        super().setUp()
        schema = "review_fixture_" + uuid7().hex
        with self.engine.begin() as connection:
            connection.execute(text(f"CREATE SCHEMA {schema}"))
            for table in ("templates", "documents", "canvas_blocks", "review_requests", "review_reports",
                          "review_idempotency", "delivery_destinations", "delivery_operations"):
                connection.execute(text(f"CREATE TABLE {schema}.{table} (LIKE public.{table} INCLUDING ALL)"))
        self.addCleanup(self.drop_schema, schema)
        self.sessions = sessionmaker(bind=self.engine.execution_options(schema_translate_map={None: schema}),
                                     expire_on_commit=False, autoflush=False)
        settings = DeliverySettings(
            delivery_generator_url="http://127.0.0.1:8015",
            delivery_generator_token="synthetic-service-token-for-test-only",
            delivery_source_revision="a" * 64,
            delivery_local_root=Path(gettempdir()).resolve() / schema,
        )
        self.queue = DeliveryQueue(settings)
        self.documents = DocumentService(self.sessions, self.queue)
        self.reviews = ReviewService(self.sessions)
        self.admin_id = uuid7()
        self.template_id = uuid7()
        with self.sessions.begin() as session:
            session.add(DeliveryDestination(deployment_key=DEPLOYMENT, binding=settings.binding,
                                            reserved_routes=[], asset_digests={}))
            session.add(TemplateModel(template_id=self.template_id, name="Fixture de revisión", target_type="POST",
                                      is_default=True, allow_published_edit=False, metadata_contract=[],
                                      layout_structure={}, created_at=datetime.now(timezone.utc)))
        self.document = self.documents.create_document(DocumentCreateRequest(
            title="Documento ficticio", slug="fixture-race", template_id=self.template_id, content="Texto original",
            content_type="POST", metadata_values={},
        ))

    def drop_schema(self, schema):
        with self.engine.begin() as connection:
            connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))

    def race(self, *operations):
        start = Barrier(len(operations))

        def compete(operation):
            start.wait(timeout=5)
            try:
                return operation()
            except DomainConflict as error:
                return error

        with ThreadPoolExecutor(max_workers=len(operations)) as pool:
            results = [pool.submit(compete, operation) for operation in operations]
            return [item.result(timeout=15) for item in results]

    def submit(self, key="submit", deadline=None):
        return self.reviews.submit(self.document.document_id, self.admin_id, key,
                                   monotonic() + 10 if deadline is None else deadline)

    def count(self, entity):
        with self.sessions() as session:
            return session.scalar(select(func.count()).select_from(entity))

    def test_concurrent_same_key_returns_same_durable_receipt_once(self):
        first, second = self.race(self.submit, self.submit)
        self.assertEqual(first, second)
        reconstructed = ReviewService(self.sessions)
        self.assertEqual(reconstructed.submit(self.document.document_id, self.admin_id, "submit", monotonic() + 10),
                         first)
        self.assertEqual(self.count(ReviewRequestModel), 1)

    def test_concurrent_different_keys_cannot_create_two_active_requests(self):
        first, second = self.race(self.submit, lambda: self.submit("other"))
        self.assertEqual(sum(isinstance(result, DomainConflict) for result in (first, second)), 1)
        self.assertEqual(self.count(ReviewRequestModel), 1)

    def test_edit_and_callback_leave_draft_with_no_current_report(self):
        review = self.submit()
        report = ReviewReportSchema(report_id=uuid7(), findings=[], audited_at=datetime.now(timezone.utc))
        draft = DocumentUpdateRequest(title=self.document.title, slug=self.document.slug, content="Texto editado",
                                      template_id=self.template_id, metadata_values={})
        _, receipt = self.race(
            lambda: self.documents.update_document(self.document.document_id, draft),
            lambda: self.reviews.receive(self.document.document_id, review.request_id, review.editorial_version,
                                         report, "callback", monotonic() + 10),
        )
        current = self.documents.get_document(self.document.document_id)
        self.assertEqual((current.status, current.content, current.latest_review), ("BORRADOR", "Texto editado", None))
        self.assertEqual(self.count(ReviewReportModel), 0 if isinstance(receipt, DomainConflict) else 1)
        with self.assertRaises(DomainConflict):
            late_report = report.model_copy(update={"report_id": uuid7()})
            self.reviews.receive(self.document.document_id, review.request_id, review.editorial_version,
                                 late_report, "late", monotonic() + 10)

    def test_blocked_document_aborts_review_with_no_effects_at_deadline(self):
        with self.sessions.begin() as lock:
            lock.scalar(select(DocumentModel).where(DocumentModel.document_id == self.document.document_id)
                        .with_for_update())
            start = monotonic()
            with self.assertRaises(DocumentStorageUnavailable):
                self.submit(deadline=start + 0.3)
            self.assertLess(monotonic() - start, 3)
        self.assertEqual(self.count(ReviewRequestModel), 0)
        self.assertEqual(self.documents.get_document(self.document.document_id).status, "BORRADOR")

    def test_pending_publication_competes_with_a_callback_with_findings(self):
        review = self.submit()
        report = ReviewReportSchema(report_id=uuid7(), findings=[{"line": 1, "issue": "Fixture de revisión"}],
                                    audited_at=datetime.now(timezone.utc))
        publication, receipt = self.race(
            lambda: self.documents.publish_document(self.document.document_id, DocumentPublishRequest(
                pending_review_request_id=review.request_id,
            )),
            lambda: self.reviews.receive(self.document.document_id, review.request_id, review.editorial_version,
                                         report, "callback", monotonic() + 10),
        )
        self.assertNotEqual(isinstance(publication, DomainConflict), isinstance(receipt, DomainConflict))
        current = self.documents.get_document(self.document.document_id)
        if isinstance(publication, DomainConflict):
            self.assertEqual(current.status, "EN_REVISION")
            self.assertEqual(current.latest_review.report_id, report.report_id)
            self.assertIsNone(current.frozen_template)
            self.assertEqual(self.count(DeliveryOperation), 0)
        else:
            self.assertEqual(current.status, "PUBLICADO")
            self.assertIsNone(current.latest_review)
            self.assertIsNotNone(current.frozen_template)
            self.assertEqual(self.count(DeliveryOperation), 1)
            with self.assertRaises(DomainConflict):
                self.reviews.receive(self.document.document_id, review.request_id, review.editorial_version,
                                     report, "late", monotonic() + 10)

    def test_publication_keeps_the_validated_template_locked_through_enqueue(self):
        enqueue = self.queue.enqueue

        def try_edit_template(*args, **kwargs):
            with self.sessions() as other, self.assertRaises(DBAPIError) as caught:
                other.scalar(select(TemplateModel).where(TemplateModel.template_id == self.template_id)
                             .with_for_update(nowait=True))
            self.assertEqual(caught.exception.orig.sqlstate, "55P03")
            return enqueue(*args, **kwargs)

        with patch.object(self.queue, "enqueue", side_effect=try_edit_template) as checked:
            result = self.documents.publish_document(self.document.document_id)
        checked.assert_called_once()
        self.assertEqual(result.frozen_template.model_dump(), {
            "layout_structure": {}, "metadata_contract": [], "allow_published_edit": False,
        })
