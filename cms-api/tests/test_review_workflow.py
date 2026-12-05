"""Flujo HTTP de revisión con base, usuarios y documentos sintéticos."""

from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import UUID

from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from uuid6 import uuid7

from app.api.v1.endpoints.workflow import get_review_service
from app.infrastructure.database.document_repository import SQLAlchemyDocumentRepository
from app.infrastructure.database.review_repository import SQLAlchemyReviewRepository
from app.main import app
from app.services.review_service import ReviewService
from tests import test_documents


CALLBACK_TOKEN = "test-review-bearer-token-not-for-production"


class ReviewHTTPTestCase(test_documents.DocumentHTTPTestCase):
    def setUp(self):
        super().setUp()
        self.connection.execute(text(
            "CREATE TEMP TABLE review_reports (LIKE public.review_reports INCLUDING ALL) ON COMMIT DROP"
        ))
        self.connection.execute(text("""
            ALTER TABLE pg_temp.review_reports ADD FOREIGN KEY (request_id, document_id)
            REFERENCES pg_temp.review_requests (request_id, document_id)
        """))
        self.settings = self.settings.model_copy(update={
            "editorial_review_enabled": True, "review_callback_token": SecretStr(CALLBACK_TOKEN),
        })
        app.dependency_overrides[get_review_service] = lambda: ReviewService(self.session_factory)

    def submit(self, document, key="submit-1", **kwargs):
        headers = {**self.headers, "Idempotency-Key": key}
        return self.client.post(f"/api/v1/documents/{document['document_id']}/submit-review", headers=headers, **kwargs)

    def accept(self, document):
        response = self.submit(document)
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()

    def report_body(self, **overrides):
        return {"report_id": str(uuid7()), "findings": [{"line": 1, "issue": "Observación ficticia"}],
                "audited_at": "2026-11-30T18:00:00Z", **overrides}

    def callback(self, request, body, *, key="callback-1", token=CALLBACK_TOKEN, document_id=None, **headers):
        call_headers = {
            "Idempotency-Key": key,
            "Review-Request-Id": request["request_id"],
            "Review-Version": request["editorial_version"],
            **headers,
        }
        if token is not None:
            call_headers["Authorization"] = "Bearer " + token
        path = f"/api/v1/documents/{document_id or request['document_id']}/review-report"
        return self.client.post(path, headers=call_headers, json=body)

    def count(self, table):
        return self.connection.scalar(text(f"SELECT count(*) FROM pg_temp.{table}"))


