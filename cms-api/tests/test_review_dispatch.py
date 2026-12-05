"""Integración del despacho con PostgreSQL y el callback real del Core."""

import asyncio
from datetime import datetime, timezone
import json
from unittest import TestCase
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID

import httpx2
from pydantic import ValidationError
from sqlalchemy import create_engine, select, text, update
from sqlalchemy.orm import sessionmaker
from uuid6 import uuid7

from app.core.review_worker_config import ReviewWorkerSettings
from app.infrastructure.database.models import CanvasBlockModel, ReviewRequestModel
from app.infrastructure.review_http import ReviewHTTP
from app.schemas.review import ReviewReportSchema
from app.services.review_dispatch import ReviewDispatcher
from tests import test_review_workflow
from tests.postgresql import PostgreSQLTestCase, TEST_DATABASE_URL


AGENT_TOKEN = "synthetic-agent-token-for-dispatch-tests"


def worker_settings(**changes):
    return ReviewWorkerSettings(**{
        "review_worker_enabled": True, "editorial_review_enabled": True,
        "review_agent_url": "http://127.0.0.1:8010", "review_callback_url": "http://127.0.0.1:8000",
        "review_agent_token": AGENT_TOKEN, "review_callback_token": test_review_workflow.CALLBACK_TOKEN,
        **changes,
    })


class WorkerSettingsTests(TestCase):
    def test_activation_requires_complete_distinct_credentials_and_safe_origins(self):
        with patch.dict("os.environ", clear=True):
            self.assertFalse(ReviewWorkerSettings().review_worker_enabled)
            with self.assertRaises(ValidationError):
                ReviewWorkerSettings(review_worker_enabled=True)
        for settings in (
            {"editorial_review_enabled": False},
            {"review_callback_token": AGENT_TOKEN},
            {"review_lease_seconds": 10},
            {"review_retry_base_seconds": 121},
            {"review_agent_url": "http://ejemplo.invalid"},
            {"review_callback_url": "https://usuario:credencial@ejemplo.invalid"},
            {"review_callback_url": "http://127.0.0.1:8000/callback"},
        ):
            with self.subTest(fields=list(settings)), self.assertRaises(ValidationError):
                worker_settings(**settings)
        self.assertNotIn(AGENT_TOKEN, repr(worker_settings()))


