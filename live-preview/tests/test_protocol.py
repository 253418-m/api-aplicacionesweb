"""Regresiones de autenticación, correlación y el render aislado."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
import jwt
from starlette.websockets import WebSocketDisconnect

from preview_service.main import create_app
from preview_service.render import render


ORIGIN = "http://127.0.0.1:5173"
SECRET = "synthetic-preview-service-test-only-secret"


class PreviewTests(unittest.TestCase):
    def test_markdown_formats_text_without_active_content(self):
        markdown = '# Texto\n\n**Énfasis** <script>alert(1)</script>\n\n[Enlace](javascript:alert(1)) ![Imagen](https://example.test/x)'
        block = SimpleNamespace(block_type="MARKDOWN_LEGACY", content_payload={"markdown": markdown})
        html = render("Documento", [block], {}, None, "")
        self.assertIn("<h1>Texto</h1>", html)
        self.assertIn("<strong>Énfasis</strong>", html)
        self.assertIn("&lt;script&gt;", html)
        for tag in ("<script", "<img", " href="):
            self.assertNotIn(tag, html)

    def setUp(self):
        self.document = uuid4()
        self.path = f"/api/v1/documents/{self.document}/live-preview"
        with patch.dict(os.environ, {"PREVIEW_TICKET_SECRET": SECRET, "PREVIEW_ALLOWED_ORIGINS": ORIGIN,
                                     "PREVIEW_PUBLIC_ASSET_BASE": ""}):
            self.client = self.enterContext(TestClient(create_app()))

    def ticket(self, document=None, offset=0):
        now = datetime.now(timezone.utc) + timedelta(seconds=offset)
        return jwt.encode({
            "iss": "cms-core", "aud": "cms-live-preview", "sub": str(uuid4()), "jti": str(uuid4()),
            "iat": now, "exp": now + timedelta(seconds=45), "document_id": str(document or self.document),
            "site_key": "cms-product", "layout": "product-v1", "frozen": True,
        }, SECRET, algorithm="HS256")

    def connect(self, origin=ORIGIN):
        return self.client.websocket_connect(self.path, headers={"Origin": origin})

    def authorize(self, ws, ticket=None):
        ws.send_json({"type": "authorize", "ticket": ticket or self.ticket()})
        return ws.receive_json()

    def sync(self, ws, session, seq=1):
        ws.send_json({
            "type": "sync", "session_id": session, "seq": seq, "title": "Vista",
            "delta_canvas_blocks": [{"order_index": 1, "block_type": "PARAGRAPH",
                                     "content_payload": {"text": "<script>fixture</script>"}}],
            "delta_metadata_values": {"description": "<div>vista</div>"},
            "layout": "professional-v1",
        })
        return ws.receive_json()

    def test_out_of_order_delta_requires_resync_and_content_remains_text(self):
        with self.connect() as ws:
            ready = self.authorize(ws)
            self.assertEqual(ready["heartbeat_seconds"], 30)
            session = ready["session_id"]
            ws.send_json({"type": "delta", "session_id": session, "seq": 9})
            self.assertEqual(ws.receive_json()["type"], "resync")
            rendered = self.sync(ws, session)
            self.assertEqual(rendered["type"], "render")
            self.assertIn("&lt;script&gt;fixture", rendered["rendered_preview_payload"])
            self.assertIn('class="product"', rendered["rendered_preview_payload"])
            self.assertIn("sync_timestamp", rendered)

    def test_reconnect_requires_a_new_ticket(self):
        ticket = self.ticket()
        with self.connect() as ws:
            first = self.authorize(ws, ticket)["session_id"]
        with self.connect() as ws, self.assertRaises(WebSocketDisconnect):
            self.authorize(ws, ticket)
        with self.connect() as ws:
            second = self.authorize(ws)["session_id"]
            self.assertNotEqual(first, second)
            self.assertEqual(self.sync(ws, second)["seq"], 1)

    def test_expired_ticket_wrong_document_and_origin(self):
        for ticket in (self.ticket(uuid4()), self.ticket(offset=-65)):
            with self.connect() as ws, self.assertRaises(WebSocketDisconnect):
                self.authorize(ws, ticket)
        with self.assertRaises(WebSocketDisconnect), self.connect("https://fixture.invalid"):
            self.fail("origen no permitido")

    def test_heartbeat_uses_session_id(self):
        with patch("preview_service.main.HEARTBEAT", .08), self.connect() as ws:
            ready = self.authorize(ws)
            session = ready["session_id"]
            self.assertEqual(ws.receive_json(), {"type": "heartbeat", "session_id": session})
            ws.send_json({"type": "pong", "session_id": session})
            self.assertEqual(self.sync(ws, session)["type"], "render")
