"""Regeneración POST editable y compensación de fuente y salida Quarto."""

from contextlib import contextmanager
from unittest.mock import patch
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.api.v1.endpoints.documents import get_document_service
from app.infrastructure.database.document_repository import SQLAlchemyDocumentRepository
from app.infrastructure.database.models import DocumentModel, TemplateModel
from app.main import app
from tests.legacy_publication import LegacyDocumentService as DocumentService, _QUARTO_LOCK_ID
from app.services.quarto_render import QuartoRenderError, QuartoRenderService, SubprocessQuartoRenderer
from tests import test_documents


class QuartoPublishedEditTests(test_documents.DocumentHTTPTestCase):
    def seed_editable_post(self):
        self.connection.execute(update(TemplateModel).where(TemplateModel.template_id == UUID(self.post_template["template_id"]))
                                .values(allow_published_edit=True))
        document = self.seed_document()
        response = self.publish(document)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_real_quarto_replaces_post_and_preserves_catalog_navigation_and_assets(self):
        root = self.quarto_root
        (root / "_quarto.yml").write_text(
            "project:\n  type: website\n  output-dir: docs\n  resources: [site-marker.txt]\n"
            "website:\n  navbar:\n    left: [index.qmd, posts/index.qmd]\nformat: html\n",
            encoding="utf-8",
        )
        (root / "site-marker.txt").write_bytes(b"asset preserved")
        (root / "index.qmd").write_text("---\ntitle: Home\n---\n\n# Home\n", encoding="utf-8")
        (root / "posts/index.qmd").write_text(
            '---\ntitle: Catalog\nlisting:\n  contents: "*/index.qmd"\n  type: default\n---\n', encoding="utf-8",
        )
        other = root / "posts/keep"
        other.mkdir()
        (other / "index.qmd").write_text("---\ntitle: Keep fixture\n---\n\nTexto vecino.\n", encoding="utf-8")
        self.quarto_render_service = QuartoRenderService(root, SubprocessQuartoRenderer(root))
        published = self.seed_editable_post()
        post = root / "posts" / published["slug"]
        (post / "adjunto.txt").write_text("Recurso junto a la fuente", encoding="utf-8")
        response = self.put_document(published, title="Título regenerado", content="# Texto nuevo\n\nActualización local.")
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertTrue(result["recompilation_triggered"])
        self.assertEqual(result["published_at"], published["published_at"])
        self.assertEqual(result["frozen_template"], published["frozen_template"])
        no_change = self.put_document(result)
        self.assertFalse(no_change.json()["recompilation_triggered"])
        self.assertEqual(no_change.json()["updated_at"], result["updated_at"])
        generated = root / "docs/posts" / published["slug"] / "index.html"
        self.assertIn("Actualización local.", generated.read_text(encoding="utf-8"))
        self.assertNotIn("Contenido sin renderizar.", generated.read_text(encoding="utf-8"))
        catalog = (root / "docs/posts/index.html").read_text(encoding="utf-8")
        self.assertIn("Título regenerado", catalog)
        self.assertIn("Keep fixture", catalog)
        self.assertIn("navbar", generated.read_text(encoding="utf-8"))
        self.assertEqual((root / "docs/site-marker.txt").read_bytes(), b"asset preserved")
        self.assertTrue((post / "adjunto.txt").is_file())

    def test_external_source_divergence_rejects_edit_without_overwrite(self):
        published = self.seed_editable_post()
        before = self.fetch(published).json()
        source = self.quarto_root / "posts" / published["slug"] / "index.qmd"
        source.write_bytes(b"manual fixture")
        with patch.object(self.quarto_render_service, "render_site") as render:
            self.assertEqual(self.put_document(published, title="No reemplazar").status_code, 409)
        render.assert_not_called()
        self.assertEqual(source.read_bytes(), b"manual fixture")
        self.assertEqual(self.fetch(published).json(), before)

    def test_projection_repair_cannot_bypass_quarto_source_verification(self):
        published = self.seed_editable_post()
        self.connection.execute(update(DocumentModel).values(content="# Proyección histórica divergente"))
        before = self.fetch(published).json()
        source = self.quarto_root / "posts" / published["slug"] / "index.qmd"
        original = source.read_bytes()
        body = {key: before[key] for key in ("title", "slug", "template_id", "metadata_values", "canvas_blocks")}
        response = self.client.put(f"/api/v1/documents/{published['document_id']}", json=body, headers=self.headers)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(self.fetch(published).json(), before)

    def test_edit_render_failure_restores_original_source_and_keeps_old_output(self):
        published = self.seed_editable_post()
        source = self.quarto_root / "posts" / published["slug"] / "index.qmd"
        original = source.read_bytes()
        old = self.fetch(published).json()
        with patch.object(self.quarto_render_service, "render_site", side_effect=QuartoRenderError("fixture")):
            result = self.put_document(published, content="# No guardar")
        self.assertEqual(result.status_code, 500)
        self.assertEqual(source.read_bytes(), original)
        self.assertTrue((self.quarto_root / "docs/index.html").is_file())
        self.assertEqual(self.fetch(published).json(), old)

    def test_commit_failure_restores_original_source_and_output_under_publication_lock(self):
        published = self.seed_editable_post()
        old = self.fetch(published).json()
        source = self.quarto_root / "posts" / published["slug"] / "index.qmd"
        original = source.read_bytes()
        marker = self.quarto_root / "docs/before.html"
        marker.write_bytes(b"previous output")
        restore = self.quarto_exporter.restore_replacement

        def failing_session_factory():
            session = self.session_factory()
            begin = session.begin

            @contextmanager
            def fail_at_commit():
                with begin():
                    yield
                    raise SQLAlchemyError("fixture")

            session.begin = fail_at_commit
            return session

        def confirm_lock_and_restore(receipt):
            with self.engine.connect() as other:
                self.assertFalse(other.scalar(select(func.pg_try_advisory_lock(_QUARTO_LOCK_ID))))
            restore(receipt)

        with patch.dict(app.dependency_overrides, {get_document_service: lambda: DocumentService(
            failing_session_factory, self.quarto_exporter, self.quarto_render_service,
        )}), patch.object(self.quarto_exporter, "restore_replacement", side_effect=confirm_lock_and_restore):
            result = self.put_document(published, content="# Fallo de commit")
        self.assertEqual(result.status_code, 503)
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(marker.read_bytes(), b"previous output")
        self.assertEqual(self.fetch(published).json(), old)
        with self.engine.connect() as other:
            self.assertTrue(other.scalar(select(func.pg_try_advisory_lock(_QUARTO_LOCK_ID))))
            self.assertTrue(other.scalar(select(func.pg_advisory_unlock(_QUARTO_LOCK_ID))))

    def test_persistence_failure_rolls_back_content_and_markdown_after_render(self):
        published = self.seed_editable_post()
        before = self.fetch(published).json()
        source = self.quarto_root / "posts" / published["slug"] / "index.qmd"
        original = source.read_bytes()
        update_document = SQLAlchemyDocumentRepository.update

        def fail_after_flush(repository, row):
            update_document(repository, row)
            raise SQLAlchemyError("fixture")

        with patch.object(SQLAlchemyDocumentRepository, "update", fail_after_flush):
            result = self.put_document(published, content="# Rechazar")
        self.assertEqual(result.status_code, 503)
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(self.fetch(published).json(), before)