class ReviewDispatchTests(test_review_workflow.ReviewHTTPTestCase):
    def stored(self):
        return self.connection.execute(text("SELECT * FROM pg_temp.review_requests")).mappings().one()

    def run_stage(self, handler, **settings):
        async def dispatch():
            async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
                config = worker_settings(**settings)
                return await ReviewDispatcher(self.session_factory, config, ReviewHTTP(config, client)).run_once()

        return asyncio.run(dispatch())

    @staticmethod
    def analyzed(request, report, **overrides):
        job = json.loads(request.content)
        return httpx2.Response(200, json={
            **{key: job[key] for key in ("review_request_id", "document_id", "editorial_version")},
            "report": report, **overrides,
        })

    def forward_callback(self, request, accepted):
        self.assertEqual(request.url.path, f"/api/v1/documents/{accepted['document_id']}/review-report")
        self.assertEqual(request.headers["Authorization"], f"Bearer {test_review_workflow.CALLBACK_TOKEN}")
        self.assertEqual(request.headers["Review-Request-Id"], accepted["request_id"])
        self.assertEqual(request.headers["Review-Version"], accepted["editorial_version"])
        response = self.callback(accepted, json.loads(request.content), key=request.headers["Idempotency-Key"])
        return httpx2.Response(response.status_code, content=response.content)

    def test_structural_snapshot_and_correlated_image_can_be_dispatched(self):
        body = self.payload()
        del body["content"]
        body["canvas_blocks"] = [
            {"block_type": "HEADING", "order_index": 1, "content_payload": {"text": "Título", "level": 1}},
            {"block_type": "HEADING", "order_index": 2, "content_payload": {"text": "Histórico", "level": 3}},
            {"block_type": "PARAGRAPH", "order_index": 3, "content_payload": {"text": "Texto editorial."}},
            {"block_type": "IMAGE", "order_index": 4, "content_payload": {
                "url": "images/fixture.png", "alt": "", "decorative": True,
            }},
        ]
        response = self.client.post("/api/v1/documents", json=body, headers=self.headers)
        self.assertEqual(response.status_code, 201, response.text)
        document = response.json()
        heading_id = UUID(document["canvas_blocks"][1]["block_id"])
        self.connection.execute(update(CanvasBlockModel).where(CanvasBlockModel.block_id == heading_id)
                                .values(content_payload={"text": "", "level": 3}))
        accepted = self.accept(document)
        snapshot = self.stored()["snapshot"]
        self.assertEqual([(f["text"], f["level"]) for f in snapshot["fragments"][:2]], [("Título", 1), ("", 3)])
        image = snapshot["fragments"][3]
        self.assertEqual(image, {"block_id": document["canvas_blocks"][3]["block_id"], "block_type": "IMAGE",
                                 "order_index": 4, "alt": "", "decorative": True})
        report = self.report_body(findings=[{"code": "image_hint", "severity": "suggestion",
                                           "message": "Texto alternativo para revisar.", "block_id": image["block_id"]}])

        def analyze(request):
            self.assertEqual((request.url.port, request.url.path), (8010, "/v1/reviews"))
            self.assertEqual(request.headers["Authorization"], f"Bearer {AGENT_TOKEN}")
            self.assertEqual(json.loads(request.content)["snapshot"], snapshot)
            return self.analyzed(request, report)

        self.assertTrue(self.run_stage(analyze))
        staged = self.stored()
        self.assertEqual((staged["pending_report"], staged["delivery_attempts"]), (report, 0))
        self.assertEqual(self.count("review_reports"), 0)
        self.assertTrue(self.run_stage(lambda req: self.forward_callback(req, accepted)))
        projected = ReviewReportSchema.model_validate(self.fetch(document).json()["latest_review"])
        self.assertEqual(projected.model_dump(mode="json", exclude_none=True), report)
        self.assertEqual(self.stored()["dispatch_status"], "delivered")
        self.assertFalse(self.run_stage(lambda _: self.fail("No queda trabajo.")))

    def test_lost_callback_response_replays_same_report_even_after_receipt_expires(self):
        document = self.seed_document()
        accepted = self.accept(document)
        report = self.report_body()
        self.run_stage(lambda req: self.analyzed(req, report))
        staged = self.stored()

        def lose_response(request):
            self.assertEqual(self.forward_callback(request, accepted).status_code, 200)
            raise httpx2.ReadError("respuesta sintética perdida")

        self.run_stage(lose_response)
        waiting = self.stored()
        self.assertEqual((waiting["dispatch_status"], waiting["dispatch_error"]), ("pending", "callback_transport_error"))
        self.assertEqual(self.count("review_reports"), 1)
        self.connection.execute(text("UPDATE pg_temp.review_idempotency SET expires_at = clock_timestamp() - interval '1 second'"))
        self.connection.execute(text("UPDATE pg_temp.review_requests SET next_attempt_at = clock_timestamp() - interval '1 second'"))

        def replay(request):
            self.assertEqual(request.headers["Idempotency-Key"], staged["callback_key"])
            self.assertEqual(json.loads(request.content), staged["pending_report"])
            return self.forward_callback(request, accepted)

        self.run_stage(replay)
        self.assertEqual((self.stored()["dispatch_status"], self.stored()["delivery_attempts"]), ("delivered", 2))
        self.assertEqual(self.count("review_reports"), 1)
        self.assertEqual(self.fetch(document).json()["latest_review"], report)

    def test_transient_backoff_then_exhaustion(self):
        self.accept(self.seed_document())
        for expected_attempt in (1, 2, 3):
            self.assertTrue(self.run_stage(lambda _: httpx2.Response(503), review_max_attempts=3))
            row = self.stored()
            self.assertEqual((row["analysis_attempts"], row["dispatch_error"]), (expected_attempt, "agent_http_503"))
            if expected_attempt < 3:
                self.assertEqual(row["dispatch_status"], "pending")
                seconds = (row["next_attempt_at"] - datetime.now(timezone.utc)).total_seconds()
                self.assertGreater(seconds, 2 ** expected_attempt - 1)
                self.assertLessEqual(seconds, 2 ** expected_attempt)
                self.assertFalse(self.run_stage(lambda _: self.fail("El encargo aún no está listo.")))
                self.connection.execute(text("UPDATE pg_temp.review_requests SET next_attempt_at = clock_timestamp()"))
        self.assertEqual(self.stored()["dispatch_status"], "failed")
        self.assertEqual(self.count("review_reports"), 0)

    def test_permanent_agent_error_does_not_retry(self):
        self.accept(self.seed_document())
        self.run_stage(lambda _: httpx2.Response(401, content=b"dato que no se persiste"))
        row = self.stored()
        self.assertEqual((row["dispatch_status"], row["analysis_attempts"], row["dispatch_error"]),
                         ("failed", 1, "agent_http_401"))
        self.assertFalse(self.run_stage(lambda _: self.fail("No debe reintentar.")))

    def test_total_http_timeout_is_retryable(self):
        self.accept(self.seed_document())

        async def slow(_request):
            await asyncio.sleep(1)
            return httpx2.Response(200)

        self.run_stage(slow, review_http_timeout_seconds=0.02)
        row = self.stored()
        self.assertEqual((row["dispatch_status"], row["analysis_attempts"], row["dispatch_error"]),
                         ("pending", 1, "agent_timeout"))
        self.assertIsNotNone(row["next_attempt_at"])

    def test_agent_correlation_and_unknown_blocks_are_permanent(self):
        cases = [
            ({"document_id": str(uuid7())}, self.report_body(), "agent_correlation_mismatch"),
            ({}, self.report_body(findings=[{"code": "invalid", "severity": "error", "message": "Inválido",
                                             "block_id": str(uuid7())}]), "agent_unknown_block"),
        ]
        for index, (overrides, report, code) in enumerate(cases):
            with self.subTest(code=code):
                self.accept(self.seed_document(slug=f"correlacion-{index}"))
                self.run_stage(lambda req: self.analyzed(req, report, **overrides))
                row = self.connection.execute(text(
                    "SELECT dispatch_status, dispatch_error FROM pg_temp.review_requests "
                    "ORDER BY requested_at DESC LIMIT 1"
                )).one()
                self.assertEqual(tuple(row), ("failed", code))
        self.assertEqual(self.count("review_reports"), 0)

    def test_unexplained_callback_conflict_is_not_a_success(self):
        self.accept(self.seed_document())
        self.run_stage(lambda req: self.analyzed(req, self.report_body()))
        self.run_stage(lambda _: httpx2.Response(409))
        self.assertEqual((self.stored()["dispatch_status"], self.stored()["dispatch_error"]), ("failed", "callback_http_409"))
        self.assertEqual(self.count("review_reports"), 0)

    def test_edit_during_delivery_makes_callback_late_and_cancels_dispatch(self):
        document = self.seed_document()
        accepted = self.accept(document)
        self.run_stage(lambda req: self.analyzed(req, self.report_body()))

        def late_callback(request):
            self.assertEqual(self.put_document(document, title="Texto editado").status_code, 200)
            response = self.forward_callback(request, accepted)
            self.assertEqual(response.status_code, 409)
            return response

        self.run_stage(late_callback)
        self.assertEqual(self.stored()["dispatch_status"], "cancelled")
        self.assertIsNone(self.fetch(document).json()["latest_review"])
        self.assertEqual(self.count("review_reports"), 0)

    def test_another_accepted_review_during_analysis_marks_result_obsolete(self):
        document = self.seed_document()
        accepted = self.accept(document)
        original = self.report_body(findings=[])

        def competing_callback(request):
            self.assertEqual(self.callback(accepted, original).status_code, 200)
            return self.analyzed(request, self.report_body())

        self.run_stage(competing_callback)
        self.assertEqual(self.stored()["dispatch_status"], "obsolete")
        self.assertIsNone(self.stored()["pending_report"])
        self.assertEqual(self.fetch(document).json()["latest_review"], original)


