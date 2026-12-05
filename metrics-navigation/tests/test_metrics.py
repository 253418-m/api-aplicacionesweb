from base64 import urlsafe_b64encode
from datetime import datetime, timezone
from hmac import digest
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from metrics_navigation.main import create_app


ORIGIN = "https://public.example"
KEY = "fixture-signature-for-test-only-0001"
TOKEN = "fixture-private-query-test-only-02"
NOW = int(datetime(2026, 12, 10, 12, tzinfo=timezone.utc).timestamp())


def context(project, path, document=None, goal=False):
    raw = json.dumps(dict(project=project, path=path, document=document, goal=goal)).encode()
    encoded = urlsafe_b64encode(raw).rstrip(b"=")
    return encoded.decode() + "." + digest(KEY.encode(), encoded, "sha256").hex()


class MetricsTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict("os.environ", {
            "METRICS_DB_PATH": str(Path(folder) / "events.sqlite"),
            "METRICS_ROUTE_SECRET": KEY, "METRICS_QUERY_TOKEN": TOKEN, "METRICS_ALLOWED_ORIGINS": ORIGIN,
        }))
        self.client = self.enterContext(TestClient(create_app()))
        self.event = {key: str(uuid4()) for key in ("visitor", "session", "view_id")}
        self.event["context"] = context("personal-blog", "/posts/test/")

    def collect(self, payload, origin=ORIGIN, **headers):
        return self.client.post("/v1/collect", content=json.dumps(payload),
                                headers={"Origin": origin, "Content-Type": "text/plain", **headers})

    def report(self, **params):
        return self.client.get("/v1/reports", params={"date_from": "2026-12-10", "date_to": "2026-12-11", **params},
                               headers={"Authorization": f"Bearer {TOKEN}"})

    def test_deduplicates_and_isolates_routes_and_projects(self):
        with patch("metrics_navigation.main.time", return_value=NOW):
            self.assertEqual(self.collect(self.event).status_code, 204)
            self.assertEqual(self.collect(dict(self.event, dwell_ms=13000)).status_code, 204)
            self.assertEqual(self.collect(dict(self.event, dwell_ms=1000)).status_code, 204)
            product = dict(self.event, context=context("cms-product", "/cms/", goal=True), dwell_ms=0)
            self.assertEqual(self.collect(product).status_code, 204)  # conflicting view id is ignored
            product["view_id"] = str(uuid4())
            self.assertEqual(self.collect(product).status_code, 204)
        with patch("metrics_navigation.main.time", return_value=NOW + 1801):
            blog = self.report(site_key="personal-blog").json()
            self.assertEqual(blog["summary"], dict(views_total=1, unique_visitors=1,
                             avg_dwell_time_sec=13, bounce_rate_bp=0, conversion_rate_bp=None))
            product_report = self.report(site_key="cms-product").json()
            self.assertEqual(product_report["summary"]["conversion_rate_bp"], 0)
            self.assertEqual(product_report["summary"]["bounce_rate_bp"], 10000)
            self.assertEqual(self.report(date_from="2026-12-11", date_to="2026-12-12").json()["daily"],
                             [{"date": "2026-12-11", "views": None}])

    def test_validation_and_private_queries(self):
        self.assertEqual(self.collect(self.event, "https://another.example").status_code, 403)
        self.assertEqual(self.collect(dict(self.event, conversion=True)).status_code, 422)
        self.assertEqual(self.collect(dict(self.event, context=context("cms-product", "/posts/test/"))).status_code, 422)
        self.assertEqual(self.collect(dict(self.event, context=self.event["context"][:-1] + "x")).status_code, 422)
        self.assertEqual(self.collect(dict(self.event, url="private" * 500)).status_code, 413)
        self.assertEqual(self.client.get("/v1/reports?date_from=2026-12-10&date_to=2026-12-11").status_code, 401)
        self.assertEqual(self.report(date_to="2026-12-10").status_code, 422)

    def test_privacy_headers_drop_valid_events(self):
        with patch("metrics_navigation.main.time", return_value=NOW):
            for header in ("Sec-GPC", "DNT"):
                self.assertEqual(self.collect(self.event, **{header: "1"}).status_code, 204)
            self.assertIsNone(self.report(site_key="personal-blog").json()["summary"]["views_total"])

    def test_conversion_updates_and_document_filter(self):
        document = str(uuid4())
        event = dict(self.event, context=context("cms-product", "/cms/", document, goal=True))
        with patch("metrics_navigation.main.time", return_value=NOW):
            self.collect(event)
            self.collect(dict(event, conversion=True))
            self.collect(dict(event, conversion=True))
            self.assertEqual(self.report(site_key="cms-product", document_id=document).json()["summary"]["conversion_rate_bp"], 10000)
            self.assertIsNone(self.report(site_key="cms-product", document_id=str(uuid4())).json()["summary"]["views_total"])

    def test_project_comparison_weights_dwell_and_search_keeps_period_totals(self):
        with patch("metrics_navigation.main.time", return_value=NOW):
            for project, path, duration in (
                ("personal-blog", "/posts/test/", 2000),
                ("personal-blog", "/posts/test/", 4000),
                ("cms-product", "/cms/", 12000),
            ):
                self.assertEqual(self.collect(dict(self.event, view_id=str(uuid4()), dwell_ms=duration,
                                                  context=context(project, path))).status_code, 204)
            report = self.report(q="CMS").json()
        self.assertIsNone(report["summary"]["unique_visitors"])
        self.assertEqual(report["summary"]["avg_dwell_time_sec"], 6)
        self.assertEqual(report["daily"][0]["views"], 3)
        projects = {row["site_key"]: row for row in report["projects"]}
        self.assertEqual(projects["personal-blog"]["avg_dwell_time_sec"], 3)
        self.assertIsNone(projects["personal-landing"]["views_total"])
        self.assertEqual([row["path"] for row in report["top"]], ["/cms/"])

    def test_adopted_document_merges_unassigned_views_only_from_its_original_route(self):
        document = str(uuid4())
        with patch("metrics_navigation.main.time", return_value=NOW):
            for path, owner in (("/posts/test/", None), ("/posts/test/", document),
                                ("/posts/test/", str(uuid4())), ("/posts/other/", None)):
                self.assertEqual(self.collect(dict(self.event, view_id=str(uuid4()),
                                                  context=context("personal-blog", path, owner))).status_code, 204)
            report = self.report(site_key="personal-blog", document_id=document, historical_path="/posts/test/").json()
        self.assertEqual(report["summary"]["views_total"], 2)
        self.assertEqual(report["top"], [{"site_key": "personal-blog", "path": "/posts/test/",
                                          "document_id": document, "views": 2}])
