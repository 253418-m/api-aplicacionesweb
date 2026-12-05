"""Integridad de contenido y revisiones al administrar plantillas."""

from unittest.mock import patch

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.infrastructure.database.template_repository import SQLAlchemyTemplateRepository
from tests import test_review_workflow


class TemplateEditorialTests(test_review_workflow.ReviewHTTPTestCase):
    def persisted(self, table):
        return [dict(row) for row in self.connection.execute(text(f"SELECT * FROM pg_temp.{table}")).mappings()]

    def test_reassignment_preserves_canvas_and_invalidates_pending_and_completed_reviews(self):
        source = self.post_template
        fallback = self.seed(name="POST de reemplazo", is_default=False, metadata_contract=source["metadata_contract"])
        draft = self.seed_document(slug="borrador")
        pending = self.seed_document(slug="revision-pendiente")
        completed = self.seed_document(slug="revision-completada")
        pending_review = self.accept(pending)
        completed_review = self.submit(completed, "submit-other").json()
        report = self.report_body()
        self.assertEqual(self.callback(completed_review, report).status_code, 200)
        before = {doc["document_id"]: self.fetch(doc).json() for doc in (draft, pending, completed)}
        requests = {row["request_id"]: row for row in self.persisted("review_requests")}
        reports = self.persisted("review_reports")
        response = self.delete(source)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {
            "deleted_template_id": source["template_id"], "reassigned_drafts_count": 3,
            "active_fallback_template_id": fallback["template_id"], "retired": True,
        })
        for document in (draft, pending, completed):
            detail = self.fetch(document).json()
            self.assertEqual(detail, dict(before[document["document_id"]], template_id=fallback["template_id"],
                                         status="BORRADOR", updated_at=detail["updated_at"], latest_review=None,
                                         pending_review_request_id=None))
        for row in self.persisted("review_requests"):
            self.assertIsNotNone(row["invalidated_at"])
            self.assertEqual(row, dict(requests[row["request_id"]], invalidated_at=row["invalidated_at"]))
        self.assertEqual(self.persisted("review_reports"), reports)
        self.assertEqual(self.callback(pending_review, self.report_body()).status_code, 409)
        self.assertEqual(self.callback(completed_review, report).status_code, 200)
        self.assertEqual(self.fetch(completed).json()["status"], "BORRADOR")

    def test_candidate_must_accept_present_metadata_of_all_documents(self):
        source = self.post_template
        self.put(self.landing_template, is_default=True)
        accepted = self.seed(name="POST compatible", is_default=False, metadata_contract=source["metadata_contract"])
        restricted = self.seed(name="POST reciente", is_default=False)
        simple = self.seed_document(slug="solo-categoria", metadata_values={"category": "Pruebas"})
        full = self.seed_document(slug="con-tiempo-de-lectura")
        before = self.document_rows()
        self.assertEqual(self.delete(source, fallback_template_id=restricted["template_id"]).status_code, 422)
        self.assertEqual(self.document_rows(), before)
        response = self.delete(source)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["active_fallback_template_id"], accepted["template_id"])
        for document in (simple, full):
            reassigned = self.fetch(document).json()
            self.assertEqual(reassigned["template_id"], accepted["template_id"])
            self.assertEqual(reassigned["metadata_values"], document["metadata_values"])
        self.assert_single_default(self.landing_template)

    def test_no_compatible_fallback_leaves_review_and_catalog_unchanged(self):
        source = self.post_template
        self.seed(name="POST con contrato incompatible", is_default=False)
        document = self.seed_document()
        review = self.accept(document)
        before = (self.rows(), self.document_rows(), self.persisted("review_requests"))
        self.assertEqual(self.delete(source).status_code, 409)
        self.assertEqual((self.rows(), self.document_rows(), self.persisted("review_requests")), before)
        self.assertEqual(self.callback(review, self.report_body()).status_code, 200)

    def test_layout_and_metadata_changes_invalidate_review_while_rename_preserves_it(self):
        document = self.seed_landing()
        review = self.accept(document)
        template = self.landing_template
        rename = self.put(template, name="Renombrada", is_default=True)
        self.assertEqual(rename.status_code, 200, rename.text)
        self.assertEqual(self.fetch(document).json()["pending_review_request_id"], review["request_id"])
        changed = self.put(rename.json(), layout_structure={"sections": ["reordered"]})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.assertEqual(self.fetch(document).json()["status"], "BORRADOR")
        self.assertEqual(self.callback(review, self.report_body()).status_code, 409)
        other = self.submit(document, "new-request").json()
        report = self.report_body()
        self.assertEqual(self.callback(other, report).status_code, 200)
        result = self.put(changed.json(), metadata_contract=[{
            "field_key": "title", "expected_type": "INTEGER", "is_required": True,
        }])
        self.assertEqual(result.status_code, 200, result.text)
        detail = self.fetch(document).json()
        self.assertEqual((detail["status"], detail["latest_review"], detail["metadata_values"]),
                         ("BORRADOR", None, document["metadata_values"]))
        self.assertTrue(all(row["invalidated_at"] is not None for row in self.persisted("review_requests")))
        self.assertEqual(self.count("review_reports"), 1)

    def test_retirement_preserves_publications_and_frozen_edit_permission(self):
        template = self.landing_template
        published = self.seed_landing(slug="landing-publicada")
        archived = self.seed_landing(slug="landing-archivada", site_key="cms-product")
        for document in (published, archived):
            self.assertEqual(self.publish(document).status_code, 200)
        self.assertEqual(self.archive(archived).status_code, 200)
        before = self.document_rows()
        self.assertTrue(self.delete(template).json()["retired"])
        self.assertEqual(self.document_rows(), before)
        self.assertEqual(self.create_document(content_type="LANDING", slug="landing-rechazada", site_key="cms-product",
                                             template_id=template["template_id"], metadata_values={}).status_code, 422)
        draft = self.seed_landing(editable=False, slug="otro-borrador")
        self.assertEqual(self.put_document(draft, template_id=template["template_id"]).status_code, 422)
        original = self.fetch(published).json()
        response = self.put_document(published, title="Editorial desde snapshot")
        self.assertEqual(response.status_code, 200, response.text)
        edited = response.json()
        self.assertEqual(edited["title"], "Editorial desde snapshot")
        for key in ("frozen_template", "template_id", "site_key", "published_at", "status"):
            self.assertEqual(edited[key], original[key])
        self.assertEqual(self.archive(published).status_code, 200)
        self.assertEqual(self.fetch(published).json()["frozen_template"], original["frozen_template"])

    def test_layout_change_with_distinct_json_type_is_persisted_and_invalidates_review(self):
        template = self.put(self.landing_template, layout_structure={"option": True}).json()
        document = self.seed_landing()
        self.accept(document)
        response = self.put(template, layout_structure={"option": 1})
        self.assertEqual(response.status_code, 200, response.text)
        updated_layout = self.detail(template).json()["layout_structure"]
        self.assertIs(type(updated_layout["option"]), int)
        self.assertEqual(self.fetch(document).json()["status"], "BORRADOR")

    def test_failure_after_retirement_rolls_back_reassignment_review_and_default(self):
        source = self.post_template
        self.seed(name="POST de reemplazo", is_default=False, metadata_contract=source["metadata_contract"])
        document = self.seed_document()
        self.accept(document)
        before = (self.rows(), self.document_rows(), self.persisted("review_requests"))
        original = SQLAlchemyTemplateRepository.update

        def fail_after_retirement(repository, template):
            original(repository, template)
            if template.retired_at is not None:
                raise SQLAlchemyError("fallo sintético")

        with patch.object(SQLAlchemyTemplateRepository, "update", fail_after_retirement):
            self.assertEqual(self.delete(source).status_code, 503)
        self.assertEqual((self.rows(), self.document_rows(), self.persisted("review_requests")), before)