class ReviewLeaseTests(PostgreSQLTestCase):
    def test_competitors_skip_live_lease_and_recover_expired_lease_with_fencing(self):
        schema = f"review_dispatch_{uuid7().hex}"

        def drop_schema():
            with self.engine.begin() as connection:
                connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))

        with self.engine.begin() as connection:
            connection.execute(text(f"CREATE SCHEMA {schema}"))
            connection.execute(text(f"CREATE TABLE {schema}.review_requests "
                                    "(LIKE public.review_requests INCLUDING ALL)"))
        self.addCleanup(drop_schema)
        isolated = create_engine(TEST_DATABASE_URL, connect_args={"options": f"-csearch_path={schema}"})
        self.addCleanup(isolated.dispose)
        sessions = sessionmaker(bind=isolated, expire_on_commit=False, autoflush=False)
        request_id = uuid7()
        with sessions.begin() as session:
            session.add(ReviewRequestModel(request_id=request_id, document_id=uuid7(), editorial_version="a" * 64,
                                           snapshot={"fragments": []}, requested_at=datetime.now(timezone.utc)))
        old_report = {"report_id": str(uuid7())}
        new_report = {"report_id": str(uuid7())}

        async def compete():
            started = asyncio.Event()
            release = asyncio.Event()

            async def interrupted(*_args):
                started.set()
                await release.wait()
                return old_report

            stale = Mock(analyze=AsyncMock(side_effect=interrupted))
            fresh = Mock(analyze=AsyncMock(return_value=new_report))
            first = asyncio.create_task(ReviewDispatcher(sessions, worker_settings(), stale).run_once())
            try:
                await asyncio.wait_for(started.wait(), timeout=2)
                other = ReviewDispatcher(sessions, worker_settings(), fresh)
                self.assertFalse(await other.run_once())
                with sessions.begin() as session:
                    session.execute(update(ReviewRequestModel).values(lease_until=text("clock_timestamp() - interval '1 second'")))
                self.assertTrue(await other.run_once())
                fresh.analyze.assert_awaited_once()
            finally:
                release.set()
                await first

        asyncio.run(compete())
        with sessions() as session:
            row = session.scalar(select(ReviewRequestModel))
            self.assertEqual((row.pending_report, row.analysis_attempts, row.lease_token), (new_report, 2, None))
            self.assertEqual(row.callback_key, f"review-{new_report['report_id']}")
