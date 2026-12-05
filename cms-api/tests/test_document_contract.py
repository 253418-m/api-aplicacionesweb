"""Contrato público y validación de metadatos, sin conexiones globales."""

import unittest

from app.core.exceptions import BusinessRuleViolation
from app.main import app
from app.services.metadata_validation import validate_metadata


class MetadataValidationTests(unittest.TestCase):
    def validate(self, kind, value):
        validate_metadata([{"field_key": "value", "expected_type": kind, "is_required": True}],
                          {"value": value}, True)

    def test_exact_types(self):
        for kind, value in (("STRING", "texto"), ("INTEGER", 0), ("BOOLEAN", False), ("DATE", "2024-02-29")):
            with self.subTest(kind=kind):
                self.validate(kind, value)

    def test_boolean_is_not_integer_and_no_type_coercion(self):
        for kind, value in (("INTEGER", True), ("INTEGER", "3"), ("INTEGER", 3.0),
                            ("BOOLEAN", 1), ("BOOLEAN", "false"), ("STRING", 7), ("STRING", None)):
            with self.subTest(kind=kind, value=value), self.assertRaises(BusinessRuleViolation):
                self.validate(kind, value)

    def test_date_requires_iso_calendar_date(self):
        for value in ("2023-02-29", "20260101", "2026-W01-1", "2026-1-01", "2026-01-01T00:00:00Z", None):
            with self.subTest(value=value), self.assertRaises(BusinessRuleViolation):
                self.validate("DATE", value)

    def test_required_fields_differ_between_draft_and_publication(self):
        contract = [{"field_key": "title", "expected_type": "STRING", "is_required": True}]
        validate_metadata(contract, {}, False)
        with self.assertRaises(BusinessRuleViolation):
            validate_metadata(contract, {}, True)

    def test_optional_missing_is_valid_but_unknown_field_is_not(self):
        contract = [{"field_key": "title", "expected_type": "STRING", "is_required": False}]
        validate_metadata(contract, {}, True)
        with self.assertRaises(BusinessRuleViolation):
            validate_metadata(contract, {"unknown": "value"}, False)


class DocumentOpenAPITests(unittest.TestCase):
    def test_exact_protected_operations(self):
        schema = app.openapi()
        actual = {(path, method) for path, operations in schema["paths"].items()
                  if path.startswith("/api/v1/documents") for method in operations}
        base = "/api/v1/documents"
        self.assertEqual(actual, {(base, "post"), (base, "get"), (base + "/{document_id}", "get"),
                                 (base + "/featured-candidates", "get"),
                                 (base + "/{document_id}", "put"), (base + "/{document_id}", "delete"),
                                 (base + "/{document_id}/publish", "post"),
                                 (base + "/{document_id}/archive", "post"),
                                 (base + "/{document_id}/submit-review", "post"),
                                 (base + "/{document_id}/live-preview-ticket", "post"),
                                 (base + "/{document_id}/metrics", "get"),
                                 (base + "/{document_id}/review-report", "post")})
        for path, method in actual:
            self.assertTrue(schema["paths"][path][method]["security"])
        for action in ("archive", "submit-review"):
            self.assertNotIn("requestBody", schema["paths"][base + "/{document_id}/" + action]["post"])

    def test_publish_body_is_optional_and_snapshot_is_read_only(self):
        schema = app.openapi()
        route = schema["paths"]["/api/v1/documents/{document_id}/publish"]["post"]
        self.assertFalse(route["requestBody"].get("required", False))
        components = schema["components"]["schemas"]
        self.assertEqual(set(components["DocumentPublishRequest"]["properties"]), {
            "override_review_warnings", "review_report_id", "pending_review_request_id",
        })
        for name in ("DocumentCreateRequest", "DocumentUpdateRequest"):
            self.assertNotIn("frozen_template", components[name]["properties"])
        for name in ("DocumentDetailResponse", "DocumentPublishResponse"):
            self.assertIn("frozen_template", components[name]["properties"])

    def test_active_enums_and_public_fields(self):
        schemas = app.openapi()["components"]["schemas"]
        self.assertEqual(schemas["DocumentStatus"]["enum"], ["BORRADOR", "EN_REVISION", "PUBLICADO", "ARCHIVADO"])
        self.assertEqual(schemas["DocumentContentType"]["enum"], ["POST", "LANDING"])
        self.assertEqual(set(schemas["DocumentResponse"]["properties"]), {
            "document_id", "title", "slug", "content_type", "status", "template_id", "metadata_values",
            "content", "created_at", "updated_at", "published_at", "site_key", "project_details"})

    def test_requests_forbid_extra_fields_and_list_filters_are_explicit(self):
        schema = app.openapi()
        for name in ("DocumentCreateRequest", "DocumentUpdateRequest"):
            self.assertFalse(schema["components"]["schemas"][name]["additionalProperties"])
        parameters = schema["paths"]["/api/v1/documents"]["get"]["parameters"]
        self.assertEqual({p["name"] for p in parameters}, {"content_type", "status", "site_key", "title"})

    def test_projects_openapi_has_one_admin_read_operation(self):
        schema = app.openapi()
        operations = schema["paths"]["/api/v1/projects"]
        self.assertEqual(set(operations), {"get"})
        self.assertEqual(operations["get"]["security"], [{"AdminBearer": []}])
        self.assertEqual(set(schema["components"]["schemas"]["SiteKey"]["enum"]),
                         {"personal-blog", "personal-landing", "cms-product"})

    def test_openapi_documents_distinguish_exclusive_writes_and_expanded_detail(self):
        schema = app.openapi()
        base = "/api/v1/documents"
        components = schema["components"]["schemas"]
        for name in ("DocumentCreateRequest", "DocumentUpdateRequest"):
            request = components[name]
            self.assertEqual(request["oneOf"], [{"required": ["content"]}, {"required": ["canvas_blocks"]}])
            discriminated = request["properties"]["canvas_blocks"]["items"]["discriminator"]
            self.assertEqual(discriminated["propertyName"], "block_type")
            self.assertEqual(set(discriminated["mapping"]), {"HEADING", "PARAGRAPH", "CODE", "IMAGE", "MARKDOWN_LEGACY"})
        self.assertIn("canvas_blocks", components["DocumentDetailResponse"]["properties"])
        listing = schema["paths"][base]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
        self.assertEqual(listing["$ref"], "#/components/schemas/DocumentListResponse")

    def test_review_routes_use_distinct_credentials_and_correlation_headers(self):
        schema = app.openapi()
        base = "/api/v1/documents/{document_id}/"
        submit = schema["paths"][base + "submit-review"]["post"]
        receive = schema["paths"][base + "review-report"]["post"]
        self.assertEqual(submit["security"], [{"AdminBearer": []}])
        self.assertEqual(receive["security"], [{"ReviewServiceBearer": []}])
        self.assertIn("202", submit["responses"])
        self.assertIn("200", receive["responses"])
        self.assertEqual({parameter["name"] for parameter in receive["parameters"] if parameter["in"] == "header"},
                         {"Idempotency-Key", "Review-Request-Id", "Review-Version"})
