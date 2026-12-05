from datetime import date
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
import httpx2

from app.api.dependencies.auth import get_current_admin
from app.api.v1.endpoints.documents import get_document_service
from app.api.v1.endpoints import metrics
from app.main import app
from app.schemas.metrics import AudienceReport


class MetricsTests(unittest.TestCase):
    def setUp(self):
        self.service = Mock()
        self.enterContext(patch.dict(app.dependency_overrides, {get_document_service: lambda: self.service}))
        self.client = self.enterContext(TestClient(app))
        self.document = uuid4()
        self.params = {"date_from": "2026-12-10", "date_to": "2026-12-11"}
        self.path = f"/api/v1/documents/{self.document}/metrics"

    def authorized(self, status="PUBLICADO"):
        app.dependency_overrides[get_current_admin] = lambda: object()
        self.service.get_document.return_value = SimpleNamespace(status=status, site_key="personal-blog")

    def test_auth_first_and_draft_conflict(self):
        self.assertEqual(self.client.get(self.path, params=self.params).status_code, 401)
        self.service.get_document.assert_not_called()
        for status in ("BORRADOR", "EN_REVISION"):
            self.authorized(status)
            self.assertEqual(self.client.get(self.path, params=self.params).status_code, 409)

    def test_observed_zero_survives_and_missing_fields_are_explicit(self):
        self.authorized("ARCHIVADO")
        report = AudienceReport(metric_reference_id="a" * 64,
                                summary=dict(views_total=2, unique_visitors=1, avg_dwell_time_sec=0,
                                             bounce_rate_bp=None, conversion_rate_bp=None),
                                daily=[dict(date=date(2026, 12, 10), views=2)], top=[])
        with patch.object(metrics, "external_report", AsyncMock(return_value=report)):
            result = self.client.get(self.path, params=self.params)
            self.assertEqual(result.status_code, 503)
            self.assertEqual(result.json()["code"], "METRICS_INCOMPLETE")
            self.assertEqual(result.json()["available"]["avg_dwell_time_sec"], 0)
            self.assertIn("ad_impressions", result.json()["unavailable"])
            self.assertEqual(self.client.get("/api/v1/metrics", params=self.params).json()["summary"]["views_total"], 2)

    def test_timeout_and_invalid_dates(self):
        self.authorized()
        with patch.object(metrics, "external_report", AsyncMock(side_effect=TimeoutError)):
            response = self.client.get(self.path, params=self.params)
            self.assertEqual(response.status_code, 504)
            self.assertEqual(response.json(), {"code": "METRICS_TIMEOUT"})
        self.assertEqual(self.client.get(self.path, params=dict(self.params, date_to="2026-12-10")).status_code, 422)

    def test_public_report_forwards_project_value_and_private_token(self):
        self.authorized()
        provider = AsyncMock()
        provider.get.return_value = httpx2.Response(200, request=httpx2.Request("GET", "http://localhost"),
            json={"metric_reference_id": "b" * 64, "summary": dict(views_total=None, unique_visitors=None,
                  avg_dwell_time_sec=None, bounce_rate_bp=None, conversion_rate_bp=None),
                  "daily": [{"date": "2026-12-10", "views": None}], "top": []})
        with patch.dict("os.environ", {"METRICS_SERVICE_ORIGIN": "http://localhost:8017",
                                        "METRICS_QUERY_TOKEN": "fixture-private-query-secret-00000"}), \
             patch.object(metrics.httpx2, "AsyncClient") as client:
            client.return_value.__aenter__.return_value = provider
            result = self.client.get("/api/v1/metrics", params=dict(self.params, site_key="personal-blog"))
        self.assertEqual(result.status_code, 200)
        self.assertEqual(provider.get.call_args.kwargs["params"]["site_key"], "personal-blog")
        self.assertEqual(provider.get.call_args.kwargs["headers"]["Authorization"],
                         "Bearer fixture-private-query-secret-00000")
