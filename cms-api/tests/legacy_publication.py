"""Regresión del flujo anterior, nunca compuesto por la API productiva."""

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, nullcontext
from datetime import datetime, timezone
import logging
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import event, func, select
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import DBAPIError, IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessRuleViolation, DomainConflict, ResourceNotFound
from app.domain.enums import DocumentContentType, DocumentStatus
from app.domain.projects import SiteKey
from app.domain.review import editorial_data, review_hash
from app.infrastructure.database.document_repository import SQLAlchemyDocumentRepository
from app.infrastructure.database.models import DocumentModel
from app.schemas.document import (
    DocumentEditResponse, DocumentPublishRequest, DocumentPublishResponse, DocumentResponse, DocumentUpdateRequest,
    FrozenTemplate,
)
from app.services.document_content import markdown_for_publication, prepare_canvas
from app.services.document_service import DocumentOperationFailure, DocumentService, DocumentStorageUnavailable
from app.services.idempotency import IdempotencyKey, IdempotencyReceipt, PostIdempotency
from app.services.quarto_export import QuartoCollisionError, QuartoExporter, QuartoExportError, QuartoPostSource
from app.services.quarto_render import QuartoRenderError, QuartoRenderReceipt, QuartoRenderService


logger = logging.getLogger("app.services.document_service")
logger.setLevel(logging.INFO)
_QUARTO_LOCK_ID = 4850171141436910677


class LegacyRepository(SQLAlchemyDocumentRepository):
    def __init__(self, session: Session, publication_locks: ExitStack) -> None:
        super().__init__(session)
        self._publication_locks = publication_locks

    def lock_quarto_publication(self) -> None:
        connection = self._session.connection()
        self._publication_locks.callback(self._unlock_quarto, connection)
        connection.execute(select(func.pg_advisory_lock(_QUARTO_LOCK_ID)))

    @staticmethod
    def _unlock_quarto(connection: Connection) -> None:
        if connection.invalidated:
            return
        try:
            connection.execute(select(func.pg_advisory_unlock(_QUARTO_LOCK_ID)))
        except SQLAlchemyError:
            connection.invalidate()
            logger.error("quarto_publication_unlock_failed")


class QuartoExportUnavailable(DocumentOperationFailure):
    """Fallo de exportación del flujo histórico."""


class QuartoRenderUnavailable(DocumentOperationFailure):
    """Fallo de publicación del flujo histórico."""


