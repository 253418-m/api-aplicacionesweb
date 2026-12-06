"""Entrega durable, revisiones compartidas y activación con PostgreSQL real."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import AsyncMock, patch
from uuid import UUID
from zipfile import ZipFile, ZipInfo

import asyncio
from fastapi.testclient import TestClient
import httpx2
from sqlalchemy import event, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from uuid6 import uuid7

from app.api.dependencies.auth import get_current_admin
from app.api.v1.endpoints.documents import get_document_service
from app.core.delivery_config import DeliverySettings
from app.core.exceptions import BusinessRuleViolation, DomainConflict
from app.infrastructure.database.base import Base
from app.infrastructure.database.models import DeliveryDestination, DeliveryOperation, ReviewIdempotencyModel, TemplateModel
from app.infrastructure.delivery_http import DeliveryError
from app.infrastructure.local_promotion import LocalPromotion
from app.infrastructure.vercel_release import MARKER, pack, visible
from app.main import app
from app.schemas.delivery import ActiveRelease, ArtifactFile, BuildAccepted, RemoteArtifact, RemoteBuild, SourcePolicy
from app.schemas.document import DocumentCreateRequest, DocumentPublishRequest, DocumentUpdateRequest
from app.schemas.review import ReviewReportSchema
from app.services.delivery_queue import DeliveryQueue, DeliveryUnavailable
from app.services.delivery_worker import DeliveryWorker
from app.services.document_service import DocumentService, DocumentStorageUnavailable
from app.services.idempotency import IdempotencyKey, PostIdempotency
from app.services.review_service import ReviewService
from tests.postgresql import PostgreSQLTestCase


SOURCE = "a" * 64
CSS = b"body { color: navy }"
HISTORY = "/posts/historico/"


def artifact_for(payload, build_id, malicious=None):
    routes = [HISTORY, *(item["canonical_path"] for item in payload["manifest"]["documents"])]
    links = "".join(f'<a href="{route}index.html">{route}</a>' for route in routes).encode()
    files = {
        "index.html": b"<html>Inicio</html>", "about.html": b"<html>Autor</html>",
        "proyectos/puravida/index.html": b"<html>PuraVida</html>", "posts/index.html": links,
        "styles.css": CSS, **{route[1:] + "index.html": b"<html>Articulo</html>" for route in routes},
        "listings.json": json.dumps([{"listing": "/posts/index.html", "items": routes}]).encode(),
        "search.json": json.dumps([{"href": route} for route in routes]).encode(),
    }
    output = BytesIO()
    inventory = []
    with ZipFile(output, "w") as archive:
        for path, data in files.items():
            archive.writestr(path, data)
            inventory.append(ArtifactFile(path=path, sha256=sha256(data).hexdigest(), size=len(data)))
        if malicious is not None:
            archive.writestr(malicious, b"fixture")
            inventory.append(ArtifactFile(path=malicious.filename, sha256=sha256(b"fixture").hexdigest(), size=7))
    raw = output.getvalue()
    manifest = RemoteArtifact(build_id=build_id, manifest_revision=payload["manifest_revision"], source_revision=SOURCE,
                              archive_sha256=sha256(raw).hexdigest(), files=inventory)
    return manifest, raw


class SiteDeliveryTests(PostgreSQLTestCase):
    def setUp(self):
        super().setUp()
        schema = f"site_delivery_{uuid7().hex}"
        with self.engine.begin() as connection:
            connection.execute(text(f"CREATE SCHEMA {schema}"))
            Base.metadata.create_all(connection.execution_options(schema_translate_map={None: schema}))
        self.addCleanup(self.drop_schema, schema)
        self.sessions = sessionmaker(
            self.engine.execution_options(schema_translate_map={None: schema}), autoflush=False, expire_on_commit=False,
        )
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve() / "promotion"
        self.settings = DeliverySettings(
            delivery_generator_url="http://127.0.0.1:8015",
            delivery_generator_token="synthetic-service-token-for-test-only",
            delivery_source_revision=SOURCE, delivery_local_root=self.root,
        )
        self.policy = SourcePolicy(source_revision=SOURCE, reserved_routes=[HISTORY],
                                   asset_digests={"styles.css": sha256(CSS).hexdigest()})
        self.http = AsyncMock()
        self.http.source_policy.return_value = self.policy
        self.promoter = LocalPromotion(self.root)
        self.worker = DeliveryWorker(self.sessions, self.settings, self.http, self.promoter)
        self.service = DocumentService(self.sessions, DeliveryQueue(self.settings))
        self.template = uuid7()
        self.actor = uuid7()
        with self.sessions.begin() as session:
            session.add(DeliveryDestination(deployment_key="shared-quarto"))
            session.add(TemplateModel(template_id=self.template, name="Fixture", target_type="POST",
                                      is_default=True, allow_published_edit=True, metadata_contract=[],
                                      layout_structure={"fixture": True}, created_at=datetime.now(timezone.utc)))
        asyncio.run(self.worker.preflight())

    def drop_schema(self, schema):
        with self.engine.begin() as connection:
            connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))

    def draft(self, slug="gestionado"):
        return self.service.create_document(DocumentCreateRequest(
            title="Fixture", slug=slug, template_id=self.template, content_type="POST",
            metadata_values={}, content="# Artículo ficticio",
        ))

    def edit(self, document, content):
        return DocumentUpdateRequest(title=document.title, slug=document.slug, template_id=self.template,
                                     content=content, metadata_values={})

    def operations(self):
        with self.sessions() as session:
            return list(session.scalars(select(DeliveryOperation).order_by(DeliveryOperation.manifest_revision)))

    def test_rejects_empty_code_before_accepting_publication(self):
        draft = self.service.create_document(DocumentCreateRequest(
            title="Ejemplo vacío", slug="codigo-vacio", template_id=self.template, content_type="POST",
            metadata_values={}, canvas_blocks=[{"block_type": "CODE", "order_index": 1, "content_payload": {"code": ""}}],
        ))
        with self.assertRaisesRegex(BusinessRuleViolation, "código vacíos"):
            self.service.publish_document(draft.document_id)
        self.assertEqual(self.service.get_document(draft.document_id).status, "BORRADOR")
        self.assertEqual(self.operations(), [])

    def test_retry_copies_authorized_snapshot_keeps_failure_and_uses_new_revision(self):
        draft = self.draft()
        self.service.publish_document(draft.document_id)
        failed = self.operations()[0]
        self.http.submit.side_effect = DeliveryError("generator_http_422")
        self.assertTrue(self.step())
        queue = DeliveryQueue(self.settings)
        with self.sessions.begin() as session:
            replacement = queue.retry(session, failed.operation_id)
        original, latest = self.operations()
        self.assertEqual(original.delivery_state, "FAILED")
        self.assertEqual(latest.manifest_revision, original.manifest_revision + 1)
        self.assertEqual(latest.payload["manifest"], original.payload["manifest"])
        self.assertEqual(latest.operation_id, replacement.operation_id)
        with self.sessions.begin() as session, self.assertRaises(DomainConflict):
            queue.retry(session, failed.operation_id)

    def due(self, operation):
        with self.sessions.begin() as session:
            row = session.get(DeliveryOperation, operation)
            row.next_attempt_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
            if row.lease_token is not None:
                row.lease_until = row.next_attempt_at

    def step(self, worker=None):
        return asyncio.run((worker or self.worker).run_once())

    def prepare(self, operation, worker=None):
        build = uuid7()
        manifest, zip_bytes = artifact_for(operation.payload, build)
        self.http.submit.return_value = BuildAccepted(build_id=build, operation_id=operation.operation_id,
                                                      manifest_revision=operation.manifest_revision, status="QUEUED")
        self.http.status.return_value = RemoteBuild(
            build_id=build, operation_id=operation.operation_id,
            deployment_key="shared-quarto", site_key="personal-blog", manifest_revision=operation.manifest_revision,
            source_revision=SOURCE, status="SUCCEEDED", attempts=1, max_attempts=3, error_code=None,
            artifact_sha256=manifest.archive_sha256, updated_at=datetime.now(timezone.utc),
        )
        self.http.artifact.return_value = manifest, zip_bytes
        self.assertTrue(self.step(worker))
        self.assertTrue(self.step(worker))

    def test_vercel_worker_waits_for_public_bytes_and_recovers(self):
        from app.cli import vercel_release

        settings = self.settings.model_copy(update={"delivery_public_origin": "https://public.example"})
        worker = DeliveryWorker(self.sessions, settings, self.http, self.promoter)
        self.service = DocumentService(self.sessions, DeliveryQueue(settings))
        asyncio.run(worker.preflight())
        doc = self.draft()
        self.service.publish_document(doc.document_id)
        operation = self.operations()[0]
        build = uuid7()
        manifest, archive = artifact_for(operation.payload, build)
        release = ActiveRelease(operation_id=operation.operation_id, revision=operation.manifest_revision,
                                sha256=manifest.archive_sha256)
        self.promoter.prepare(release, manifest, archive, operation.payload, self.policy)
        with self.sessions.begin() as session:
            row = session.get(DeliveryOperation, operation.operation_id)
            row.build_id, row.build_state, row.artifact_sha256 = build, "SUCCEEDED", release.sha256
        output = self.root.parent / "vercel-output"
        pack(self.promoter, release, output)
        static = output / ".vercel" / "output" / "static"
        self.assertEqual(ActiveRelease.model_validate_json((static / MARKER).read_bytes()), release)
        self.assertFalse((static / "manifest.json").exists())

        mode = "stale"

        def handle(request):
            name = request.url.path.lstrip("/")
            if not name or name.endswith("/"):
                name += "index.html"
            file = static / name
            if name == MARKER and mode == "stale":
                return httpx2.Response(200, content=release.model_copy(update={"sha256": "a" * 64}).model_dump_json())
            if name == "posts/index.html" and mode == "corrupt":
                return httpx2.Response(200, content=b"incorrecto")
            return httpx2.Response(200, content=file.read_bytes()) if file.is_file() else httpx2.Response(404)

        async def verify(_client, origin, promotion, candidate, payload):
            async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as simulated:
                return await visible(simulated, origin, promotion, candidate, payload)

        competing = self.draft("otra-revision")
        with patch.object(vercel_release, "SessionLocal", self.sessions):
            vercel_release.candidate(settings, release.revision, "hold")
            with self.assertRaises(DeliveryUnavailable):
                self.service.publish_document(competing.document_id)
            self.assertEqual(self.service.get_document(competing.document_id).status, "BORRADOR")
            with self.assertRaises(DeliveryError):
                vercel_release.candidate(settings, release.revision, "resume")

        with patch("app.services.delivery_worker.visible", new=verify):
            for mode in ("stale", "corrupt"):
                self.assertTrue(self.step(worker))
                self.assertIsNone(self.promoter.current())
                self.assertEqual(self.operations()[0].delivery_state, "PENDING")
                self.due(operation.operation_id)
            mode = "confirmed"
            self.assertTrue(self.step(worker))
        self.assertEqual(self.promoter.current(), release)
        self.assertEqual(self.operations()[0].delivery_state, "LIVE")
        with patch.object(vercel_release, "SessionLocal", self.sessions):
            vercel_release.candidate(settings, release.revision, "resume")
        self.service.publish_document(competing.document_id)
        self.assertEqual(self.operations()[1].manifest_revision, release.revision + 1)

    def test_rebind_import_preserves_history_and_requires_expected_cursors(self):
        from app.cli import vercel_release

        doc = self.draft()
        self.service.publish_document(doc.document_id)
        operation = self.operations()[0]
        self.prepare(operation)
        self.assertTrue(self.step())
        settings = self.settings.model_copy(update={
            "app_env": "production", "delivery_public_origin": "https://public.example",
            "delivery_local_root": self.root.parent / "production",
        })
        with patch.object(vercel_release, "SessionLocal", self.sessions), \
                patch.object(vercel_release, "GeneratorHTTP", return_value=self.http):
            with self.assertRaises(DeliveryError):
                asyncio.run(vercel_release.rebind(settings, 2, 1))
            asyncio.run(vercel_release.rebind(settings, 1, 1))
        with self.sessions() as session:
            destination = session.get(DeliveryDestination, "shared-quarto")
            self.assertEqual((destination.desired_revision, destination.public_revision), (1, 0))
            self.assertIsNone(destination.public_operation_id)
            self.assertEqual(destination.binding, settings.binding)
        self.assertEqual(self.operations()[0].delivery_state, "LIVE")
        self.assertIsNotNone(self.promoter.current())

    def test_source_rebind_simulation_rejections_and_recovery(self):
        from app.cli import vercel_release

        settings = self.settings.model_copy(update={"delivery_public_origin": "https://public.example"})
        next_source = "b" * 64
        target = settings.model_copy(update={"delivery_source_revision": next_source})
        worker = DeliveryWorker(self.sessions, settings, self.http, self.promoter)
        asyncio.run(worker.preflight())
        self.service = DocumentService(self.sessions, DeliveryQueue(settings))
        doc = self.draft()
        self.service.publish_document(doc.document_id)
        operation = self.operations()[0]
        self.prepare(operation, worker)
        with patch("app.services.delivery_worker.visible", new_callable=AsyncMock, return_value=True):
            self.assertTrue(self.step(worker))
        active = self.promoter.current()

        def binding():
            with self.sessions() as session:
                return session.get(DeliveryDestination, "shared-quarto").binding

        def generator(config, _client):
            policy = self.policy if config.delivery_source_revision == SOURCE else new_policy
            return AsyncMock(**{"source_policy.return_value": policy})

        def transition(origin=settings, source=next_source, revision=1, *, apply=True):
            return asyncio.run(vercel_release.rebind_source(origin, source, revision, apply=apply))

        new_policy = self.policy.model_copy(update={"source_revision": next_source})
        with patch.object(vercel_release, "SessionLocal", self.sessions), \
                patch.object(vercel_release, "GeneratorHTTP", side_effect=generator), \
                patch.object(vercel_release, "verify", new_callable=AsyncMock, return_value=True) as verify:
            self.assertEqual(transition(apply=False), active)
            self.assertEqual(binding(), settings.binding)
            with self.assertRaisesRegex(DeliveryError, "rebind_state_changed"):
                transition(revision=2)
            hold = self.root / "publication-hold.json"
            hold.touch()
            with self.assertRaisesRegex(DeliveryError, "rebind_publication_held"):
                transition()
            hold.unlink()
            with self.sessions.begin() as session:
                session.get(DeliveryOperation, operation.operation_id).delivery_state = "PENDING"
            with self.assertRaisesRegex(DeliveryError, "rebind_delivery_in_progress"):
                transition()
            with self.sessions.begin() as session:
                session.get(DeliveryOperation, operation.operation_id).delivery_state = "LIVE"
            compatible = new_policy
            new_policy = compatible.model_copy(update={"asset_digests": {"styles.css": "d" * 64}})
            with self.assertRaisesRegex(DeliveryError, "rebind_source_policy_changed"):
                transition()
            new_policy = compatible
            with self.sessions.begin() as session:
                session.get(DeliveryOperation, operation.operation_id).artifact_sha256 = "c" * 64
            with self.assertRaisesRegex(DeliveryError, "rebind_active_release_mismatch"):
                transition()
            with self.sessions.begin() as session:
                session.get(DeliveryOperation, operation.operation_id).artifact_sha256 = active.sha256
            verify.return_value = False
            with self.assertRaisesRegex(DeliveryError, "rebind_public_release_mismatch"):
                transition()
            verify.return_value = True

            def fail_commit(session):
                session.flush()
                raise SQLAlchemyError("simulated commit failure")

            event.listen(self.sessions, "before_commit", fail_commit, once=True)
            with self.assertRaisesRegex(SQLAlchemyError, "simulated commit failure"):
                transition()
            self.assertEqual(binding(), settings.binding)
            transition()
            self.assertEqual(binding(), target.binding)
            with self.assertRaisesRegex(DeliveryError, "delivery_binding_changed"):
                asyncio.run(worker.preflight())
            asyncio.run(DeliveryWorker(self.sessions, target, self.http, self.promoter).preflight())
            transition(target, SOURCE)
            self.assertEqual(binding(), settings.binding)
        self.assertEqual(self.promoter.current(), active)
        self.assertEqual([row.payload for row in self.operations()], [operation.payload])
        self.assertEqual(self.service.get_document(doc.document_id).status, "PUBLICADO")

    def test_receipt_failure_rolls_back_snapshot_state_and_outbox(self):
        doc = self.draft()
        key = IdempotencyKey(self.actor, "create")
        with patch.object(PostIdempotency, "save", side_effect=SQLAlchemyError("fixture")), \
                self.assertRaises(DocumentStorageUnavailable):
            self.service.publish_document(doc.document_id, key=key)
        self.assertEqual(self.service.get_document(doc.document_id).status, "BORRADOR")
        self.assertEqual(self.operations(), [])
        accepted = self.service.publish_document(doc.document_id, key=key)
        self.assertEqual(accepted.status_code, 202)
        self.assertEqual(len(self.operations()), 1)

    def test_lost_postgresql_commit_ack_preserves_one_operation_and_receipt(self):
        doc = self.draft()
        key = IdempotencyKey(self.actor, "commit")
        commit = self.engine.dialect.do_commit

        def lost_ack(connection):
            commit(connection)
            raise SQLAlchemyError("fixture lost commit acknowledgment")

        with patch.object(self.engine.dialect, "do_commit", lost_ack), self.assertRaises(DocumentStorageUnavailable):
            self.service.publish_document(doc.document_id, key=key)
        replay = self.service.publish_document(doc.document_id, key=key)
        self.assertEqual(replay.status_code, 202)
        self.assertEqual(json.loads(replay.body)["operation_id"], str(self.operations()[0].operation_id))
        with self.sessions() as session:
            self.assertEqual(len(list(session.scalars(select(ReviewIdempotencyModel)))), 1)
        self.assertEqual(len(self.operations()), 1)

    def test_http_edit_replay_archive_and_status_preserve_editorial_contract(self):
        with patch.dict(app.dependency_overrides, {
            get_document_service: lambda: self.service, get_current_admin: lambda: type("Admin", (), {"user_id": self.actor})(),
        }), patch("app.api.v1.endpoints.operations.SessionLocal", self.sessions), TestClient(app) as client:
            doc = self.draft()
            path = f"/api/v1/documents/{doc.document_id}"
            headers = {"Idempotency-Key": "publicacion"}
            published = client.post(path + "/publish", headers=headers)
            self.assertEqual(published.status_code, 202, published.text)
            self.assertEqual(published.content, client.post(path + "/publish", headers=headers).content)
            first = published.json()
            operation = client.get(f"/api/v1/operations/{first['operation_id']}").json()
            self.assertEqual((operation["editorial_status"], operation["delivery_state"]), ("PUBLICADO", "PENDING"))
            body = self.edit(doc, "Editado").model_dump(mode="json", exclude_unset=True)
            response = client.put(path, headers=headers, json=body)
            self.assertEqual(response.status_code, 202, response.text)
            self.assertEqual(response.content, client.put(path, headers=headers, json=body).content)
            self.assertEqual(client.put(path, headers=headers, json={**body, "content": "Conflicto"}).status_code, 409)
            no_change = client.put(path, json=body)
            self.assertEqual(no_change.status_code, 200)
            self.assertNotIn("operation_id", no_change.json())
            archived = client.post(path + "/archive", headers=headers)
            self.assertEqual(archived.status_code, 200, archived.text)
            self.assertEqual(archived.json()["delivery_state"], "PENDING")
            self.assertEqual(archived.content, client.post(path + "/archive", headers=headers).content)
            self.assertEqual(response.content, client.put(path, headers=headers, json=body).content)
        original, edit, withdrawal = self.operations()
        self.assertEqual([item.manifest_revision for item in (original, edit, withdrawal)], [1, 2, 3])
        old_snapshot, = original.payload["manifest"]["documents"]
        new_snapshot, = edit.payload["manifest"]["documents"]
        self.assertEqual(old_snapshot["frozen_template"], new_snapshot["frozen_template"])
        self.assertNotEqual(old_snapshot["editorial_version"], new_snapshot["editorial_version"])
        self.assertEqual(withdrawal.payload["manifest"]["documents"], [])

    def test_invalid_settings_and_reserved_history_reject_before_acceptance(self):
        doc = self.draft("historico")
        with self.assertRaises(DeliveryUnavailable):
            DocumentService(self.sessions).publish_document(doc.document_id)
        with self.assertRaisesRegex(DomainConflict, "reservada"):
            self.service.publish_document(doc.document_id)
        self.assertEqual(self.service.get_document(doc.document_id).status, "BORRADOR")
        self.assertEqual(self.operations(), [])

    def test_publish_with_findings_requires_current_report_and_rejects_late_callback(self):
        doc = self.draft()
        reviews = ReviewService(self.sessions)
        request = reviews.submit(doc.document_id, self.actor, "submit", monotonic() + 10)
        report = ReviewReportSchema(report_id=uuid7(), findings=[{"line": 1, "issue": "Revisar texto"}],
                                    audited_at=datetime.now(timezone.utc))
        reviews.receive(doc.document_id, request.request_id, request.editorial_version,
                        report, "callback", monotonic() + 10)
        with self.assertRaises(DomainConflict):
            self.service.publish_document(doc.document_id, DocumentPublishRequest(
                override_review_warnings=True, review_report_id=uuid7(),
            ))
        self.assertEqual(self.service.get_document(doc.document_id).status, "EN_REVISION")
        self.assertEqual(self.operations(), [])
        published = self.service.publish_document(doc.document_id, DocumentPublishRequest(
            override_review_warnings=True, review_report_id=report.report_id,
        ))
        operation, = self.operations()
        self.assertEqual(operation.operation_id, published.operation_id)
        self.assertEqual(published.latest_review.report_id, report.report_id)
        with self.assertRaises(DomainConflict):
            reviews.receive(doc.document_id, request.request_id, request.editorial_version,
                            report.model_copy(update={"report_id": uuid7()}), "late", monotonic() + 10)

    def test_concurrent_editorial_operations_include_all_documents_and_one_claim(self):
        docs = (self.draft("primero"), self.draft("segundo"))
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda doc: self.service.publish_document(doc.document_id), docs))
            self.assertEqual(len({item.operation_id for item in responses}), 2)
            leases = list(pool.map(lambda _: self.worker._claim(), range(2)))
        old, latest = self.operations()
        self.assertEqual(old.delivery_state, "SUPERSEDED")
        self.assertEqual([lease.operation_id for lease in leases if lease], [latest.operation_id])
        self.assertEqual([item["slug"] for item in latest.payload["manifest"]["documents"]], ["primero", "segundo"])

    def test_lost_generator_response_reuses_operation_and_fences_expired_token(self):
        operation = self.service.publish_document(self.draft().document_id).operation_id
        build = uuid7()
        accepted = BuildAccepted(build_id=build, operation_id=operation, manifest_revision=1, status="QUEUED")
        self.http.submit.side_effect = [DeliveryError("generator_timeout", retryable=True), accepted]
        self.assertTrue(self.step())
        self.assertEqual(self.operations()[0].error_code, "generator_timeout")
        self.due(operation)
        self.assertTrue(self.step(DeliveryWorker(self.sessions, self.settings, self.http, self.promoter)))
        self.assertEqual(self.http.submit.await_args_list[0], self.http.submit.await_args_list[1])
        self.assertEqual(self.operations()[0].build_id, build)
        expired = self.worker._claim()
        self.due(operation)
        new = self.worker._claim()
        self.worker._checkpoint(expired, error=DeliveryError("obsolete_error"))
        self.assertNotEqual(expired.token, new.token)
        self.assertIsNone(self.operations()[0].error_code)

    def test_recovery_before_and_after_activation_preserves_latest_public_release(self):
        doc = self.draft()
        self.service.publish_document(doc.document_id)
        original, = self.operations()
        self.prepare(original)
        self.assertTrue(self.step())
        self.assertEqual(self.promoter.current().revision, 1)

        self.service.update_document(doc.document_id, self.edit(doc, "Versión dos"))
        second = self.operations()[-1]
        self.prepare(second)
        with patch.object(self.promoter, "activate", side_effect=OSError("fixture before rename")):
            self.assertTrue(self.step())
        self.assertEqual(self.promoter.current().revision, 1)
        self.due(second.operation_id)

        activate = self.promoter.activate

        def crash_after_rename(release):
            activate(release)
            raise RuntimeError("fixture after rename, before database commit")

        with patch.object(self.promoter, "activate", side_effect=crash_after_rename), self.assertRaises(RuntimeError):
            self.step()
        self.assertEqual(self.promoter.current().revision, 2)
        self.assertEqual(self.operations()[1].delivery_state, "PENDING")

        self.service.archive_document(doc.document_id)
        third = self.operations()[-1]
        self.prepare(third)
        self.assertTrue(self.step())
        self.assertEqual([row.delivery_state for row in self.operations()], ["LIVE", "LIVE", "WITHDRAWN"])
        self.assertEqual(self.promoter.current().revision, 3)
        site = self.promoter.versions / self.promoter.current().directory / "www"
        self.assertFalse((site / "posts" / doc.slug / "index.html").exists())
        for name in ("posts/index.html", "listings.json", "search.json"):
            self.assertNotIn(f"/posts/{doc.slug}/", (site / name).read_text(encoding="utf-8"))
        old_release = ActiveRelease(operation_id=second.operation_id, revision=2, sha256=self.operations()[1].artifact_sha256)
        with self.assertRaisesRegex(DeliveryError, "obsolete_release"):
            self.promoter.activate(old_release)
        self.assertEqual(self.promoter.current().revision, 3)

    def test_reconciliation_rejects_active_digest_that_disagrees_with_postgresql(self):
        self.service.publish_document(self.draft().document_id)
        operation, = self.operations()
        self.prepare(operation)
        self.assertTrue(self.step())
        release = self.promoter.current()
        inconsistent = release.model_copy(update={"sha256": "0" * 64}).model_dump_json()
        self.promoter.pointer.write_text(inconsistent, encoding="utf-8")
        marker = self.promoter.versions / release.directory / "verified.json"
        marker.write_text(inconsistent, encoding="utf-8")
        with self.assertRaisesRegex(DeliveryError, "unrecognized_active_release"):
            self.step()
        saved, = self.operations()
        self.assertEqual((saved.delivery_state, saved.artifact_sha256), ("LIVE", release.sha256))

    def test_managed_landing_and_post_share_the_manifest(self):
        from app.cli.seed_landings import _SEEDS

        with self.sessions.begin() as session:
            landing_template = TemplateModel(
                template_id=uuid7(), name="Landing de prueba", target_type="LANDING", is_default=False,
                allow_published_edit=True, metadata_contract=[], layout_structure={"public_layout": "product-v1"},
                created_at=datetime.now(timezone.utc),
            )
            session.add(landing_template)
        blocks = _SEEDS["cms-product"][3]
        landing = self.service.create_document(DocumentCreateRequest.model_validate({
            "title": "Landing de prueba", "slug": "producto", "template_id": str(landing_template.template_id),
            "content_type": "LANDING", "site_key": "cms-product", "metadata_values": {},
            "canvas_blocks": [{"order_index": i, "block_type": kind, "content_payload": data}
                              for i, (kind, data) in enumerate(blocks, 1)],
        }))
        self.service.publish_document(landing.document_id)
        self.service.publish_document(self.draft().document_id)
        first, second = self.operations()
        self.assertEqual(first.payload["target"]["canonical_path"], "/cms/")
        self.assertEqual({doc["canonical_path"] for doc in second.payload["manifest"]["documents"]},
                         {"/cms/", "/posts/gestionado/"})
        self.service.archive_document(landing.document_id)
        self.assertEqual([doc["canonical_path"] for doc in self.operations()[-1].payload["manifest"]["documents"]],
                         ["/posts/gestionado/"])

    def test_if_match_does_not_overwrite_a_newer_draft(self):
        draft = self.draft()
        tag = f'"{draft.updated_at.isoformat()}"'
        current = self.service.update_document(draft.document_id, self.edit(draft, "Edición actual"), if_match=tag)
        self.assertNotEqual(current.updated_at, draft.updated_at)
        with self.assertRaisesRegex(DomainConflict, "documento cambió"):
            self.service.update_document(draft.document_id, self.edit(draft, "Edición antigua"), if_match=tag)
        self.assertEqual(self.service.get_document(draft.document_id).content, "Edición actual")
        self.assertEqual(self.operations(), [])

    def test_rejects_checksum_paths_symlinks_and_inventory_without_activating(self):
        self.service.publish_document(self.draft().document_id)
        operation, = self.operations()
        build_id = uuid7()
        link = ZipInfo("images/link.png")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for illegal in (ZipInfo("../outside"), ZipInfo("design-spec/confidential.txt"), link, None):
            with self.subTest(illegal=illegal):
                manifest, archive = artifact_for(operation.payload, build_id, illegal)
                if illegal is None:
                    bad = manifest.files[0].model_copy(update={"sha256": "0" * 64})
                    manifest = manifest.model_copy(update={"files": [bad, *manifest.files[1:]]})
                release = ActiveRelease(operation_id=operation.operation_id, revision=1, sha256=manifest.archive_sha256)
                with self.assertRaisesRegex(DeliveryError, "invalid_artifact"):
                    self.promoter.prepare(release, manifest, archive, operation.payload, self.policy)
        self.assertIsNone(self.promoter.current())
