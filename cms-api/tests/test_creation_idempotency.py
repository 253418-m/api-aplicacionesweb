"""Altas idempotentes mediante HTTP y conexiones PostgreSQL independientes."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from sqlalchemy import BigInteger, cast, create_engine, func, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from uuid6 import uuid7

from app.core.exceptions import DomainConflict
from app.domain.review import review_hash
from app.infrastructure.database.idempotency_repository import SQLAlchemyIdempotencyRepository
from app.infrastructure.database.models import AdminUserModel, DocumentModel, ReviewIdempotencyModel, TemplateModel
from app.schemas.document import DocumentCreateRequest
from app.schemas.template import TemplateCreateRequest
from app.services.idempotency import IdempotencyKey
from app.services.document_service import DocumentService
from app.services.template_service import TemplateService
from tests import test_documents, test_templates
from tests.auth_support import AUTH_USER_ID, FIXTURE_TIME, fixture_password_hash, signed_fixture_token
from tests.postgresql import PostgreSQLTestCase, TEST_DATABASE_URL


ROUTES = ("/api/v1/templates", "/api/v1/documents")


class CreationHTTPTests(test_documents.DocumentHTTPTestCase):
    def payload_for(self, route, label="original"):
        if route == ROUTES[0]:
            return test_templates.create_payload(name=f"Plantilla {label}", is_default=False,
                                                 layout_structure={"z": {"b": 1, "a": 2}, "a": []})
        return self.payload(slug=f"alta-{label}")

    def post(self, route, payload, key="test-creation", *, headers=None):
        headers = dict(self.headers if headers is None else headers)
        if key is not None:
            headers["Idempotency-Key"] = key
        return self.client.post(route, json=payload, headers=headers)

    def test_replays_exact_body_after_resource_changes(self):
        for route in ROUTES:
            with self.subTest(route=route):
                payload = self.payload_for(route)
                first = self.post(route, payload)
                self.assertEqual(first.status_code, 201, first.text)
                resource = first.json()
                if route == ROUTES[0]:
                    changed = self.put(resource, name="Plantilla editada")
                else:
                    changed = self.put_document(resource, title="Documento editado")
                self.assertEqual(changed.status_code, 200, changed.text)
                replay = self.post(route, dict(reversed(list(payload.items()))))
                self.assertEqual((replay.status_code, replay.content), (201, first.content))
                self.assertNotEqual(changed.content, first.content)
                collision = self.post(route, self.payload_for(route, "diferente"))
                self.assertEqual(collision.status_code, 409)
                self.assertIn("Idempotency-Key", collision.json()["detail"])

    def test_same_key_is_isolated_by_route_and_authenticated_user(self):
        second_id = uuid7()
        self.connection.execute(AdminUserModel.__table__.insert().values(
            user_id=second_id, username="segundo-fixture", password_hash=fixture_password_hash(),
            is_active=True, created_at=FIXTURE_TIME, updated_at=FIXTURE_TIME,
        ))
        second = {"Authorization": "Bearer " + signed_fixture_token(sub=str(second_id))}
        for route in ROUTES:
            with self.subTest(route=route):
                first = self.post(route, self.payload_for(route))
                other_actor = self.post(route, self.payload_for(route, "segundo"), headers=second)
                self.assertEqual((first.status_code, other_actor.status_code), (201, 201))
                self.assertNotEqual(first.content, other_actor.content)
                same_actor = self.post(route, self.payload_for(route, "segundo"), headers=second)
                self.assertEqual(same_actor.content, other_actor.content)
        self.assertEqual(self.connection.scalar(select(func.count()).select_from(ReviewIdempotencyModel)), 4)

    def test_authentication_and_authorization_are_required_even_on_replay(self):
        for route in ROUTES:
            with self.subTest(route=route):
                payload = self.payload_for(route)
                self.assertEqual(self.post(route, payload).status_code, 201)
                self.assertEqual(self.post(route, payload, headers={}).status_code, 401)
                self.connection.execute(update(AdminUserModel).where(AdminUserModel.user_id == AUTH_USER_ID)
                                        .values(is_active=False))
                self.assertEqual(self.post(route, payload).status_code, 403)
                self.connection.execute(update(AdminUserModel).where(AdminUserModel.user_id == AUTH_USER_ID)
                                        .values(is_active=True))

    def test_key_validation_and_legacy_requests(self):
        for route in ROUTES:
            with self.subTest(route=route):
                payload = self.payload_for(route)
                for key in ("", "a b", "x" * 129):
                    self.assertEqual(self.post(route, payload, key).status_code, 422)
                duplicate = self.client.post(route, json=payload, headers=[
                    *self.headers.items(), ("Idempotency-Key", "first"), ("Idempotency-Key", "second"),
                ])
                self.assertEqual(duplicate.status_code, 422)
                self.assertEqual(self.post(route, payload, None).status_code, 201)
                self.assertEqual(self.post(route, payload, None).status_code, 409)
        self.assertEqual(self.connection.scalar(select(func.count()).select_from(ReviewIdempotencyModel)), 0)

    def test_expired_key_uses_current_business_rules_and_can_be_reused(self):
        for route in ROUTES:
            with self.subTest(route=route):
                payload = self.payload_for(route)
                self.assertEqual(self.post(route, payload).status_code, 201)
                expiry = self.connection.scalar(text(
                    "SELECT max(expires_at) - clock_timestamp() FROM review_idempotency"
                ))
                self.assertGreater(expiry.total_seconds(), 86390)
                self.assertLessEqual(expiry.total_seconds(), 86400)
                self.connection.execute(text("UPDATE review_idempotency SET expires_at = clock_timestamp()"))
                self.assertEqual(self.post(route, payload).status_code, 409)
                third = self.post(route, self.payload_for(route, "reutilizada"))
                self.assertEqual(third.status_code, 201, third.text)
                self.assertEqual(self.post(route, self.payload_for(route, "reutilizada")).content, third.content)

    def test_receipt_failure_rolls_back_creation_and_allows_retry(self):
        original = SQLAlchemyIdempotencyRepository.save_receipt

        def fail(repository, *args):
            original(repository, *args)
            raise SQLAlchemyError("fracaso sintético tras escribir el recibo")

        for index, route in enumerate(ROUTES):
            with self.subTest(route=route):
                payload = self.payload_for(route)
                before = (self.rows(), self.document_rows())
                with patch.object(SQLAlchemyIdempotencyRepository, "save_receipt", fail):
                    self.assertEqual(self.post(route, payload).status_code, 503)
                self.assertEqual((self.rows(), self.document_rows()), before)
                self.assertEqual(self.connection.scalar(select(func.count()).select_from(ReviewIdempotencyModel)), index)
                self.assertEqual(self.post(route, payload).status_code, 201)

    def test_document_fingerprint_covers_blocks_style_metadata_and_effective_project(self):
        route = ROUTES[1]
        payload = self.payload_for(route)
        del payload["content"]
        payload["canvas_blocks"] = [
            {"block_type": "PARAGRAPH", "order_index": 1, "content_payload": {"text": "Texto"}, "style_config": {}},
        ]
        first = self.post(route, payload)
        self.assertEqual(first.status_code, 201, first.text)
        explicit = {**payload, "site_key": "personal-blog"}
        self.assertEqual(self.post(route, explicit).content, first.content)
        changes = [
            {**payload, "metadata_values": {"category": "Otra"}},
            {**payload, "site_key": "cms-product"},
            {**payload, "canvas_blocks": [{**payload["canvas_blocks"][0], "style_config": {"alignment": "right"}}]},
            {**payload, "canvas_blocks": [{**payload["canvas_blocks"][0], "content_payload": {"text": "Otra"}}]},
        ]
        for changed in changes:
            result = self.post(route, changed)
            self.assertEqual(result.status_code, 409, result.text)
            self.assertIn("Idempotency-Key", result.json()["detail"])


class CreationConcurrencyTests(PostgreSQLTestCase):
    def setUp(self):
        super().setUp()
        schema = f"creation_fixture_{uuid7().hex}"
        with self.engine.begin() as connection:
            connection.execute(text(f"CREATE SCHEMA {schema}"))
            for table in ("templates", "documents", "canvas_blocks", "review_idempotency"):
                connection.execute(text(f"CREATE TABLE {schema}.{table} (LIKE public.{table} INCLUDING ALL)"))

        def drop_schema():
            with self.engine.begin() as connection:
                connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))

        self.addCleanup(drop_schema)
        isolated = create_engine(TEST_DATABASE_URL, connect_args={
            "options": f"-csearch_path={schema} -cstatement_timeout=5000",
        })
        self.addCleanup(isolated.dispose)
        self.sessions = sessionmaker(bind=isolated, expire_on_commit=False, autoflush=False)

    def compete(self, create, resume, resource_type):
        key = IdempotencyKey(uuid7(), "same-key")
        entered, release = Event(), Event()
        original = SQLAlchemyIdempotencyRepository.save_receipt

        def pause(repository, *args):
            original(repository, *args)
            entered.set()
            if not release.wait(timeout=5):
                raise AssertionError("No se liberó la creación.")

        with patch.object(SQLAlchemyIdempotencyRepository, "save_receipt", pause), ThreadPoolExecutor() as pool:
            first = pool.submit(create, key)
            try:
                self.assertTrue(entered.wait(timeout=4))
                with self.assertRaisesRegex(DomainConflict, "en curso"):
                    pool.submit(resume, key).result(timeout=3)
            finally:
                release.set()
            created = first.result(timeout=5)
        scope = review_hash([str(key.actor_id), "POST", f"/api/v1/{resource_type.__tablename__}", key.value])
        lock_key = int.from_bytes(bytes.fromhex(scope[:16]), "big", signed=True)
        with self.sessions.begin() as session:
            session.execute(select(func.pg_advisory_xact_lock(cast(lock_key, BigInteger))))
            self.assertEqual(resume(key), created)
        with self.sessions() as session:
            self.assertEqual(session.scalar(select(func.count()).select_from(resource_type)), 1)
            self.assertEqual(session.scalar(select(func.count()).select_from(ReviewIdempotencyModel)), 1)

    def test_concurrent_template_creation_and_replay_by_a_new_service(self):
        request = TemplateCreateRequest.model_validate(test_templates.create_payload())
        first = TemplateService(self.sessions)
        self.compete(lambda key: first.create_template(request, key=key),
                     lambda key: TemplateService(self.sessions).create_template(request, key=key), TemplateModel)

    def test_concurrent_document_creation_and_replay_by_a_new_service(self):
        template = TemplateService(self.sessions).create_template(
            TemplateCreateRequest.model_validate(test_templates.create_payload()))
        request = DocumentCreateRequest(title="Prueba", slug="fixture-concurrente", content_type="POST",
                                        template_id=template.template_id, metadata_values={}, content="Texto")
        first = DocumentService(self.sessions)
        self.compete(lambda key: first.create_document(request, key=key),
                     lambda key: DocumentService(self.sessions).create_document(request, key=key),
                     DocumentModel)
