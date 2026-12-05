"""Pruebas de la API, el almacén y el motor con datos locales sintéticos."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from io import BytesIO
import os
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from zipfile import ZipFile

from fastapi.testclient import TestClient
from pydantic import ValidationError
from uuid6 import uuid7

from site_generator.config import Settings
from site_generator.contracts import ArtifactManifest, BuildRequest, Document, GeneratorError, Media
from site_generator.files import bundle, checked_path, digest
from site_generator.main import create_app
from site_generator.quarto import QuartoBuilder, front_matter, landing_body, markdown_for, validate_markdown_ast, validate_output
from site_generator.sources import register
from site_generator.store import Store
from site_generator.worker import run_once


TOKEN = "synthetic-generator-token-for-tests-only"


def fixture_source(root: Path) -> None:
    sources = {
        "index.qmd": "# Inicio\n",
        "about.qmd": "# Sobre mí\n",
        "posts/index.qmd": '---\ntitle: Catálogo\nlisting:\n  contents: "*/index.qmd"\n---\n',
        "posts/historico/index.qmd": '---\ntitle: Histórico\ndate: 2025-01-01\n---\n# Histórico\n',
        "posts/borrador/index.qmd": "---\ndraft: true\n---\n# Privado\n",
        "proyectos/puravida/index.qmd": "# PuraVida\n",
        "styles.css": "body { color: navy; }",
        "images/segura.svg": '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>',
        "images/.gitkeep": "",
    }
    for name, text in sources.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def block(kind, value, order=1):
    return {"block_id": str(uuid7()), "block_type": kind, "order_index": order, "content_payload": value}


def draft(*blocks, slug="articulo"):
    return {
        "document_id": str(uuid7()), "editorial_version": "a" * 64, "canonical_path": f"/posts/{slug}/",
        "slug": slug, "title": "Artículo sintético", "published_at": "2026-11-30T18:00:00Z",
        "frozen_template": {"layout_structure": {}, "metadata_contract": [], "allow_published_edit": False},
        "metadata_values": {}, "canvas_blocks": list(blocks or [block("PARAGRAPH", {"text": "Texto sintético."})]),
    }


def build(source, *, documents=(), revision=1, action="rebuild", target=None, site="personal-blog"):
    return {
        "operation_id": str(uuid7()), "site_key": site, "deployment_key": "shared-quarto",
        "manifest_revision": revision, "action": action, "target": target,
        "manifest": {"source_revision": source, "documents": list(documents)},
    }


class Fixture(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.sources = self.root / "sources"
        fixture_source(self.sources)
        self.settings = Settings(self.root / "data")
        self.store = Store(self.settings.data_dir)
        self.source = register(self.store, self.sources)

    def submit(self, key="synthetic", attempts=3):
        return self.store.submit(BuildRequest.model_validate(build(self.source)), key, attempts)

    def expired(self, build_id, field="lease_until"):
        with closing(sqlite3.connect(self.store.path)) as connection, connection:
            connection.execute(f"UPDATE builds SET {field}=0 WHERE build_id=?", (str(build_id),))


class APITests(Fixture):
    def test_empty_historical_code_does_not_block_a_shared_manifest(self):
        historical = draft(block("CODE", {"code": ""}), slug="autorizado-anterior")
        next_article = draft(slug="nueva-version")
        request = build(self.source, documents=[historical, next_article])
        accepted = self.client.post("/api/v1/builds", json=request, headers=self.headers)
        self.assertEqual(accepted.status_code, 202, accepted.text)
        self.assertIn("```", markdown_for(Document.model_validate(historical), set()))

    def setUp(self):
        super().setUp()
        with patch.dict("os.environ", {"GENERATOR_DATA_DIR": str(self.settings.data_dir), "GENERATOR_TOKEN": TOKEN}):
            self.client = self.enterContext(TestClient(create_app()))
        self.headers = {"Authorization": f"Bearer {TOKEN}", "Idempotency-Key": "fixture"}

    def test_source_inventory_is_private_and_can_exclude_an_adopted_post(self):
        path = f"/api/v1/sources/{self.source}"
        self.assertEqual(self.client.get(path).status_code, 401)
        policy = self.client.get(path, headers=self.headers).json()
        self.assertEqual(policy["reserved_routes"], ["/posts/historico/"])
        self.assertEqual(policy["asset_digests"]["styles.css"], digest(b"body { color: navy; }"))
        excluded = register(self.store, self.sources, frozenset({"historico"}))
        self.assertNotEqual(excluded, self.source)
        response = self.client.get(f"/api/v1/sources/{excluded}", headers=self.headers)
        self.assertEqual(response.json()["reserved_routes"], [])

    def test_authenticated_contract_and_durable_replay(self):
        self.assertEqual(self.client.get("/health").json(), {"status": "ok"})
        request = build(self.source)
        url = "/api/v1/builds"
        self.assertEqual(self.client.post(url, json=request).status_code, 401)
        self.assertEqual(self.client.post(url, json=request, headers={"Authorization": f"Bearer {TOKEN}"}).status_code, 422)
        response = self.client.post(url, json=request, headers=self.headers)
        self.assertEqual(response.status_code, 202, response.text)
        location = response.headers["Location"]
        with patch.dict("os.environ", {"GENERATOR_DATA_DIR": str(self.settings.data_dir), "GENERATOR_TOKEN": TOKEN}):
            with TestClient(create_app()) as restarted:
                self.assertEqual(restarted.post(url, json=request, headers=self.headers).content, response.content)
                self.assertEqual(restarted.get(location, headers=self.headers).json()["status"], "QUEUED")
                self.assertEqual(restarted.get(location + "/artifact").status_code, 401)
                self.assertTrue(restarted.get(location + "/artifact", headers=self.headers).json()["error"]["retryable"])
        conflict = self.client.post(url, json={**request, "manifest_revision": 2}, headers=self.headers)
        self.assertEqual((conflict.status_code, conflict.json()["error"]["code"]), (409, "idempotency_conflict"))

    def test_manifest_consistency_and_input_limits(self):
        url = "/api/v1/builds"
        bad = build(self.source, documents=[draft(slug="historico")])
        response = self.client.post(url, json=bad, headers=self.headers)
        self.assertEqual((response.status_code, response.json()["error"]["code"]), (422, "reserved_path"))
        private = draft()
        private["canonical_path"] = "/posts/../.env/"
        response = self.client.post(url, json=build(self.source, documents=[private]), headers=self.headers)
        self.assertEqual(response.status_code, 422)
        self.assertNotIn(".env", response.text)
        malformed = self.client.post(url, content=b"z" * (2 * 1024 * 1024 + 1),
                                     headers={**self.headers, "Content-Type": "application/json"})
        self.assertEqual(malformed.status_code, 413)

    def test_artifact_verification_and_corruption(self):
        accepted = self.submit()
        claim = self.store.claim(20)
        archive, inventory = bundle([("index.html", b"<html>fixture</html>")])
        manifest = ArtifactManifest(build_id=accepted.build_id, source_revision=self.source, manifest_revision=1,
                                    archive_sha256=digest(archive), files=inventory)
        self.assertTrue(self.store.succeed(claim, manifest, archive))
        url = f"/api/v1/builds/{accepted.build_id}/artifact"
        self.assertEqual(self.client.get(url + "/download", headers=self.headers).content, archive)
        self.assertEqual(self.client.get(url + "/verify", headers=self.headers).json()["files_verified"], 1)
        with closing(sqlite3.connect(self.store.path)) as connection, connection:
            connection.execute("UPDATE builds SET artifact=?", (b"corrupto",))
        response = self.client.get(url + "/verify", headers=self.headers)
        self.assertEqual((response.status_code, response.json()["error"]["code"]), (409, "checksum_mismatch"))

    def test_landing_destinations_accept_rebuild_and_reject_foreign_targets(self):
        for site in ("personal-landing", "cms-product"):
            with self.subTest(site=site):
                headers = {**self.headers, "Idempotency-Key": site}
                accepted = self.client.post("/api/v1/builds", json=build(self.source, site=site), headers=headers)
                self.assertEqual(accepted.status_code, 202)
                request = build(self.source, revision=2, action="publish", site=site,
                                target={"document_id": str(uuid7()), "canonical_path": "/posts/ejemplo/"})
                self.assertEqual(self.client.post("/api/v1/builds", json=request, headers=headers).status_code, 422)

    def test_managed_landings_use_versioned_layouts_and_reserved_routes(self):
        for revision, (site, slug, path, layout) in enumerate((
            ("personal-landing", "inicio", "/", "professional-v1"),
            ("cms-product", "producto", "/cms/", "product-v1"),
        ), 1):
            with self.subTest(site=site):
                doc = draft(slug=slug)
                doc.update(site_key=site, content_type="LANDING", canonical_path=path)
                doc["frozen_template"]["layout_structure"] = {"public_layout": layout}
                target = {"document_id": doc["document_id"], "canonical_path": path}
                request = build(self.source, site=site, action="publish", documents=[doc], target=target, revision=revision)
                headers = {**self.headers, "Idempotency-Key": site}
                self.assertEqual(self.client.post("/api/v1/builds", json=request, headers=headers).status_code, 202)
                doc["frozen_template"]["layout_structure"] = {"public_layout": "unsupported"}
                self.assertEqual(self.client.post("/api/v1/builds", json=request, headers=headers).status_code, 422)


class StoreTests(Fixture):
    def test_concurrent_submission_and_claim_are_unique(self):
        request = BuildRequest.model_validate(build(self.source))
        with ThreadPoolExecutor(max_workers=4) as executor:
            accepted = list(executor.map(lambda _: self.store.submit(request, "same", 3), range(4)))
            claims = list(executor.map(lambda _: self.store.claim(30), range(4)))
        self.assertEqual(len({item.build_id for item in accepted}), 1)
        self.assertEqual(len([claim for claim in claims if claim is not None]), 1)

    def test_expired_worker_cannot_save_or_fail_and_restart_can_finish(self):
        accepted = self.submit()
        old = self.store.claim(20)
        self.expired(accepted.build_id)
        recovered = Store(self.settings.data_dir)
        new = recovered.claim(20)
        self.assertEqual(old.build_id, new.build_id)
        self.assertNotEqual(old.token, new.token)
        zip_data, files = bundle([("index.html", b"resultado")])
        manifest = ArtifactManifest(build_id=new.build_id, source_revision=self.source, manifest_revision=1,
                                    archive_sha256=digest(zip_data), files=files)
        self.assertFalse(self.store.succeed(old, manifest, zip_data))
        self.assertFalse(self.store.fail(old, GeneratorError("fixture", "falló")))
        self.assertTrue(recovered.succeed(new, manifest, zip_data))
        self.assertFalse(self.store.succeed(new, manifest, zip_data))
        self.assertEqual(recovered.status(new.build_id).attempts, 2)

    def test_retries_are_bounded_and_permanent_failures_stop(self):
        first = self.submit(attempts=2)
        builder = Mock()
        builder.build.side_effect = GeneratorError("quarto_timeout", "plazo", retryable=True)
        self.assertTrue(run_once(self.store, builder, 30))
        self.assertEqual(self.store.status(first.build_id).status, "QUEUED")
        self.assertFalse(run_once(self.store, builder, 30))
        self.expired(first.build_id, "next_attempt")
        self.assertTrue(run_once(self.store, builder, 30))
        self.assertEqual(self.store.status(first.build_id).status, "FAILED")
        self.assertEqual(self.store.status(first.build_id).attempts, 2)
        second = self.submit("other")
        builder.build.side_effect = GeneratorError("quarto_failed", "sintaxis")
        self.assertTrue(run_once(self.store, builder, 30))
        self.assertEqual(self.store.status(second.build_id).error_code, "quarto_failed")
        self.assertEqual(self.store.status(second.build_id).attempts, 1)

    def test_revision_cannot_regress_or_change_manifest(self):
        request = BuildRequest.model_validate(build(self.source, revision=5))
        first = self.store.submit(request, "new", 3)
        for payload in (build(self.source, revision=4), build(self.source, documents=[draft()], revision=5)):
            with self.assertRaisesRegex(GeneratorError, "revisión"):
                self.store.submit(BuildRequest.model_validate(payload), "other", 3)
        self.assertEqual(self.store.submit(request, "new", 3), first)


class SafetyTests(Fixture):
    def test_professional_hero_keeps_alt_without_inventing_a_caption(self):
        portrait = "images/retrato.jpg"
        data = draft(
            block("HEADING", {"level": 1, "text": "Portafolio"}, 1),
            block("IMAGE", {"url": portrait, "alt": 'Retrato de "Miguel"'}, 2),
            *(block("HEADING", {"level": 2, "text": title}, order)
              for order, title in enumerate(("Perfil", "Proyectos", "Credenciales", "Herramientas"), 3)),
            slug="inicio",
        )
        data.update(site_key="personal-landing", content_type="LANDING", canonical_path="/")
        data["frozen_template"]["layout_structure"] = {"public_layout": "professional-v1"}
        body = landing_body(Document.model_validate(data), {portrait})
        self.assertIn('<img src="images/retrato.jpg" alt="Retrato de &quot;Miguel&quot;">', body)
        self.assertNotIn("<figcaption>", body)

    def test_inventory_must_match_document_and_bytes(self):
        identifier = str(uuid7())
        url = f"images/media/{identifier}.webp"
        source = b"fixture inmutable"
        entry = {"path": url, "size": len(source), "sha256": digest(source)}
        document = draft()
        document["cover"] = {"media_id": identifier, "alt": "Detalle de ensayo"}
        with self.assertRaises(ValidationError):
            Document.model_validate(document)
        document["media"] = [entry]
        validated = Document.model_validate(document)
        self.assertIn(url, front_matter(validated, {url}))
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            storage = root / "store"
            storage.mkdir()
            media = storage / f"{identifier}.webp"
            media.write_bytes(source)
            worker = QuartoBuilder(Settings(root, media_dir=storage), Mock())
            worker._copy_media(Media.model_validate(entry), root / "output")
            self.assertEqual((root / "output" / url).read_bytes(), source)
            media.write_bytes(b"x" * len(source))
            with self.assertRaises(GeneratorError) as error:
                worker._copy_media(Media.model_validate(entry), root / "output")
            self.assertEqual(error.exception.code, "invalid_media")

    def test_sources_are_pinned_and_private_roots_and_draft_are_excluded(self):
        for name in (".env", "cms-api", "cms-admin", "review-agent", "static-sites-generator",
                     ".git", "design-spec", "referencias-material"):
            (self.sources / name).write_text("fixture privado", encoding="utf-8")
        self.assertEqual(register(self.store, self.sources), self.source)
        (self.sources / "styles.css").write_text("body { color: teal; }", encoding="utf-8")
        self.assertNotEqual(register(self.store, self.sources), self.source)
        archive, records = self.store.source(self.source)
        names = {record.path for record in records}
        self.assertIn("posts/historico/index.qmd", names)
        self.assertNotIn("posts/borrador/index.qmd", names)
        with ZipFile(BytesIO(archive)) as zip:
            self.assertEqual(zip.read("styles.css"), b"body { color: navy; }")

    def test_path_escapes_are_rejected(self):
        for path in ("../x", "/root/unsafe", "C:/Windows/x", "images\\escape", "images/NUL.png", "images/LPT¹.png",
                     "docs/.env", "assets/.git/config", "design-spec/proto.html"):
            with self.subTest(path=path), self.assertRaises(GeneratorError):
                checked_path(path)
    def test_link_outside_registered_tree_is_rejected(self):
        outside = self.root / "outside"
        outside.mkdir()
        link = self.sources / "images" / "escape"
        if os.name == "nt":
            result = subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(outside)],
                                    capture_output=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            link.symlink_to(outside, target_is_directory=True)
        with self.assertRaises(GeneratorError):
            register(self.store, self.sources)

    def test_legacy_markdown_and_typed_blocks_project(self):
        legacy = "# Encabezado\r\n\r\nTexto **exacto**.\r\n"
        doc = Document.model_validate(draft(block("MARKDOWN_LEGACY", {"markdown": legacy}, 0)))
        self.assertEqual(markdown_for(doc, set()), legacy)
        typed = Document.model_validate(draft(
            block("HEADING", {"text": "Guía", "level": 2}),
            block("CODE", {"code": "print(1)\n\x60\x60\x60", "language": "python"}, 2),
            block("IMAGE", {"url": "images/segura.svg", "alt": "Imagen"}, 3),
        ))
        rendered = markdown_for(typed, {"images/segura.svg"})
        self.assertIn("## Guía", rendered)
        self.assertIn("\x60\x60\x60\x60python", rendered)
        self.assertIn("../../images/segura.svg", rendered)
        self.assertIn('date: "2026-11-30"', front_matter(typed, set()))

    def test_ast_does_not_accept_remote_media_html_or_local_escape(self):
        doc = Document.model_validate(draft())
        for kind, values in (
            ("RawInline", ["html", "<script>fixture</script>"]),
            ("Image", [["", [], []], [], ["https://example.invalid/image.png", ""]]),
            ("Image", [["", [], []], [], ["//example.invalid/image.png", ""]]),
            ("Link", [["", [], []], [], ["../../../.env", ""]]),
            ("Link", [["", [], []], [], ["javascript%3aalert(1)", ""]]),
        ):
            with self.subTest(kind=kind, values=values), self.assertRaises(GeneratorError):
                validate_markdown_ast({"meta": {}, "blocks": [{"t": kind, "c": values}]}, doc, set())
        validate_markdown_ast({"meta": {}, "blocks": [{"t": "Link", "c": [
            ["", [], []], [], ["https://example.invalid/reference", ""],
        ]}]}, doc, set())

    def test_effective_output_rejects_private_files(self):
        root = self.root / "output"
        root.mkdir()
        (root / ".env").write_text("fixture que no se publica", encoding="utf-8")
        with self.assertRaisesRegex(GeneratorError, "política"):
            validate_output(root, [], BuildRequest.model_validate(build(self.source)))

    def test_effective_output_requires_complete_html(self):
        root = self.root / "output"
        for name in ("index.html", "about.html", "posts/index.html", "proyectos/index.html",
                     "proyectos/puravida/index.html", "styles.css"):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'<!DOCTYPE html><html><body><a href="puravida/index.html">Fixture</a></body></html>')
        request = BuildRequest.model_validate(build(self.source))
        self.assertEqual(len(validate_output(root, [], request)), 6)
        (root / "about.html").write_bytes(b"<!DOCTYPE html><html><body>Truncado")
        with self.assertRaisesRegex(GeneratorError, "HTML incompleta"):
            validate_output(root, [], request)

    def test_worker_rejects_directives_before_invoking_quarto(self):
        builder = QuartoBuilder(self.settings, self.store)
        for index, content in enumerate(("{{< include .env >}}", "\x60\x60\x60{python}\nprint(1)\n\x60\x60\x60",
                                         "---\nexecute: true\n---\nTexto")):
            payload = build(self.source, documents=[draft(block("MARKDOWN_LEGACY", {"markdown": content}))],
                            revision=index + 1)
            accepted = self.store.submit(BuildRequest.model_validate(payload), str(index), 3)
            with patch.object(builder, "_run") as run:
                self.assertTrue(run_once(self.store, builder, 30))
                run.assert_not_called()
            self.assertEqual(self.store.status(accepted.build_id).error_code, "unsafe_markdown")
