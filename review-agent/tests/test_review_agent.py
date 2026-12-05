import json
from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from uuid6 import uuid7

from review_agent.api import MAX_BODY_BYTES
from review_agent.contract import Snapshot
from review_agent.engine import analyze
from review_agent.main import create_app


TOKEN = "token-sintetico-para-pruebas-locales"


def fragment(kind="PARAGRAPH", text="Texto claro.", order=1, **details):
    return {"block_type": kind, "order_index": order, "text": text,
            "block_id": None if kind == "MARKDOWN_LEGACY" else str(uuid7()), **details}


def snapshot(*fragments):
    return {"title": "Ejemplo", "slug": "ejemplo", "content_type": "POST",
            "site_key": "personal-blog", "template_id": str(uuid7()), "metadata_values": {},
            "fragments": list(fragments)}


def findings(*fragments):
    return analyze(Snapshot.model_validate(snapshot(*fragments)))


class EngineTests(TestCase):
    def test_clean_spanish_and_technical_exclusions(self):
        source = (
            "---\ntitle: aquí aquí\n---\n# Introducción\n"
            "¿Sabías que 3,14 es una aproximación? Lee https://ejemplo.invalid/a,a  ahora.\n"
            "La versión 2.1 funciona. Usa \x60foo foo,,\x60 y consulta [el sitio](https://ejemplo.invalid/a,a).\n"
            "\x60\x60\x60python\n###\nrep rep,,\n![](archivo.png)\n\x60\x60\x60\n"
            "    duplicado duplicado,,\n<pre>\nrepite repite\n</pre>\n"
            "> cita cita\n![Una descripción](images/foto.png)\n"
        )
        self.assertEqual(findings(fragment("MARKDOWN_LEGACY", source)), [])
        self.assertEqual(findings(fragment("CODE", "repite repite,, ![](imagen.png)")), [])

    def test_real_language_defects_are_distinct(self):
        block = fragment(text="Sí sí, prueba  esto,, y revisa una coma , por favor.")
        result = findings(block)
        self.assertEqual([item.code for item in result], ["repeated_word", "spacing", "punctuation"])
        self.assertTrue(all(item.severity == "error" and str(item.block_id) == block["block_id"]
                            and item.line is None for item in result))

    def test_readability_uses_threshold_and_suggestion(self):
        words = ("Las guías explican tareas prácticas para equipos editoriales y mantienen el contexto "
                 "necesario durante cada parte del proceso de publicación sin agregar detalles técnicos "
                 "que desvíen la atención de quienes necesitan completar sus actividades durante la jornada laboral.").split()
        self.assertGreater(len(words), 35)
        self.assertEqual(findings(fragment(text=" ".join(words[:35]))), [])
        finding, = findings(fragment(text=" ".join(words)))
        self.assertEqual((finding.code, finding.severity), ("long_sentence", "suggestion"))

    def test_structured_heading_order_and_unknown_level(self):
        first = fragment("HEADING", "Introducción", order=0, level=1)
        second = fragment("HEADING", "Introducción", order=3, level=3)
        third = fragment("HEADING", "", order=4)
        result = findings(second, third, first)
        self.assertEqual([item.code for item in result], ["duplicate_heading", "heading_jump", "empty_heading"])
        self.assertEqual(findings(fragment("HEADING", "Sin nivel"), fragment("HEADING", "Otro", order=2, level=5)), [])

    def test_legacy_lines_with_front_matter_crlf_and_heading_syntax(self):
        block = fragment("MARKDOWN_LEGACY", "---\r\ntitle: Nota\r\n---\r\nTítulo\r\n======\r\n"
                         "### Salto ###\r\n### ###\r\nEste este texto.\r\n![](images/foto.png)\r\n")
        result = findings(block)
        self.assertEqual([(item.code, item.line, item.block_id) for item in result], [
            ("heading_jump", 6, None), ("empty_heading", 7, None), ("repeated_word", 8, None),
            ("empty_markdown_alt", 9, None),
        ])

    def test_images_report_only_known_defects(self):
        blocks = [
            fragment("IMAGE", None, order=1, decorative=False, alt=" "),
            fragment("IMAGE", None, order=2, decorative=True, alt="Descripción"),
            fragment("IMAGE", None, order=3, decorative=True, alt=""),
            fragment("IMAGE", None, order=4, decorative=False, alt="Foto de prueba"),
            fragment("IMAGE", None, order=5),
        ]
        self.assertEqual([item.code for item in findings(*blocks)], ["missing_image_alt", "decorative_image_alt"])

    def test_repeatable_findings_and_report_limit(self):
        block = fragment("MARKDOWN_LEGACY", "Palabra palabra.\n" * 510)
        first = findings(block)
        self.assertEqual(first, findings(block))
        self.assertEqual((len(first), first[-1].line), (500, 500))


