"""Schemas, enums y OpenAPI del contrato simplificado."""

import unittest

from pydantic import ValidationError

from app.domain.enums import MetadataExpectedType, TemplateTargetType
from app.main import app
from app.schemas.template import MetadataContractItem, TemplateCreateRequest, TemplateUpdateRequest


class TemplateSchemaTests(unittest.TestCase):
    def test_target_enum_has_only_post_and_landing(self):
        self.assertEqual({value.value for value in TemplateTargetType}, {"POST", "LANDING"})

    def test_metadata_enum_has_only_four_types(self):
        self.assertEqual({value.value for value in MetadataExpectedType}, {"STRING", "INTEGER", "BOOLEAN", "DATE"})

    def test_each_expected_type_is_accepted(self):
        for expected in MetadataExpectedType:
            item = MetadataContractItem(field_key="fixture", expected_type=expected, is_required=True)
            self.assertEqual(item.expected_type, expected)

    def test_metadata_item_forbids_extra_fields(self):
        with self.assertRaises(ValidationError):
            MetadataContractItem(field_key="fixture", expected_type="STRING", is_required=True, extra="unexpected")

    def test_names_and_keys_are_trimmed_before_duplicate_validation(self):
        request = TemplateCreateRequest(
            name="  Nombre ficticio  ", target_type="POST", is_default=True, allow_published_edit=False,
            metadata_contract=[{"field_key": " category ", "expected_type": "STRING", "is_required": True}],
            layout_structure={},
        )
        self.assertEqual(request.name, "Nombre ficticio")
        self.assertEqual(request.metadata_contract[0].field_key, "category")

    def test_put_requires_editable_fields_and_allows_optional_immutable_assertions(self):
        fields = TemplateUpdateRequest.model_fields
        self.assertEqual({name for name, field in fields.items() if field.is_required()},
                         {"name", "is_default", "metadata_contract", "layout_structure"})
        self.assertEqual({name for name, field in fields.items() if not field.is_required()},
                         {"target_type", "allow_published_edit"})


class TemplateOpenAPITests(unittest.TestCase):
    def test_all_five_operations_declare_bearer(self):
        paths = app.openapi()["paths"]
        for path, methods in {
            "/api/v1/templates": {"post", "get"},
            "/api/v1/templates/{template_id}": {"get", "put", "delete"},
        }.items():
            self.assertEqual(set(paths[path]), methods)
            for method in methods:
                self.assertEqual(paths[path][method]["security"], [{"AdminBearer": []}])

    def test_only_creation_declares_idempotency_and_query_parameters_remain_optional(self):
        paths = app.openapi()["paths"]
        parameters = paths["/api/v1/templates"]["get"]["parameters"]
        self.assertEqual([(p["name"], p["in"], p["required"]) for p in parameters],
                         [(name, "query", False) for name in ("target_type", "cursor", "limit")])
        for path, operations in paths.items():
            if path.startswith("/api/v1/templates"):
                for operation in operations.values():
                    names = {p["name"] for p in operation.get("parameters", [])}
                    if operation is paths["/api/v1/templates"]["post"]:
                        key, = [p for p in operation["parameters"] if p["name"] == "Idempotency-Key"]
                        self.assertEqual((key["in"], key["required"]), ("header", False))
                    else:
                        self.assertNotIn("Idempotency-Key", names)
        delete = paths["/api/v1/templates/{template_id}"]["delete"]
        self.assertEqual([(p["name"], p["in"], p["required"]) for p in delete["parameters"]],
                         [("template_id", "path", True), ("fallback_template_id", "query", False)])
        self.assertNotIn("requestBody", delete)

    def test_request_response_schemas_are_public_contracts(self):
        specification = app.openapi()
        paths = specification["paths"]
        for path, method, name in (
            ("/api/v1/templates", "post", "TemplateCreateRequest"),
            ("/api/v1/templates/{template_id}", "put", "TemplateUpdateRequest"),
        ):
            schema = paths[path][method]["requestBody"]["content"]["application/json"]["schema"]
            self.assertEqual(schema["$ref"], "#/components/schemas/" + name)
            self.assertFalse(specification["components"]["schemas"][name]["additionalProperties"])
        self.assertNotIn("TemplateModel", specification["components"]["schemas"])
