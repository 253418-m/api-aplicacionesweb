"""Publicación de versiones revisadas y edición conforme al snapshot."""

from datetime import datetime, timezone
from unittest.mock import patch
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from uuid6 import uuid7

from app.infrastructure.database.document_repository import SQLAlchemyDocumentRepository
from app.infrastructure.database.models import DocumentModel, ReviewRequestModel, TemplateModel
from tests import test_review_workflow


class EditorialPublicationTests(test_review_workflow.ReviewHTTPTestCase):
    def test_legacy_draft_publication_freezes_exact_fields_without_body(self):
        document = self.seed_document()
        response = self.publish(document)
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        snapshot = {key: self.post_template[key] for key in (
            "layout_structure", "metadata_contract", "allow_published_edit",
        )}
        self.assertEqual(result["frozen_template"], snapshot)
        self.assertEqual(result["status"], "PUBLICADO")
        self.assertTrue(result["recompilation_triggered"])
        self.assertEqual(self.fetch(document).json()["frozen_template"], snapshot)
        self.assertEqual(self.document_rows()[0]["frozen_template"], snapshot)

    def test_no_findings_publish_without_body_and_preserve_the_report_after_archive(self):
        document = self.seed_landing()
        request = self.accept(document)
        report = self.report_body(findings=[])
        received = self.callback(request, report)
        self.assertEqual(received.status_code, 200)
        response = self.publish(document)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["latest_review"], report)
        self.assertEqual(self.fetch(document).json()["latest_review"], report)
        self.assertEqual(self.callback(request, report, key="idempotent-repeat").json(), received.json())
        self.assertEqual(self.callback(request, self.report_body(), key="new-callback").status_code, 409)
        self.assertEqual(self.archive(document).status_code, 200)
        self.assertEqual(self.fetch(document).json()["latest_review"], report)
        self.assertEqual(self.count("review_reports"), 1)

    def test_findings_require_explicit_correlated_override(self):
        document = self.seed_landing()
        request = self.accept(document)
        report = self.report_body()
        self.assertEqual(self.callback(request, report).status_code, 200)
        prior = self.fetch(document).json()
        self.assertEqual(self.publish(document).status_code, 409)
        for body in ({"override_review_warnings": True},
                     {"override_review_warnings": True, "review_report_id": str(uuid7())},
                     {"review_report_id": report["report_id"]},
                     {"override_review_warnings": True, "review_report_id": report["report_id"],
                      "pending_review_request_id": request["request_id"]}):
            with self.subTest(body=body):
                self.assertEqual(self.publish(document, json=body).status_code, 409)
        self.assertEqual(self.fetch(document).json(), prior)
        accepted = self.publish(document, json={"override_review_warnings": True, "review_report_id": report["report_id"]})
        self.assertEqual(accepted.status_code, 200)
        self.assertEqual(accepted.json()["latest_review"], report)

    def test_pending_review_requires_current_request_and_closes_callbacks(self):
        document = self.seed_landing()
        request = self.accept(document)
        detail = self.fetch(document).json()
        self.assertEqual(detail["pending_review_request_id"], request["request_id"])
        self.assertIsNone(detail["latest_review"])
        self.assertEqual(self.publish(document).status_code, 409)
        self.assertEqual(self.publish(document, json={"pending_review_request_id": str(uuid7())}).status_code, 409)
        self.assertEqual(self.publish(document, json={"override_review_warnings": True}).status_code, 409)
        response = self.publish(document, json={"pending_review_request_id": request["request_id"]})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(self.fetch(document).json()["pending_review_request_id"])
        self.assertIsNotNone(self.connection.scalar(select(ReviewRequestModel.invalidated_at)))
        self.assertEqual(self.callback(request, self.report_body()).status_code, 409)

    def test_stale_pending_confirmation_never_confirms_a_new_request(self):
        document = self.seed_landing()
        old = self.accept(document)
        self.assertEqual(self.put_document(document).status_code, 200)
        new = self.submit(document, "submit-new").json()
        self.assertEqual(old["editorial_version"], new["editorial_version"])
        self.assertEqual(self.publish(document, json={"pending_review_request_id": old["request_id"]}).status_code, 409)
        self.assertEqual(self.fetch(document).json()["pending_review_request_id"], new["request_id"])

    def test_stale_report_is_never_reused_as_confirmation(self):
        document = self.seed_landing()
        request = self.accept(document)
        report = self.report_body()
        self.assertEqual(self.callback(request, report).status_code, 200)
        self.assertEqual(self.put_document(document, content="Otra versión").status_code, 200)
        self.assertEqual(self.publish(document, json={"override_review_warnings": True,
                                                      "review_report_id": report["report_id"]}).status_code, 409)
        accepted = self.publish(document)
        self.assertEqual(accepted.status_code, 200)
        self.assertIsNone(accepted.json()["latest_review"])
        self.assertEqual(self.count("review_reports"), 1)

    def test_invalid_metadata_rejected_even_with_valid_override(self):
        document = self.seed_landing(metadata_values={})
        request = self.accept(document)
        report = self.report_body()
        self.assertEqual(self.callback(request, report).status_code, 200)
        result = self.publish(document, json={"override_review_warnings": True, "review_report_id": report["report_id"]})
        self.assertEqual(result.status_code, 422)
        detail = self.fetch(document).json()
        self.assertEqual(detail["status"], "EN_REVISION")
        self.assertIsNone(detail["frozen_template"])
        self.assertEqual(detail["latest_review"], report)

    def test_client_cannot_supply_snapshot_to_create_edit_or_publish(self):
        document = self.seed_landing()
        self.assertEqual(self.create_document(frozen_template={}).status_code, 422)
        self.assertEqual(self.put_document(document, frozen_template={}).status_code, 422)
        self.assertEqual(self.publish(document, json={"frozen_template": {}}).status_code, 422)
        self.assertEqual(self.fetch(document).json(), document)

    def test_frozen_contract_and_layout_stay_independent_during_landing_edit(self):
        document = self.seed_landing()
        published = self.publish(document).json()
        snapshot = published["frozen_template"]
        self.connection.execute(update(TemplateModel).where(TemplateModel.template_id == UUID(document["template_id"]))
                                .values(allow_published_edit=False, layout_structure={"different": [1, 2]},
                                        metadata_contract=[{"field_key": "title", "expected_type": "INTEGER",
                                                            "is_required": True}]))
        self.assertEqual(self.fetch(document).json()["frozen_template"], snapshot)
        self.assertEqual(self.put_document(document, metadata_values={"title": 3}).status_code, 422)
        with patch.object(self.quarto_render_service, "render_site") as render:
            response = self.put_document(document, title="Versión nueva", metadata_values={"title": "Texto nuevo"})
        render.assert_not_called()
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["status"], "PUBLICADO")
        self.assertEqual(result["published_at"], published["published_at"])
        self.assertEqual(result["frozen_template"], snapshot)
        self.assertFalse(published["recompilation_triggered"])
        self.assertFalse(result["recompilation_triggered"])
        self.assertEqual(self.put_document(result, slug="otra-ruta").status_code, 409)
        self.assertEqual(self.put_document(result, template_id=self.fixed_landing_template["template_id"]).status_code, 409)

    def test_edit_never_revives_report_even_when_previous_text_is_restored(self):
        document = self.seed_landing()
        request = self.accept(document)
        report = self.report_body(findings=[])
        self.callback(request, report)
        self.assertEqual(self.publish(document).status_code, 200)
        unchanged = self.put_document(document)
        self.assertEqual(unchanged.json()["latest_review"], report)
        self.assertIsNone(self.put_document(document, content="Cambio efectivo").json()["latest_review"])
        self.assertEqual(self.put_document(document).status_code, 200)
        self.assertIsNone(self.fetch(document).json()["latest_review"])
        self.assertEqual(self.count("review_reports"), 1)

    def test_historical_missing_and_malformed_snapshots_allow_read_and_archive(self):
        for index, snapshot in enumerate((None, {"allow_published_edit": True})):
            document = self.seed_landing(slug=f"landing-historica-{index}")
            self.connection.execute(update(DocumentModel).where(DocumentModel.document_id == UUID(document["document_id"]))
                                    .values(status="PUBLICADO", published_at=datetime.now(timezone.utc),
                                            metadata_values=None, frozen_template=snapshot))
            detail = self.fetch(document)
            self.assertEqual(detail.status_code, 200)
            self.assertIsNone(detail.json()["frozen_template"])
            self.assertEqual(self.put_document(document, title="No debe cambiar").status_code, 409)
            self.assertEqual(self.archive(document).status_code, 200)
            self.assertEqual(self.put_document(document, title="Archivado").status_code, 409)
            self.assertEqual(self.connection.scalar(select(DocumentModel.frozen_template).where(
                DocumentModel.document_id == UUID(document["document_id"]))), snapshot)

    def test_publish_persistence_failure_leaves_review_pending_and_no_snapshot(self):
        document = self.seed_landing()
        request = self.accept(document)
        with patch.object(SQLAlchemyDocumentRepository, "update", side_effect=SQLAlchemyError("fixture")):
            response = self.publish(document, json={"pending_review_request_id": request["request_id"]})
        self.assertEqual(response.status_code, 503)
        detail = self.fetch(document).json()
        self.assertEqual(detail["status"], "EN_REVISION")
        self.assertEqual(detail["pending_review_request_id"], request["request_id"])
        self.assertIsNone(detail["frozen_template"])
        self.assertEqual(self.callback(request, self.report_body()).status_code, 200)
