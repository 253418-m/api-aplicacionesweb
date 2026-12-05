"""Publicación y archivado con recibos, Quarto y PostgreSQL aislado."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from uuid6 import uuid7

from app.api.dependencies.auth import get_current_admin
from app.api.v1.endpoints.documents import get_document_service
from app.infrastructure.database.idempotency_repository import SQLAlchemyIdempotencyRepository
from app.infrastructure.database.models import AdminUserModel
from app.main import app
from app.schemas.document import DocumentCreateRequest
from app.schemas.template import TemplateCreateRequest
from tests.legacy_publication import LegacyDocumentService as DocumentService
from app.services.quarto_export import FileSystemQuartoExporter
from app.services.quarto_render import QuartoRenderError, QuartoRenderService, SubprocessQuartoRenderer
from app.services.template_service import TemplateService
from tests import test_documents, test_review_workflow, test_templates
from tests.auth_support import AUTH_USER_ID, FIXTURE_TIME, fixture_password_hash, signed_fixture_token
from tests.postgresql import PostgreSQLTestCase, TEST_DATABASE_URL


def action_path(document_id, action):
    return f"/api/v1/documents/{document_id}/{action}"


class PublicationIdempotencyTests(test_review_workflow.ReviewHTTPTestCase):
    def action(self, document, action, key="operation", *, body=None, auth=True):
        headers = dict(self.headers) if auth else {}
        if key is not None:
            headers["Idempotency-Key"] = key
        arguments = {"json": body} if body is not None else {}
        return self.client.post(action_path(document["document_id"], action), headers=headers, **arguments)

    def test_publish_and_archive_replay_exactly_after_archive_without_quarto(self):
        post = self.seed_document()
        with patch.object(self.quarto_render_service, "render_site", wraps=self.quarto_render_service.render_site) as render:
            published = self.action(post, "publish")
            archived = self.action(post, "archive")
            self.assertEqual((published.status_code, archived.status_code), (200, 200))
            after = self.fetch(post).json()
            source = self.quarto_root / "posts" / post["slug"] / "index.qmd"
            self.assertFalse(source.exists())
            for operation, initial in (("publish", published), ("archive", archived)):
                replay = self.action(post, operation)
                self.assertEqual((replay.status_code, replay.content), (200, initial.content))
            self.assertEqual(self.fetch(post).json(), after)
        self.assertEqual(render.call_count, 2)
        self.assertFalse(source.exists())

    def test_publish_key_covers_document_and_validated_payload(self):
        left = self.seed_landing(slug="izquierda")
        right = self.seed_landing(slug="derecha")
        with patch.object(self.quarto_render_service, "render_site") as render:
            first = self.action(left, "publish")
            second = self.action(right, "publish")
            self.assertEqual((first.status_code, second.status_code), (200, 200))
            self.assertNotEqual(first.content, second.content)
            self.assertFalse(first.json()["recompilation_triggered"])
            self.assertEqual(self.action(left, "publish", body={}).content, first.content)
            conflict = self.action(left, "publish", body={"override_review_warnings": True})
            self.assertEqual(conflict.status_code, 409)
            self.assertIn("otra solicitud", conflict.json()["detail"])
            self.assertNotIn("Retry-After", conflict.headers)
            self.assertEqual(self.put_document(left, title="Cambio posterior").status_code, 200)
            self.assertEqual(self.action(left, "publish").content, first.content)
        render.assert_not_called()

    def test_review_confirmation_payload_and_late_callback(self):
        pending = self.seed_landing()
        review = self.accept(pending)
        accepted_body = {"pending_review_request_id": review["request_id"]}
        self.assertEqual(self.action(pending, "publish").status_code, 409)
        published = self.action(pending, "publish", body=accepted_body)
        self.assertEqual(published.status_code, 200, published.text)
        self.assertEqual(self.callback(review, self.report_body()).status_code, 409)
        self.assertEqual(self.action(pending, "publish", body=accepted_body).content, published.content)
        self.assertIn("otra solicitud", self.action(pending, "publish").json()["detail"])

        warned = self.seed_landing(slug="con-observaciones")
        request = self.accept(warned)
        report = self.report_body()
        self.assertEqual(self.callback(request, report).status_code, 200)
        confirmed = {"review_report_id": report["report_id"], "override_review_warnings": True}
        response = self.action(warned, "publish", body=confirmed)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.action(warned, "publish", body=confirmed).content, response.content)
        changed_report = {**confirmed, "review_report_id": str(uuid7())}
        self.assertIn("otra solicitud", self.action(warned, "publish", body=changed_report).json()["detail"])

    def test_replay_requires_active_admin_and_header_remains_optional(self):
        landing = self.seed_landing()
        second_id = uuid7()
        self.connection.execute(AdminUserModel.__table__.insert().values(
            user_id=second_id, username="otro-editor-fixture", password_hash=fixture_password_hash(),
            is_active=True, created_at=FIXTURE_TIME, updated_at=FIXTURE_TIME,
        ))
        second = {"Authorization": "Bearer " + signed_fixture_token(sub=str(second_id)),
                  "Idempotency-Key": "operation"}
        for action in ("publish", "archive"):
            with self.subTest(action=action):
                self.assertEqual(self.action(landing, action, key="x" * 129).status_code, 422)
                if action == "archive":
                    self.assertEqual(self.action(landing, action, body={"extra": True}).status_code, 422)
                self.assertEqual(self.action(landing, action).status_code, 200)
                other = self.client.post(action_path(landing["document_id"], action), headers=second)
                self.assertEqual(other.status_code, 409)
                self.assertNotIn("Idempotency-Key", other.json()["detail"])
                self.assertEqual(self.action(landing, action, auth=False).status_code, 401)
                self.connection.execute(update(AdminUserModel).where(AdminUserModel.user_id == AUTH_USER_ID)
                                        .values(is_active=False))
                self.assertEqual(self.action(landing, action).status_code, 403)
                self.connection.execute(update(AdminUserModel).where(AdminUserModel.user_id == AUTH_USER_ID)
                                        .values(is_active=True))
        legacy = self.seed_landing(slug="sin-clave")
        before = self.count("review_idempotency")
        for action in ("publish", "archive"):
            self.assertEqual(self.action(legacy, action, key=None).status_code, 200)
            self.assertEqual(self.action(legacy, action, key=None).status_code, 409)
        self.assertEqual(self.count("review_idempotency"), before)

    def test_expired_receipts_use_current_state_without_rendering(self):
        post = self.seed_document()
        self.assertEqual(self.action(post, "publish").status_code, 200)
        self.assertEqual(self.action(post, "archive").status_code, 200)
        self.connection.execute(text("UPDATE review_idempotency SET expires_at=clock_timestamp()"))
        with patch.object(self.quarto_render_service, "render_site") as render:
            for action in ("publish", "archive"):
                expired = self.action(post, action)
                self.assertEqual(expired.status_code, 409)
                self.assertNotIn("Idempotency-Key", expired.json()["detail"])
        render.assert_not_called()

    def test_render_and_receipt_failures_compensate_both_actions_and_allow_retry(self):
        post = self.seed_document()
        path = self.quarto_root / "posts" / post["slug"] / "index.qmd"
        html = self.quarto_root / "docs" / "posts" / post["slug"] / "index.html"
        original = SQLAlchemyIdempotencyRepository.save_receipt

        def fail(repository, *args):
            original(repository, *args)
            raise SQLAlchemyError("fixture failure after inserting receipt")

        for action in ("publish", "archive"):
            with self.subTest(action=action):
                before = self.fetch(post).json()
                source = path.read_bytes() if path.exists() else None
                output = html.read_bytes() if html.exists() else None
                count = self.count("review_idempotency")
                with patch.object(self.quarto_render_service, "render_site", side_effect=QuartoRenderError("fixture")):
                    self.assertEqual(self.action(post, action).status_code, 500)
                self.assertEqual(self.fetch(post).json(), before)
                with patch.object(SQLAlchemyIdempotencyRepository, "save_receipt", fail):
                    self.assertEqual(self.action(post, action).status_code, 503)
                self.assertEqual(self.fetch(post).json(), before)
                self.assertEqual(path.read_bytes() if path.exists() else None, source)
                self.assertEqual(html.read_bytes() if html.exists() else None, output)
                self.assertEqual(self.count("review_idempotency"), count)
                self.assertEqual(self.action(post, action).status_code, 200)


class PublicationCommitTests(PostgreSQLTestCase):
    def setUp(self):
        super().setUp()
        schema = f"publish_fixture_{uuid7().hex}"

        def drop_schema():
            with self.engine.begin() as connection:
                connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))

        with self.engine.begin() as connection:
            connection.execute(text(f"CREATE SCHEMA {schema}"))
            for table in ("templates", "documents", "canvas_blocks", "review_requests", "review_reports",
                          "review_idempotency"):
                connection.execute(text(f"CREATE TABLE {schema}.{table} (LIKE public.{table} INCLUDING ALL)"))
        self.addCleanup(drop_schema)
        self.isolated = create_engine(TEST_DATABASE_URL, connect_args={
            "options": f"-csearch_path={schema} -cstatement_timeout=5000",
        })
        self.addCleanup(self.isolated.dispose)
        sessions = sessionmaker(bind=self.isolated, expire_on_commit=False, autoflush=False)
        self.root = Path(self.enterContext(TemporaryDirectory()))
        (self.root / "posts").mkdir()
        (self.root / "_quarto.yml").write_text("project:\n  type: website\n  output-dir: docs\n", encoding="utf-8")
        self.renderer = test_documents._FixtureQuartoRenderer()
        self.service = DocumentService(sessions, FileSystemQuartoExporter(self.root),
                                       QuartoRenderService(self.root, self.renderer))
        template = TemplateService(sessions).create_template(
            TemplateCreateRequest.model_validate(test_templates.create_payload()))
        self.post = self.service.create_document(DocumentCreateRequest(
            title="Fixture", slug="fixture-publicacion", content_type="POST", template_id=template.template_id,
            metadata_values={"category": "Pruebas"}, content="Texto sintético",
        ))
        self.actor = SimpleNamespace(user_id=uuid7())
        self.enterContext(patch.dict(app.dependency_overrides, {
            get_current_admin: lambda: self.actor, get_document_service: lambda: self.service,
        }))
        self.client = self.enterContext(TestClient(app))

    def action(self, action, *, key="concurrent", body=None):
        arguments = {"json": body} if body is not None else {}
        return self.client.post(action_path(self.post.document_id, action), headers={"Idempotency-Key": key}, **arguments)

    def test_concurrent_publish_and_archive_reserve_only_one_transition_each(self):
        original = SQLAlchemyIdempotencyRepository.save_receipt
        for action in ("publish", "archive"):
            entered, release = Event(), Event()

            def pause(repository, *args):
                original(repository, *args)
                entered.set()
                if not release.wait(timeout=5):
                    raise AssertionError("No se liberó la transacción.")

            with self.subTest(action=action), patch.object(
                SQLAlchemyIdempotencyRepository, "save_receipt", pause,
            ), ThreadPoolExecutor() as pool:
                first = pool.submit(self.action, action)
                try:
                    self.assertTrue(entered.wait(timeout=4))
                    concurrent = pool.submit(self.action, action).result(timeout=3)
                    self.assertEqual(concurrent.status_code, 409)
                    self.assertEqual(concurrent.headers["Retry-After"], "1")
                finally:
                    release.set()
                confirmed = first.result(timeout=5)
                self.assertEqual(confirmed.status_code, 200, confirmed.text)
                self.assertEqual(self.action(action).content, confirmed.content)

    def test_lost_commit_ack_keeps_files_and_receipt_for_publish_and_archive(self):
        old_output = self.root / "docs"
        old_output.mkdir()
        (old_output / "previous.html").write_text("respaldo inicial", encoding="utf-8")
        original = self.isolated.dialect.do_commit

        def commit_but_lose_ack(connection):
            original(connection)
            raise SQLAlchemyError("fixture lost acknowledgement")

        with patch.object(self.renderer, "render_site", wraps=self.renderer.render_site) as render:
            for index, action in enumerate(("publish", "archive"), 1):
                with self.subTest(action=action), patch.object(self.isolated.dialect, "do_commit", commit_but_lose_ack):
                    unknown = self.action(action)
                self.assertEqual(unknown.status_code, 503)
                self.assertIn("No se pudo confirmar el commit", unknown.json()["detail"])
                self.assertEqual(len(list(self.root.glob(".cms-render-*/previous-docs"))), index)
                self.assertEqual((self.root / "posts" / self.post.slug / "index.qmd").exists(), action == "publish")
                self.assertEqual((self.root / "docs" / "posts" / self.post.slug / "index.html").exists(), action == "publish")
                replay = self.action(action)
                self.assertEqual(replay.status_code, 200, replay.text)
                self.assertEqual(replay.json()["status"], "PUBLICADO" if action == "publish" else "ARCHIVADO")
                self.assertEqual(render.call_count, index)


class PublicationRealQuartoTests(test_documents.DocumentHTTPTestCase):
    def test_real_publish_replay_archive_replay_render_exactly_twice(self):
        root = self.quarto_root
        (root / "index.qmd").write_text("---\ntitle: Inicio\n---\n# Inicio\n", encoding="utf-8")
        (root / "posts" / "index.qmd").write_text(
            '---\ntitle: Catálogo\nlisting:\n  contents: "*/index.qmd"\n---\n', encoding="utf-8",
        )
        renderer = SubprocessQuartoRenderer(root)
        app.dependency_overrides[get_document_service] = lambda: DocumentService(
            self.session_factory, self.quarto_exporter, QuartoRenderService(root, renderer),
        )
        post = self.seed_document(slug="fixture-real-idempotencia")
        source = root / "posts" / post["slug"] / "index.qmd"
        output = root / "docs" / "posts" / post["slug"] / "index.html"
        listing = root / "docs" / "posts" / "index.html"
        headers = {**self.headers, "Idempotency-Key": "fixture-real"}
        with patch.object(renderer, "render_site", wraps=renderer.render_site) as render:
            publish = action_path(post["document_id"], "publish")
            archive = action_path(post["document_id"], "archive")
            accepted = self.client.post(publish, headers=headers)
            self.assertEqual(accepted.status_code, 200, accepted.text)
            before = [(file.read_bytes(), file.stat().st_mtime_ns) for file in (source, output, listing)]
            self.assertIn(post["slug"], listing.read_text(encoding="utf-8"))
            self.assertEqual(self.client.post(publish, headers=headers).content, accepted.content)
            self.assertEqual([(file.read_bytes(), file.stat().st_mtime_ns) for file in (source, output, listing)], before)
            withdrawn = self.client.post(archive, headers=headers)
            self.assertEqual(withdrawn.status_code, 200, withdrawn.text)
            self.assertEqual(self.client.post(archive, headers=headers).content, withdrawn.content)
            self.assertEqual(self.client.post(publish, headers=headers).content, accepted.content)
            self.assertFalse(source.exists())
            self.assertFalse(output.exists())
            self.assertNotIn(post["slug"], listing.read_text(encoding="utf-8"))
            self.assertEqual(render.call_count, 2)