class ReviewWorkflowTests(ReviewHTTPTestCase):
    def test_submit_persists_snapshot_transition_and_one_hour_receipt(self):
        markdown = "# Encabezado\r\n\r\nTexto **exacto**  \r\n"
        document = self.seed_document(content=markdown)
        request = self.accept(document)
        self.assertEqual(request["status"], "EN_REVISION")
        self.assertIsNone(request["latest_review"])
        self.assertEqual(UUID(request["request_id"]).version, 7)
        current = self.fetch(document).json()
        self.assertEqual((current["site_key"], current["content"], current["canvas_blocks"]),
                         (document["site_key"], markdown, document["canvas_blocks"]))
        self.assertEqual(self.list_documents(status="EN_REVISION").json(), {
            "items": [test_documents.document_summary(current)],
        })
        stored = self.connection.execute(text("SELECT * FROM pg_temp.review_requests")).mappings().one()
        self.assertEqual(str(stored["request_id"]), request["request_id"])
        self.assertEqual(stored["editorial_version"], request["editorial_version"])
        self.assertEqual(stored["snapshot"]["fragments"][0]["text"], markdown)
        self.assertEqual(stored["snapshot"]["site_key"], document["site_key"])
        self.assertEqual(stored["snapshot"]["metadata_values"], document["metadata_values"])
        self.assertIsNone(stored["completed_at"])
        self.assertIsNone(stored["invalidated_at"])
        self.assertEqual(self.count("review_reports"), 0)
        expires = self.connection.scalar(text("SELECT expires_at FROM pg_temp.review_idempotency"))
        self.assertEqual(expires - stored["requested_at"], timedelta(hours=1))

    def test_disablement_and_missing_configuration_leave_draft_unchanged(self):
        document = self.seed_document()
        for update_settings in ({"editorial_review_enabled": False}, {"review_callback_token": None}):
            settings = self.settings
            self.settings = settings.model_copy(update=update_settings)
            with self.subTest(update_settings=update_settings):
                self.assertEqual(self.submit(document).status_code, 503)
                self.assertEqual(self.fetch(document).json(), document)
            self.settings = settings
        self.assertEqual(self.count("review_requests"), 0)
        self.assertEqual(self.count("review_idempotency"), 0)

    def test_invalid_state_missing_document_and_auth_are_rejected(self):
        document = self.seed_document()
        self.assertEqual(self.submit({"document_id": str(uuid7())}).status_code, 404)
        endpoint = f"/api/v1/documents/{document['document_id']}/submit-review"
        self.assertEqual(self.client.post(endpoint, headers={"Idempotency-Key": "key"}).status_code, 401)
        self.assertEqual(self.client.post(endpoint, headers=self.headers).status_code, 422)
        self.assertEqual(self.submit(document, json={"anything": True}).status_code, 422)
        self.assertEqual(self.publish(document).status_code, 200)
        self.assertEqual(self.submit(document).status_code, 409)
        self.assertEqual(self.archive(document).status_code, 200)
        self.assertEqual(self.submit(document).status_code, 409)

    def test_no_text_and_image_only_cannot_be_submitted(self):
        for i, content in enumerate(("", "\r\n \t", "# ##\n***", "![Texto alterno](images/foo.png)",
                                     "```python\n```", "---\ntitle: Solo metadatos\n---")):
            with self.subTest(content=content):
                document = self.seed_document(slug=f"vacio-{i}", content=content)
                self.assertEqual(self.submit(document).status_code, 422)
        body = self.payload(slug="solo-imagen")
        del body["content"]
        body["canvas_blocks"] = [{"block_type": "IMAGE", "order_index": 1,
                                  "content_payload": {"url": "images/test.png", "alt": "Texto visual"}}]
        response = self.client.post("/api/v1/documents", headers=self.headers, json=body)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(self.submit(response.json()).status_code, 422)
        self.assertEqual(self.count("review_requests"), 0)

    def test_review_uses_structured_text_when_markdown_projection_is_empty(self):
        body = self.payload()
        del body["content"]
        body["canvas_blocks"] = [{
            "block_type": "PARAGRAPH", "order_index": 1, "content_payload": {"text": "Prosa con estilo"},
            "style_config": {"alignment": "center"},
        }]
        response = self.client.post("/api/v1/documents", headers=self.headers, json=body)
        self.assertEqual(response.status_code, 201, response.text)
        document = response.json()
        self.assertEqual(document["content"], "")
        self.accept(document)
        fragments = self.connection.scalar(text("SELECT snapshot->'fragments' FROM pg_temp.review_requests"))
        self.assertEqual(fragments, [{"block_id": document["canvas_blocks"][0]["block_id"], "block_type": "PARAGRAPH",
                                      "order_index": 1, "text": "Prosa con estilo"}])

    def test_submit_replays_before_transition_rules_and_expired_key_is_reusable(self):
        document = self.seed_document()
        first = self.accept(document)
        self.assertEqual(self.submit(document).json(), first)
        self.assertEqual(self.submit(document, "other-key").status_code, 409)
        self.assertEqual(self.put_document(document).status_code, 200)
        self.assertEqual(self.submit(document).json(), first)
        self.connection.execute(text("UPDATE pg_temp.review_idempotency SET expires_at=now() - INTERVAL '1 second'"))
        second = self.accept(document)
        self.assertEqual(second["editorial_version"], first["editorial_version"])
        self.assertNotEqual(second["request_id"], first["request_id"])
        self.assertEqual(self.count("review_requests"), 2)
        self.assertEqual(self.count("review_idempotency"), 1)

    def test_callback_empty_findings_and_exact_projection(self):
        document = self.seed_document()
        accepted = self.accept(document)
        body = self.report_body(findings=[])
        report = self.callback(accepted, body)
        self.assertEqual(report.status_code, 200, report.text)
        detail = self.fetch(document).json()
        self.assertEqual(detail["latest_review"], body)
        self.assertEqual(detail["status"], "EN_REVISION")
        self.assertEqual(detail["updated_at"], report.json()["updated_at"])
        self.assertEqual(detail["canvas_blocks"], document["canvas_blocks"])
        expires = self.connection.scalar(text("SELECT max(expires_at) FROM pg_temp.review_idempotency"))
        completed_at = self.connection.scalar(text("SELECT completed_at FROM pg_temp.review_requests"))
        self.assertEqual(expires - completed_at, timedelta(hours=24))
        self.assertEqual(self.archive(document).status_code, 409)
        self.assertEqual(self.remove_document(document).status_code, 409)

    def test_callback_service_auth_and_configuration_are_separate_from_admin(self):
        document = self.seed_document()
        accepted = self.accept(document)
        body = self.report_body()
        for credential in (None, "incorrect", self.headers["Authorization"].split()[1]):
            self.assertEqual(self.callback(accepted, body, token=credential).status_code, 401)
        self.settings = self.settings.model_copy(update={"review_callback_token": None})
        self.assertEqual(self.callback(accepted, body).status_code, 503)
        self.assertEqual(self.count("review_reports"), 0)

    def test_callback_duplicate_report_and_changed_payload(self):
        document = self.seed_document()
        accepted = self.accept(document)
        body = self.report_body()
        original = self.callback(accepted, body)
        self.assertEqual(original.status_code, 200, original.text)
        equivalent = {**body, "audited_at": "2026-11-30T12:00:00-06:00"}
        self.assertEqual(self.callback(accepted, equivalent).json(), original.json())
        self.assertEqual(self.callback(accepted, body, key="other").json(), original.json())
        for key in ("callback-1", "unused"):
            changed = self.callback(accepted, {**body, "findings": []}, key=key)
            self.assertEqual(changed.status_code, 409)
        self.assertEqual(self.callback(accepted, self.report_body(), key="new-report").status_code, 409)
        self.assertEqual(self.count("review_reports"), 1)
        self.assertEqual(self.fetch(document).json()["latest_review"], body)

    def test_callback_requires_matching_document_version_and_valid_report(self):
        document = self.seed_document()
        other = self.seed_document(slug="otro-documento")
        request = self.accept(document)
        body = self.report_body()
        self.assertEqual(self.callback(request, body, document_id=other["document_id"]).status_code, 409)
        self.assertEqual(self.callback(request, body, document_id=str(uuid7())).status_code, 404)
        self.assertEqual(self.callback(request, body, **{"Review-Version": "0" * 64}).status_code, 409)
        for changes in ({"findings": [{"line": 0, "issue": "Texto"}]}, {"report_id": str(UUID(int=0))},
                        {"audited_at": "2026-11-30T18:00:00"}, {"audited_at": 1796061600}, {"findings": [{"issue": " "}]},
                        {"findings": [{"code": "X", "severity": "info", "message": "Texto", "block_id": str(uuid7())}]}):
            with self.subTest(changes=changes):
                self.assertEqual(self.callback(request, {**body, **changes}).status_code, 422)
        self.assertIsNone(self.fetch(document).json()["latest_review"])

    def test_edit_invalidates_review_but_keeps_report_and_serialized_replay(self):
        document = self.seed_document()
        accepted = self.accept(document)
        body = self.report_body()
        old_response = self.callback(accepted, body)
        self.assertEqual(old_response.status_code, 200)
        update = self.put_document(document, content="Texto corregido")
        self.assertEqual(update.status_code, 200, update.text)
        updated = update.json()
        self.assertEqual(updated["status"], "BORRADOR")
        self.assertIsNone(updated["latest_review"])
        self.assertEqual(updated["canvas_blocks"][0]["block_id"], document["canvas_blocks"][0]["block_id"])
        self.assertEqual(self.count("review_reports"), 1)
        self.assertIsNotNone(self.connection.scalar(text("SELECT invalidated_at FROM pg_temp.review_requests")))
        self.assertEqual(self.callback(accepted, body, key="new-key").json(), old_response.json())
        self.assertIsNone(self.fetch(document).json()["latest_review"])
        self.assertEqual(self.remove_document(document).status_code, 409)
        self.assertEqual(self.count("review_reports"), 1)

    def test_late_callback_stays_invalid_after_resubmitting_same_version(self):
        document = self.seed_document()
        first = self.accept(document)
        self.assertEqual(self.put_document(document).status_code, 200)
        self.assertEqual(self.callback(first, self.report_body()).status_code, 409)
        second = self.submit(document, "second-key").json()
        self.assertEqual(second["editorial_version"], first["editorial_version"])
        self.assertNotEqual(second["request_id"], first["request_id"])
        self.assertEqual(self.callback(first, self.report_body()).status_code, 409)
        self.assertEqual(self.callback(second, self.report_body()).status_code, 200)

    def test_failed_edit_does_not_invalidate_applicable_report(self):
        document = self.seed_document()
        accepted = self.accept(document)
        body = self.report_body()
        self.assertEqual(self.callback(accepted, body).status_code, 200)
        self.assertEqual(self.put_document(document, metadata_values={"unknown": "invalid"}).status_code, 422)
        with patch.object(SQLAlchemyDocumentRepository, "update", side_effect=SQLAlchemyError("fixture")):
            self.assertEqual(self.put_document(document, title="No guardar").status_code, 503)
        self.assertEqual(self.fetch(document).json()["latest_review"], body)
        self.assertIsNone(self.connection.scalar(text("SELECT invalidated_at FROM pg_temp.review_requests")))

    def test_failed_idempotency_write_rolls_back_submit_and_callback(self):
        document = self.seed_document()
        with patch.object(SQLAlchemyReviewRepository, "save_receipt", side_effect=SQLAlchemyError("fixture")):
            self.assertEqual(self.submit(document).status_code, 503)
        self.assertEqual(self.count("review_requests"), 0)
        self.assertEqual(self.fetch(document).json(), document)
        accepted = self.accept(document)
        body = self.report_body()
        with patch.object(SQLAlchemyReviewRepository, "save_receipt", side_effect=SQLAlchemyError("fixture")):
            self.assertEqual(self.callback(accepted, body).status_code, 503)
        self.assertEqual(self.count("review_reports"), 0)
        self.assertIsNone(self.fetch(document).json()["latest_review"])
        self.assertEqual(self.callback(accepted, body).status_code, 200)

    def test_unlinked_historical_report_is_never_projected(self):
        document = self.seed_document()
        self.connection.execute(text("""
            INSERT INTO pg_temp.review_reports (report_id, document_id, findings, audited_at)
            VALUES (:report_id, :document, '[]', :audited_at)
        """), {"report_id": uuid7(), "document": UUID(document["document_id"]), "audited_at": datetime.now(timezone.utc)})
        request = self.accept(document)
        self.assertIsNone(self.fetch(document).json()["latest_review"])
        body = self.report_body()
        self.assertEqual(self.callback(request, body).status_code, 200)
        self.assertEqual(self.fetch(document).json()["latest_review"], body)
        self.assertEqual(self.count("review_reports"), 2)
