from base64 import urlsafe_b64decode
from hashlib import sha256
from hmac import digest
from html.parser import HTMLParser
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from site_generator.analytics import instrument, registration


class Scripts(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.scripts = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.scripts.append(dict(attrs))


class AnalyticsTests(TestCase):
    def test_instrumented_html_has_no_eager_beacon_and_preserves_signed_context(self):
        secret = "fixture-analytics-signature-key-local"
        document = SimpleNamespace(site_key="cms-product", canonical_path="/cms/", document_id=uuid4())
        with TemporaryDirectory() as folder, patch.dict("os.environ", {
            "GENERATOR_METRICS_ORIGIN": "https://metrics.example",
            "METRICS_ROUTE_SECRET": secret,
        }):
            pages = {name: Path(folder, str(index)) for index, name in enumerate(
                ("index.html", "cms/index.html", "posts/historico/index.html", "404.html"))}
            original = "<html><head></head><body><main>Contenido</main></body></html>"
            for page in pages.values():
                page.write_text(original, encoding="utf-8")
            instrument(pages.items(), [document], registration(), "https://admin.example/")
            expected = [
                ("personal-landing", "/", None),
                ("cms-product", "/cms/", str(document.document_id)),
                ("personal-blog", "/posts/historico/", None),
            ]
            for page, (project, route, document_id) in zip(pages.values(), expected):
                html = page.read_text(encoding="utf-8")
                attrs, = Scripts(html).scripts
                self.assertNotIn("src", attrs)
                self.assertTrue(attrs["data-beacon"].startswith("https://metrics.example/v1/beacon.js?"))
                self.assertIn("<main>Contenido</main>", html)
                token, signature = attrs["data-context"].split(".")
                self.assertEqual(signature, digest(secret.encode(), token.encode(), sha256).hex())
                context = json.loads(urlsafe_b64decode(token + "=" * (-len(token) % 4)))
                self.assertEqual(context, dict(project=project, path=route, document=document_id,
                                               goal=project == "cms-product"))
            self.assertEqual(pages["404.html"].read_text(encoding="utf-8"), original)