class APITests(TestCase):
    def setUp(self):
        with patch.dict("os.environ", {"REVIEW_AGENT_TOKEN": TOKEN}):
            self.client = self.enterContext(TestClient(create_app()))
        self.job = {"review_request_id": str(uuid7()), "document_id": str(uuid7()), "editorial_version": "a" * 64,
                    "language": "es", "snapshot": snapshot(fragment("MARKDOWN_LEGACY", "La la edición."))}

    def post(self, job=None, **kwargs):
        return self.client.post("/v1/reviews", json=self.job if job is None else job,
                                headers={"Authorization": f"Bearer {TOKEN}"}, **kwargs)

    def test_health_and_missing_configuration(self):
        self.assertEqual(self.client.get("/health").json(), {"status": "ok"})
        for token in ("", "short", "x" * 31 + " "):
            with patch.dict("os.environ", {"REVIEW_AGENT_TOKEN": token}), self.assertRaises(RuntimeError):
                create_app()

    def test_requires_bearer_before_reading_body(self):
        for headers in ({}, {"Authorization": "Bearer un-token-incorrecto"}):
            response = self.client.post("/v1/reviews", content="malformed", headers=headers)
            self.assertEqual((response.status_code, response.headers["WWW-Authenticate"]), (401, "Bearer"))

    def test_report_matches_callback_shape_and_correlation(self):
        response = self.post()
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        for key in ("review_request_id", "document_id", "editorial_version"):
            self.assertEqual(result[key], self.job[key])
        report = result["report"]
        self.assertEqual(set(report), {"report_id", "audited_at", "findings"})
        self.assertEqual(UUID(report["report_id"]).version, 7)
        self.assertEqual(datetime.fromisoformat(report["audited_at"]).utcoffset(), timedelta(0))
        self.assertEqual(report["findings"], [
            {"code": "repeated_word", "severity": "error", "line": 1,
             "message": "Palabra consecutiva repetida: «La»."},
        ])
        self.assertEqual(self.post().json()["report"]["findings"], report["findings"])

    def test_invalid_jobs_and_invalid_json_are_redacted(self):
        for changes in ({"review_request_id": str(uuid4())},
                        {"editorial_version": "dato-privado"}, {"language": "en"},
                        {"callback_url": "https://example.invalid"},
                        {"snapshot": snapshot(fragment(), fragment())},
                        {"snapshot": snapshot(fragment(text="a" * 60_001), fragment(text="b" * 60_001, order=2))}):
            with self.subTest(fields=list(changes)):
                response = self.post({**self.job, **changes})
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json(), {"detail": "Encargo de revisión inválido."})
        response = self.client.post("/v1/reviews", content="{", headers={
            "Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json",
        })
        self.assertEqual(response.status_code, 422)

    def test_content_type_and_stream_limits(self):
        headers = {"Authorization": f"Bearer {TOKEN}"}
        self.assertEqual(self.client.post("/v1/reviews", content="{}", headers=headers).status_code, 415)
        headers["Content-Type"] = "application/json"
        chunks = iter([json.dumps(self.job).encode(), b" " * MAX_BODY_BYTES])
        self.assertEqual(self.client.post("/v1/reviews", content=chunks, headers=headers).status_code, 413)