class LegacyDocumentService(DocumentService):
    def __init__(self, session_factory: Callable[[], Session], quarto_exporter: QuartoExporter,
                 quarto_render_service: QuartoRenderService) -> None:
        super().__init__(session_factory)
        self._quarto_exporter = quarto_exporter
        self._quarto_render_service = quarto_render_service

    @contextmanager
    def _legacy_transaction(self, quarto: ExitStack | None = None) -> Iterator[tuple[Session, ExitStack | None]]:
        try:
            with ExitStack() as resources:
                session = resources.enter_context(self._session_factory())
                locks = None
                if quarto is not None:
                    bind = session.get_bind()
                    if isinstance(bind, Engine):
                        session.bind = resources.enter_context(bind.connect())
                    locks = resources.enter_context(ExitStack())
                with quarto if quarto is not None else nullcontext():
                    if quarto is None:
                        with session.begin():
                            yield session, locks
                    else:
                        with self._quarto_commit(session, quarto):
                            yield session, locks
                    if quarto is not None:
                        quarto.pop_all()
        except IntegrityError as error:
            state = getattr(error.orig, "sqlstate", None)
            constraint = getattr(getattr(error.orig, "diag", None), "constraint_name", None)
            if state == "23505" and constraint == "uq_documents_slug":
                raise DomainConflict("Ya existe un Document con ese slug.") from None
            if state == "23503" and constraint == "fk_documents_template_id_templates":
                raise ResourceNotFound("Template no encontrada.") from None
            raise DocumentStorageUnavailable("Servicio de Documents no disponible.") from None
        except SQLAlchemyError:
            raise DocumentStorageUnavailable("Servicio de Documents no disponible.") from None

    @staticmethod
    @contextmanager
    def _quarto_commit(session: Session, effects: ExitStack) -> Iterator[None]:
        commit_started = False
        connection = None

        def mark_commit(*_args) -> None:
            nonlocal commit_started
            commit_started = True

        try:
            with session.begin():
                yield
                # Separar errores de escritura de una posible pérdida del acuse de COMMIT.
                session.flush()
                connection = session.connection()
                event.listen(connection, "commit", mark_commit)
                event.listen(connection, "release_savepoint", mark_commit)
        except BaseException as error:
            state = getattr(getattr(error, "orig", None), "sqlstate", "") or ""
            rejected = (
                isinstance(error, DBAPIError) and not error.connection_invalidated
                and (state.startswith("23") or state in {"40001", "40P01"})
            )
            if commit_started and not rejected:
                effects.pop_all()
                logger.error("quarto_commit_outcome_unknown")
                if isinstance(error, Exception):
                    raise DocumentStorageUnavailable(
                        "No se pudo confirmar el commit. Se requiere verificar el estado antes de compensar Quarto."
                    ) from None
            raise
        finally:
            if connection is not None:
                event.remove(connection, "commit", mark_commit)
                event.remove(connection, "release_savepoint", mark_commit)

    @contextmanager
    def _legacy_repository(self, quarto: ExitStack | None = None) -> Iterator[LegacyRepository]:
        with self._legacy_transaction(quarto) as (session, locks):
            yield LegacyRepository(session, locks)

    @staticmethod
    def _compensate(recover: Callable, receipt=None) -> None:
        logger.warning("compensation_started")
        try:
            if receipt is None:
                recover()
            else:
                recover(receipt)
        except (QuartoRenderError, QuartoExportError):
            raise QuartoRenderUnavailable("No fue posible compensar el cambio local en Quarto.") from None

    def _render(self, effects: ExitStack, slug: str, *, expect_post: bool = True) -> QuartoRenderReceipt:
        try:
            rendered = self._quarto_render_service.render_site(slug, expect_post=expect_post)
        except QuartoRenderError:
            message = "No fue posible generar el sitio Quarto." if expect_post else "No fue posible actualizar el sitio Quarto."
            raise QuartoRenderUnavailable(message) from None
        effects.callback(self._compensate, rendered.restore)
        return rendered

    @staticmethod
    def _post_source(document: DocumentModel) -> QuartoPostSource:
        if document.published_at is None:
            raise DomainConflict("El POST carece de una fecha de publicación verificable para regenerar Quarto.")
        return QuartoPostSource(document.title, document.metadata_values or {}, document.content,
                                document.published_at.astimezone(timezone.utc))

    def update_document(self, document_id: UUID, request: DocumentUpdateRequest, *, key: IdempotencyKey | None = None) -> DocumentEditResponse:
        effects = ExitStack()
        rendered = None
        with self._legacy_repository(effects) as repository:
            repository.lock_template_catalog()
            document = self._require(repository, document_id, write=True)
            if document.status == DocumentStatus.ARCHIVADO:
                raise DomainConflict("Un Document archivado no puede modificarse.")
            published = document.status == DocumentStatus.PUBLICADO
            if document.status not in {DocumentStatus.BORRADOR, DocumentStatus.EN_REVISION, DocumentStatus.PUBLICADO}:
                raise DomainConflict("El estado del Document no permite edición.")
            if request.site_key is not None and request.site_key != document.site_key:
                if document.site_key is not None or document.status != DocumentStatus.BORRADOR:
                    raise DomainConflict("No se puede cambiar el proyecto asignado a este Document.")
                self._validate_project(request.site_key, document.content_type)
                document.site_key = request.site_key.value
            previous = None
            previous_version = None
            if published:
                snapshot = FrozenTemplate.from_stored(document.frozen_template)
                if snapshot is None:
                    raise DomainConflict("La publicación histórica carece de un frozen_template válido para editar.")
                if not snapshot.allow_published_edit:
                    raise DomainConflict("El frozen_template no permite editar esta publicación.")
                if request.template_id != document.template_id or request.slug != document.slug:
                    raise DomainConflict("No se puede cambiar la plantilla ni el slug de una publicación.")
                contract = [item.model_dump(mode="json") for item in snapshot.metadata_contract]
                previous_version = (review_hash(editorial_data(document)), document.content)
                if document.content_type == DocumentContentType.POST:
                    previous = self._post_source(document)
            else:
                templates = repository.get_templates({document.template_id, request.template_id})
                self._template(templates, document.template_id, document.content_type)
                target = self._template(templates, request.template_id, document.content_type)
                contract = target.metadata_contract
            content, blocks = prepare_canvas(
                document.canvas_blocks, document.content_type, document.content,
                request.content, request.canvas_blocks,
            )
            self._validate(contract, request.metadata_values, content, published=published)
            self._unique_slug(repository, request.slug, document_id)
            if blocks is not None:
                repository.replace_canvas(document, blocks)
            for key, value in request.model_dump(mode="python", exclude={"site_key", "canvas_blocks", "content"}).items():
                setattr(document, key, value)
            document.content = content
            if published and previous_version == (review_hash(editorial_data(document)), content):
                review, report = repository.get_active_review(document_id) or (None, None)
                unchanged = DocumentEditResponse.model_validate(document)
                unchanged.latest_review, _ = self._review_for_version(document, review, report)
                return unchanged
            if published:
                markdown_for_publication(document.canvas_blocks, document.content_type, content)
                if previous is not None:
                    repository.lock_quarto_publication()
                    try:
                        replaced = self._quarto_exporter.replace_post(document.slug, previous, self._post_source(document))
                    except QuartoCollisionError:
                        raise DomainConflict("La fuente Quarto no coincide con la versión editorial publicada.") from None
                    except QuartoExportError:
                        raise QuartoExportUnavailable("No fue posible actualizar la fuente Quarto.") from None
                    effects.callback(self._compensate, self._quarto_exporter.restore_replacement, replaced)
                    rendered = self._render(effects, document.slug)
            document.updated_at = datetime.now(timezone.utc)
            if published or document.status == DocumentStatus.EN_REVISION:
                repository.invalidate_review(document.document_id, document.updated_at)
            if document.status == DocumentStatus.EN_REVISION:
                document.status = DocumentStatus.BORRADOR
            repository.update(document)
            response = DocumentEditResponse.model_validate(document)
            response.recompilation_triggered = rendered is not None
        if rendered is not None:
            rendered.finalize()
        return response

    def publish_document(
        self, document_id: UUID, request: DocumentPublishRequest | None = None, *, key: IdempotencyKey | None = None,
    ) -> DocumentPublishResponse | IdempotencyReceipt:
        request = request or DocumentPublishRequest()
        effects = ExitStack()
        rendered = None
        with self._legacy_transaction(effects) as (session, locks):
            idempotency = None
            if key is not None:
                idempotency = PostIdempotency(
                    session, key, f"/api/v1/documents/{document_id}/publish", request.model_dump(mode="json"),
                )
                if (receipt := idempotency.replay()) is not None:
                    return receipt
            repository = LegacyRepository(session, locks)
            repository.lock_template_catalog()
            document = self._require(repository, document_id, write=True)
            if document.status not in {DocumentStatus.BORRADOR, DocumentStatus.EN_REVISION}:
                raise DomainConflict("Solo puede publicarse un BORRADOR o un Document EN_REVISION.")
            if document.site_key is None:
                raise BusinessRuleViolation("La publicación requiere un proyecto clasificado.")
            self._validate_project(SiteKey(document.site_key), document.content_type)
            template = self._template(repository.get_templates({document.template_id}), document.template_id, document.content_type)
            try:
                snapshot = FrozenTemplate.model_validate(template).model_dump(mode="json")
            except ValidationError:
                raise BusinessRuleViolation("La Template no contiene un snapshot válido para publicar.") from None
            content = markdown_for_publication(document.canvas_blocks, document.content_type, document.content)
            self._validate(snapshot["metadata_contract"], document.metadata_values or {}, content, published=True)
            if not document.title.strip():
                raise BusinessRuleViolation("El título no puede estar vacío al publicar.")
            review, report = repository.get_active_review(document_id) or (None, None)
            applicable, pending = self._review_for_version(document, review, report)
            self._confirm_review(request, applicable, pending)
            now = datetime.now(timezone.utc)
            if document.content_type == DocumentContentType.POST:
                repository.lock_quarto_publication()
                try:
                    exported = self._quarto_exporter.export_post(
                        slug=document.slug, title=document.title, metadata_values=document.metadata_values or {},
                        content=content, published_at=now,
                    )
                except QuartoCollisionError:
                    raise DomainConflict("Ya existe contenido Quarto con ese slug.") from None
                except QuartoExportError:
                    raise QuartoExportUnavailable("No fue posible exportar el contenido a Quarto.") from None
                effects.callback(self._compensate, self._quarto_exporter.remove_export, exported)
                rendered = self._render(effects, document.slug)
            # Los dictámenes completados conservan su asociación. El estado
            # PUBLICADO rechaza cualquier resultado nuevo para este documento.
            if review is not None and applicable is None:
                repository.invalidate_review(document_id, now)
            document.frozen_template = snapshot
            document.status = DocumentStatus.PUBLICADO
            document.published_at = now
            document.updated_at = now
            repository.update(document)
            response = DocumentPublishResponse.model_validate(document)
            response.latest_review = applicable
            response.recompilation_triggered = rendered is not None
            result = idempotency.save(response, status_code=200) if idempotency is not None else response
            if rendered is not None:
                logger.info("db_commit_started")
        if rendered is not None:
            rendered.finalize()
        return result

    def archive_document(
        self, document_id: UUID, *, key: IdempotencyKey | None = None,
    ) -> DocumentResponse | IdempotencyReceipt:
        effects = ExitStack()
        rendered = None
        with self._legacy_transaction(effects) as (session, locks):
            idempotency = None
            if key is not None:
                idempotency = PostIdempotency(session, key, f"/api/v1/documents/{document_id}/archive", {})
                if (receipt := idempotency.replay()) is not None:
                    return receipt
            repository = LegacyRepository(session, locks)
            document = self._require(repository, document_id, write=True)
            if document.status != DocumentStatus.PUBLICADO:
                raise DomainConflict("Solo puede archivarse un Document PUBLICADO.")
            if document.content_type == DocumentContentType.POST:
                repository.lock_quarto_publication()
                try:
                    withdrawn = self._quarto_exporter.withdraw_post(document.slug)
                except QuartoExportError:
                    raise QuartoExportUnavailable("No fue posible retirar el contenido Quarto.") from None
                effects.callback(self._compensate, self._quarto_exporter.restore_withdrawal, withdrawn)
                rendered = self._render(effects, document.slug, expect_post=False)
            document.status = DocumentStatus.ARCHIVADO
            document.updated_at = datetime.now(timezone.utc)
            repository.update(document)
            response = DocumentResponse.model_validate(document)
            result = idempotency.save(response, status_code=200) if idempotency is not None else response
            if rendered is not None:
                logger.info("db_commit_started action=archive")
        if rendered is not None:
            rendered.finalize()
        return result
