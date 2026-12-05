"""Lienzos HTTP sobre las tablas temporales de PostgreSQL."""

import shutil
import unittest
from unittest.mock import patch
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from uuid6 import uuid7

from app.infrastructure.database.document_repository import SQLAlchemyDocumentRepository
from app.services.quarto_render import QuartoRenderService, SubprocessQuartoRenderer
from tests import test_documents


def paragraph(order, text_value="Párrafo **ficticio**", **extra):
    return {"block_type": "PARAGRAPH", "order_index": order,
            "content_payload": {"text": text_value}, **extra}


class DocumentCanvasTests(test_documents.DocumentHTTPTestCase):
    def send_canvas(self, blocks, *, document=None, include_content=False, **changes):
        path = "/api/v1/documents"
        if document is None:
            body = self.payload()
            send = self.client.post
        else:
            path += "/" + document["document_id"]
            body = {key: document[key] for key in ("title", "slug", "template_id", "metadata_values", "content")}
            send = self.client.put
        if not include_content:
            del body["content"]
        return send(path, headers=self.headers, json={**body, "canvas_blocks": blocks, **changes})

    def seed_canvas(self, *blocks, **changes):
        response = self.send_canvas(list(blocks), **changes)
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_legacy_preserves_exact_text_and_block_id_until_cleared(self):
        markdown = " \r\n# Título\r\n\r\n[link](https://example.org)  \r\n"
        document = self.seed_document(content=markdown)
        block, = document["canvas_blocks"]
        self.assertEqual(UUID(block["block_id"]).version, 7)
        self.assertEqual((block["block_type"], block["order_index"]), ("MARKDOWN_LEGACY", 1))
        self.assertEqual(block["content_payload"], {"markdown": markdown})
        edited = self.put_document(document, content=markdown + "  ").json()
        self.assertEqual(edited["canvas_blocks"][0]["block_id"], block["block_id"])
        self.assertEqual(edited["canvas_blocks"][0]["content_payload"]["markdown"], markdown + "  ")
        empty = self.put_document(edited, content="").json()
        self.assertEqual((empty["content"], empty["canvas_blocks"]), ("", []))

    def test_ordered_structured_detail_and_listing_without_canvas(self):
        document = self.seed_canvas(
            {"block_type": "HEADING", "order_index": 1, "content_payload": {"level": 2, "text": "Prueba"}},
            paragraph(2),
            {"block_type": "CODE", "order_index": 3, "content_payload": {"language": "python", "code": "a = 3"}},
            {"block_type": "IMAGE", "order_index": 4, "content_payload": {"url": "images/test.png", "alt": "Foto"}},
        )
        self.assertEqual(self.fetch(document).json(), document)
        self.assertEqual(document["site_key"], "personal-blog")
        self.assertEqual([block["order_index"] for block in document["canvas_blocks"]], [1, 2, 3, 4])
        self.assertTrue(all(UUID(block["block_id"]).version == 7 for block in document["canvas_blocks"]))
        self.assertIn("![Foto](<../../images/test.png>)", document["content"])
        self.assertEqual(self.list_documents(site_key="personal-blog").json(),
                         {"items": [test_documents.document_summary(document)]})

    def test_invalid_block_shapes_types_styles_and_orders_are_atomic(self):
        for blocks in (
            [], [paragraph(0)], [paragraph(2)], [paragraph(1), paragraph(1)], [paragraph(2), paragraph(1)],
            [paragraph(1, style_config={"alignment": "float"})], [paragraph(1, style_config={"padding_top": True})],
            [paragraph(1, "a\nb")], [paragraph(1, "<script>")], [paragraph(1, "   ")],
            [paragraph(1, '[Texto](https://example.org){onclick="noop()"}')],
            [paragraph(1, block_id=str(uuid7()))],
            [{"block_type": "UNKNOWN", "order_index": 1, "content_payload": {}}],
            [{"block_type": "CODE", "order_index": 1, "content_payload": {"code": "a", "language": "{python}"}}],
            [{"block_type": "HEADING", "order_index": 1, "content_payload": {"text": "a", "level": 7}}],
            [{"block_type": "IMAGE", "order_index": 1,
              "content_payload": {"url": "images/%2e%2e/test.png", "alt": "Foto"}}],
            [{"block_type": "MARKDOWN_LEGACY", "order_index": 1, "content_payload": {"markdown": "# Texto"}},
             paragraph(2)],
        ):
            with self.subTest(blocks=blocks):
                self.assertEqual(self.send_canvas(blocks).status_code, 422)
        self.assertEqual(self.document_rows(), [])

    def test_null_absent_and_dual_representations_are_rejected(self):
        self.assertEqual(self.send_canvas([paragraph(1)], include_content=True).status_code, 422)
        self.assertEqual(self.send_canvas(None).status_code, 422)
        self.assertEqual(self.create_document(content=None).status_code, 422)
        body = self.payload()
        del body["content"]
        self.assertEqual(self.client.post("/api/v1/documents", headers=self.headers, json=body).status_code, 422)
        self.assertEqual(self.send_canvas([paragraph(1)], content=None).status_code, 422)

    def test_reorder_swaps_ids_and_later_add_remove_keeps_retained_identity(self):
        document = self.seed_canvas(paragraph(1, "Primero"), paragraph(2, "Segundo"))
        first, second = document["canvas_blocks"]
        swap = self.send_canvas([{**second, "order_index": 1}, {**first, "order_index": 2}], document=document)
        self.assertEqual(swap.status_code, 200, swap.text)
        self.assertEqual(swap.json()["content"], "Segundo\n\nPrimero")
        self.assertEqual([item["block_id"] for item in swap.json()["canvas_blocks"]],
                         [second["block_id"], first["block_id"]])
        update = self.send_canvas([swap.json()["canvas_blocks"][0], paragraph(2, "Nuevo")], document=swap.json())
        self.assertEqual(update.status_code, 200, update.text)
        blocks = self.fetch(document).json()["canvas_blocks"]
        self.assertEqual(blocks[0]["block_id"], second["block_id"])
        self.assertNotIn(blocks[1]["block_id"], {first["block_id"], second["block_id"]})
        self.assertEqual(self.connection.scalar(text("SELECT count(*) FROM pg_temp.canvas_blocks")), 2)

    def test_duplicate_unknown_and_foreign_ids_are_rejected(self):
        document = self.seed_canvas(paragraph(1))
        other = self.seed_canvas(paragraph(1), slug="otro")
        block, = document["canvas_blocks"]
        for blocks in ([block, {**block, "order_index": 2}], [other["canvas_blocks"][0]],
                       [{**block, "block_id": str(uuid7())}]):
            self.assertEqual(self.send_canvas(blocks, document=document).status_code, 422)
        self.assertEqual(self.fetch(document).json(), document)
        self.assertEqual(self.fetch(other).json(), other)

    def test_repository_failure_rolls_back_scratch_order_document_and_removed_rows(self):
        document = self.seed_canvas(paragraph(1, "Primero"), paragraph(2, "Segundo"))
        second = document["canvas_blocks"][1]
        with patch.object(SQLAlchemyDocumentRepository, "update", side_effect=SQLAlchemyError("fixture")):
            result = self.send_canvas([{**second, "order_index": 1}, paragraph(2, "Nuevo")],
                                      document=document, title="No persistir")
        self.assertEqual(result.status_code, 503)
        self.assertEqual(self.fetch(document).json(), document)

    def test_markdown_client_can_update_other_fields_but_cannot_replace_structured_content(self):
        document = self.seed_canvas(paragraph(1))
        self.assertEqual(self.put_document(document, content="Otro texto").status_code, 409)
        updated = self.put_document(document, title="Otro título")
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()["canvas_blocks"], document["canvas_blocks"])
        styled = self.send_canvas([paragraph(1, style_config={"alignment": "center"})], document=updated.json()).json()
        self.assertEqual(styled["content"], "")
        self.assertEqual(self.put_document(styled, title="No guardar").status_code, 409)

    def test_printable_structured_post_publishes_archives_and_is_immutable(self):
        document = self.seed_canvas(
            paragraph(1), {"block_type": "CODE", "order_index": 2,
                           "content_payload": {"code": "texto\n```\nsigue", "language": "text"}},
        )
        self.assertEqual(self.publish(document).status_code, 200)
        qmd = self.quarto_root / "posts" / document["slug"] / "index.qmd"
        self.assertIn(b"````text\ntexto\n```\nsigue\n````", qmd.read_bytes())
        self.assertEqual(self.send_canvas([paragraph(1)], document=document).status_code, 409)
        self.assertEqual(self.archive(document).status_code, 200)
        self.assertFalse(qmd.exists())
        self.assertEqual(self.send_canvas([paragraph(1)], document=document).status_code, 409)
        self.assertEqual(self.fetch(document).json()["canvas_blocks"], document["canvas_blocks"])

    def test_unrepresentable_or_active_markdown_publish_has_no_side_effects(self):
        styled = self.seed_canvas(paragraph(1, style_config={"padding_top": 8}))
        legacy = self.seed_document(slug="markdown-guard", content="```{python}\npass\n```")
        for document in (styled, legacy):
            with self.subTest(document=document["slug"]):
                response = self.publish(document)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(self.fetch(document).json(), document)
        self.assertEqual(list((self.quarto_root / "posts").iterdir()), [])

    def test_editable_landing_preserves_site_and_allows_structured_update(self):
        document = self.seed_landing(site_key="cms-product")
        self.assertEqual(self.publish(document).status_code, 200)
        response = self.send_canvas([paragraph(1)], document=document)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((response.json()["site_key"], response.json()["status"]), ("cms-product", "PUBLICADO"))

    @unittest.skipUnless(shutil.which("quarto"), "Quarto executable is unavailable")
    def test_quarto_cli_renders_legacy_and_structured_posts_without_executing_code(self):
        (self.quarto_root / "index.qmd").write_text("# Home\n", encoding="utf-8")
        self.quarto_render_service = QuartoRenderService(self.quarto_root, SubprocessQuartoRenderer(self.quarto_root))
        legacy = self.seed_document(slug="quarto-legacy", content="# Markdown histórico\n\nTexto intacto.\n")
        structured = self.seed_canvas(
            paragraph(1, "Lienzo **ficticio**"),
            {"block_type": "CODE", "order_index": 2,
             "content_payload": {"code": 'raise AssertionError("Solo texto")', "language": "python"}},
            slug="quarto-structured",
        )
        for document in (legacy, structured):
            response = self.publish(document)
            self.assertEqual(response.status_code, 200, response.text)
        posts = self.quarto_root / "docs/posts"
        self.assertIn("Texto intacto", (posts / "quarto-legacy/index.html").read_text(encoding="utf-8"))
        self.assertIn("Solo texto", (posts / "quarto-structured/index.html").read_text(encoding="utf-8"))
