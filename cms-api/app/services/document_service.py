"""Operaciones editoriales y aceptación transaccional de entregas."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from uuid6 import uuid7

from app.core.exceptions import BusinessRuleViolation, DomainConflict, DomainError, ResourceNotFound
from app.domain.enums import DocumentContentType, DocumentStatus
from app.domain.projects import PROJECTS, SiteKey
from app.domain.public_landing import managed_landing, validate_landing_canvas
from app.domain.review import editorial_data, review_hash
from app.infrastructure.database.document_repository import SQLAlchemyDocumentRepository
from app.infrastructure.database.models import DocumentModel, ReviewReportModel, ReviewRequestModel, TemplateModel
from app.repositories.interfaces import DocumentRepository
from app.schemas.document import (
    DocumentArchiveAcceptedResponse, DocumentCreateRequest, DocumentDeferredEditResponse,
    DocumentDeferredPublishResponse, DocumentDetailResponse, DocumentEditResponse, DocumentPublishRequest,
    DocumentPublishResponse, DocumentResponse, DocumentUpdateRequest, FeaturedArticleCandidate, FrozenTemplate,
)
from app.schemas.review import ReviewReportSchema
from app.services.delivery_queue import DeliveryQueue, live_article_ids
from app.services.document_content import markdown_for_publication, prepare_canvas
from app.services.idempotency import IdempotencyKey, IdempotencyReceipt, PostIdempotency
from app.services.metadata_validation import validate_metadata
from app.services.media import record_references


class DocumentStorageUnavailable(DomainError):
    """Fallo operativo seguro para la capa HTTP."""


class DocumentOperationFailure(DomainError):
    """Fallo de procesamiento seguro para la capa HTTP."""


class DocumentService:
    def __init__(self, session_factory: Callable[[], Session], delivery: DeliveryQueue | None = None) -> None:
        self._session_factory = session_factory
        self._delivery = delivery or DeliveryQueue(None)

    @staticmethod
    def _set_featured(session: Session, document: DocumentModel, request: DocumentUpdateRequest, layout: dict) -> None:
        for field, project in (("featured_article_ids", False), ("featured_project_ids", True)):
            if field not in request.model_fields_set:
                continue
            if document.site_key != SiteKey.PERSONAL_LANDING or layout.get("public_layout") != "professional-v1":
                raise BusinessRuleViolation("Los destacados corresponden a la landing profesional.")
            selection = getattr(request, field)
            if selection is None:
                setattr(document, field, None)
                continue
            values = [str(value) for value in selection]
            added = set(values) - set(getattr(document, field) or [])
            if added:
                published = set(session.scalars(select(DocumentModel.document_id).where(
                    DocumentModel.document_id.in_([UUID(value) for value in added]),
                    DocumentModel.status == DocumentStatus.PUBLICADO,
                    DocumentModel.content_type == DocumentContentType.POST,
                    DocumentModel.project_details.is_not(None) if project else DocumentModel.project_details.is_(None),
                )))
                if added - ({str(value) for value in published} & live_article_ids(session, project=project)):
                    raise BusinessRuleViolation("Selecciona publicaciones con entrega pública activa.")
            setattr(document, field, values)

    @staticmethod
    def _set_project_details(document, request, *, published=False) -> None:
        if "project_details" not in request.model_fields_set:
            return
        value = request.project_details
        if value is not None and (document.content_type != DocumentContentType.POST
                                  or document.site_key != SiteKey.PERSONAL_BLOG):
            raise BusinessRuleViolation("Los proyectos editoriales pertenecen al blog personal.")
        if published and (value is None) != (document.project_details is None):
            raise DomainConflict("La clasificación pública y la ruta del documento son inmutables.")
        if value is not None and document.slug in {"puravida", "index"}:
            raise DomainConflict("La ruta pertenece al catálogo o a un proyecto histórico.")
        document.project_details = value.model_dump(mode="json") if value is not None else None

    @staticmethod
    def _validate_public_project(document) -> None:
        details = document.project_details
        if details is not None and (not document.cover or not all(
            details[key] for key in ("description", "technologies", "objective", "problem", "solution", "results")
        )):
            raise BusinessRuleViolation("Completa la portada, tecnologías, descripción, objetivo, problema, solución y resultados.")

    @staticmethod
    def _mutation_payload(request: DocumentUpdateRequest) -> dict:
        payload = request.model_dump(mode="json")
        for key in {"cover", "featured_article_ids", "featured_project_ids", "project_details"} - request.model_fields_set:
            payload.pop(key)
        return payload

    @contextmanager
    def _transaction(self, *, mutation: bool = False) -> Iterator[Session]:
        try:
            with self._session_factory() as session, session.begin():
                if mutation:
                    session.execute(text("SET LOCAL lock_timeout = '7s'"))
                yield session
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

    @contextmanager
    def _repository(self) -> Iterator[DocumentRepository]:
        with self._transaction() as session:
            yield SQLAlchemyDocumentRepository(session)

    @staticmethod
    def _require(repository: DocumentRepository, document_id: UUID, *, write: bool = False) -> DocumentModel:
        document = repository.get_by_id(document_id, for_update=write)
        if document is None:
            raise ResourceNotFound("Document no encontrado.")
        return document

    @staticmethod
    def _template(templates: dict[UUID, TemplateModel], template_id: UUID, content_type: str) -> TemplateModel:
        template = templates.get(template_id)
        if template is None:
            raise ResourceNotFound("Template no encontrada.")
        if template.retired_at is not None:
            raise BusinessRuleViolation("La Template está retirada.")
        if template.target_type != content_type:
            raise BusinessRuleViolation("La Template no coincide con el content_type del Document.")
        return template

    @staticmethod
    def _unique_slug(repository: DocumentRepository, slug: str, document_id: UUID | None = None) -> None:
        other = repository.get_by_slug(slug)
        if other is not None and other.document_id != document_id:
            raise DomainConflict("Ya existe un Document con ese slug.")

    @staticmethod
    def _validate(contract: list, metadata: dict, content: str, *, published: bool) -> None:
        validate_metadata(contract, metadata, require_required_fields=published)
        if published and not content.strip():
            raise BusinessRuleViolation("El contenido no puede estar vacío al publicar.")

    @staticmethod
    def _validate_project(site_key: SiteKey, content_type: str) -> None:
        if content_type not in PROJECTS[site_key].allowed_content_types:
            raise BusinessRuleViolation("El proyecto no admite el content_type del Document.")

    @staticmethod
    def _review_for_version(
        document: DocumentModel,
        review: ReviewRequestModel | None,
        report: ReviewReportModel | None,
    ) -> tuple[ReviewReportSchema | None, UUID | None]:
        if review is None or review.editorial_version != review_hash(editorial_data(document)):
            return None, None
        if report is not None and review.completed_at is not None:
            return ReviewReportSchema.model_validate(report), None
        if document.status == DocumentStatus.EN_REVISION and review.completed_at is None:
            return None, review.request_id
        return None, None

    @staticmethod
    def _confirm_review(request: DocumentPublishRequest, report: ReviewReportSchema | None, pending: UUID | None) -> None:
        if report is not None and report.findings:
            if (not request.override_review_warnings or request.review_report_id != report.report_id
                    or request.pending_review_request_id is not None):
                raise DomainConflict("Confirma las observaciones del dictamen vigente para publicar.")
        elif request.override_review_warnings or request.review_report_id is not None:
            raise DomainConflict("La confirmación no corresponde a un dictamen vigente con observaciones.")
        elif request.pending_review_request_id != pending:
            raise DomainConflict("La publicación requiere confirmar la solicitud de revisión pendiente vigente.")

    def create_document(
        self, request: DocumentCreateRequest, *, key: IdempotencyKey | None = None,
    ) -> DocumentDetailResponse | IdempotencyReceipt:
        site_key = request.site_key
        if site_key is None and request.content_type == DocumentContentType.POST:
            site_key = SiteKey.PERSONAL_BLOG
        with self._transaction() as session:
            idempotency = None
            if key is not None:
                payload = self._mutation_payload(request)
                payload["site_key"] = site_key
                idempotency = PostIdempotency(session, key, "/api/v1/documents", payload)
                if (receipt := idempotency.replay()) is not None:
                    return receipt
            if site_key is None:
                raise BusinessRuleViolation("site_key es obligatorio para una LANDING.")
            self._validate_project(site_key, request.content_type)
            content, blocks = prepare_canvas([], request.content_type, "", request.content, request.canvas_blocks)
            repository = SQLAlchemyDocumentRepository(session)
            repository.lock_template_catalog()
            template = self._template(repository.get_templates({request.template_id}), request.template_id, request.content_type)
            self._validate(template.metadata_contract, request.metadata_values, content, published=False)
            self._unique_slug(repository, request.slug)
            now = datetime.now(timezone.utc)
            document = DocumentModel(
                **request.model_dump(mode="python", exclude={
                    "site_key", "canvas_blocks", "content", "cover", "featured_article_ids", "featured_project_ids", "project_details",
                }),
                cover=request.cover.model_dump(mode="json") if request.cover else None,
                content=content, canvas_blocks=blocks or [],
                site_key=site_key.value, document_id=uuid7(), status=DocumentStatus.BORRADOR,
                created_at=now, updated_at=now, published_at=None,
            )
            managed_landing(document, {"layout_structure": template.layout_structure})
            self._set_project_details(document, request)
            self._set_featured(session, document, request, template.layout_structure)
            repository.create(document)
            record_references(session, document)
            response = DocumentDetailResponse.model_validate(document)
            return idempotency.save(response, status_code=201) if idempotency is not None else response

    def list_documents(
        self, content_type: DocumentContentType | None = None,
        status: DocumentStatus | None = None, *, site_key: SiteKey | None = None, title: str | None = None,
    ) -> list[DocumentResponse]:
        with self._repository() as repository:
            rows = repository.list_all(content_type, status, site_key=site_key, **({"title": title} if title else {}))
            return [DocumentResponse.model_validate(row) for row in rows]

    def featured_candidates(self, *, project: bool = False) -> list[FeaturedArticleCandidate]:
        with self._transaction() as session:
            live = live_article_ids(session, project=project)
            rows = session.execute(select(DocumentModel.document_id, DocumentModel.title, DocumentModel.slug).where(
                DocumentModel.document_id.in_([UUID(value) for value in live]),
                DocumentModel.content_type == DocumentContentType.POST,
                DocumentModel.status == DocumentStatus.PUBLICADO,
                DocumentModel.project_details.is_not(None) if project else DocumentModel.project_details.is_(None),
            ).order_by(DocumentModel.title, DocumentModel.slug))
            return [FeaturedArticleCandidate(document_id=key, title=title, slug=slug) for key, title, slug in rows]

    def get_document(self, document_id: UUID) -> DocumentDetailResponse:
        with self._repository() as repository:
            row = repository.get_detail_by_id(document_id)
            if row is None:
                raise ResourceNotFound("Document no encontrado.")
            document, review, report = row
            detail = DocumentDetailResponse.model_validate(document)
            detail.latest_review, detail.pending_review_request_id = self._review_for_version(document, review, report)
            return detail

    def update_document(
        self, document_id: UUID, request: DocumentUpdateRequest, *, key: IdempotencyKey | None = None,
        if_match: str | None = None,
    ) -> DocumentEditResponse | IdempotencyReceipt:
        with self._transaction(mutation=True) as session:
            idempotency = None
            if key is not None:
                payload = self._mutation_payload(request)
                if if_match is not None:
                    payload["if_match"] = if_match
                idempotency = PostIdempotency(session, key, f"/api/v1/documents/{document_id}", payload, method="PUT")
                if (receipt := idempotency.replay()) is not None:
                    return receipt
            repository = SQLAlchemyDocumentRepository(session)
            repository.lock_template_catalog()
            document = self._require(repository, document_id, write=True)
            if if_match is not None:
                try:
                    revision = datetime.fromisoformat(if_match[1:-1]) if if_match.startswith('"') and if_match.endswith('"') else None
                except ValueError:
                    revision = None
                if revision is None or revision.tzinfo is None:
                    raise BusinessRuleViolation("If-Match debe contener updated_at entre comillas.")
                if revision != document.updated_at:
                    raise DomainConflict("El documento cambió desde que se abrió el editor.")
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
                layout = snapshot.layout_structure
                previous_version = (review_hash(editorial_data(document)), document.content)
            else:
                templates = repository.get_templates({document.template_id, request.template_id})
                self._template(templates, document.template_id, document.content_type)
                target = self._template(templates, request.template_id, document.content_type)
                contract = target.metadata_contract
                layout = target.layout_structure
            content, blocks = prepare_canvas(
                document.canvas_blocks, document.content_type, document.content,
                request.content, request.canvas_blocks,
            )
            self._validate(contract, request.metadata_values, content, published=published)
            self._unique_slug(repository, request.slug, document_id)
            if blocks is not None:
                repository.replace_canvas(document, blocks)
            for key, value in request.model_dump(mode="python", exclude={
                "site_key", "canvas_blocks", "content", "cover", "featured_article_ids", "featured_project_ids", "project_details",
            }).items():
                setattr(document, key, value)
            self._set_featured(session, document, request, layout)
            self._set_project_details(document, request, published=published)
            if "cover" in request.model_fields_set:
                document.cover = request.cover.model_dump(mode="json") if request.cover else None
            record_references(session, document)
            document.content = content
            public_landing = managed_landing(
                document, document.frozen_template if published else {"layout_structure": target.layout_structure},
            )
            if published and previous_version == (review_hash(editorial_data(document)), content):
                review, report = repository.get_active_review(document_id) or (None, None)
                unchanged = DocumentEditResponse.model_validate(document)
                unchanged.latest_review, _ = self._review_for_version(document, review, report)
                return idempotency.save(unchanged, status_code=200) if idempotency is not None else unchanged
            if published:
                self._validate_public_project(document)
                markdown_for_publication(document.canvas_blocks, document.content_type, content)
                if public_landing:
                    validate_landing_canvas(document)
            document.updated_at = datetime.now(timezone.utc)
            if published or document.status == DocumentStatus.EN_REVISION:
                repository.invalidate_review(document.document_id, document.updated_at)
            if document.status == DocumentStatus.EN_REVISION:
                document.status = DocumentStatus.BORRADOR
            repository.update(document)
            if published and (document.content_type == DocumentContentType.POST or public_landing):
                operation = self._delivery.enqueue(session, document, action="publish")
                response = DocumentDeferredEditResponse(
                    **DocumentEditResponse.model_validate(document).model_dump(exclude={"recompilation_triggered"}),
                    recompilation_triggered=True, operation_id=operation.operation_id,
                )
                return idempotency.save(response, status_code=202) if idempotency is not None else response
            response = DocumentEditResponse.model_validate(document)
            return idempotency.save(response, status_code=200) if published and idempotency is not None else response

    def publish_document(
        self, document_id: UUID, request: DocumentPublishRequest | None = None, *, key: IdempotencyKey | None = None,
    ) -> DocumentPublishResponse | IdempotencyReceipt:
        request = request or DocumentPublishRequest()
        with self._transaction(mutation=True) as session:
            idempotency = None
            if key is not None:
                idempotency = PostIdempotency(
                    session, key, f"/api/v1/documents/{document_id}/publish", request.model_dump(mode="json"),
                )
                if (receipt := idempotency.replay()) is not None:
                    return receipt
            repository = SQLAlchemyDocumentRepository(session)
            repository.lock_template_catalog()
            document = self._require(repository, document_id, write=True)
            if document.status not in {DocumentStatus.BORRADOR, DocumentStatus.EN_REVISION}:
                raise DomainConflict("Solo puede publicarse un BORRADOR o un Document EN_REVISION.")
            if document.site_key is None:
                raise BusinessRuleViolation("La publicación requiere un proyecto clasificado.")
            self._validate_project(SiteKey(document.site_key), document.content_type)
            record_references(session, document)
            self._validate_public_project(document)
            template = self._template(repository.get_templates({document.template_id}), document.template_id, document.content_type)
            try:
                snapshot = FrozenTemplate.model_validate(template).model_dump(mode="json")
            except ValidationError:
                raise BusinessRuleViolation("La Template no contiene un snapshot válido para publicar.") from None
            content = markdown_for_publication(document.canvas_blocks, document.content_type, document.content)
            public_landing = managed_landing(document, snapshot)
            if public_landing:
                validate_landing_canvas(document)
            self._validate(snapshot["metadata_contract"], document.metadata_values or {}, content, published=True)
            if not document.title.strip():
                raise BusinessRuleViolation("El título no puede estar vacío al publicar.")
            review, report = repository.get_active_review(document_id) or (None, None)
            applicable, pending = self._review_for_version(document, review, report)
            self._confirm_review(request, applicable, pending)
            now = datetime.now(timezone.utc)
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
            if document.content_type == DocumentContentType.POST or public_landing:
                operation = self._delivery.enqueue(session, document, action="publish", first_publication=True)
                deferred = DocumentDeferredPublishResponse(
                    **response.model_dump(exclude={"recompilation_triggered"}),
                    recompilation_triggered=True, operation_id=operation.operation_id,
                )
                return idempotency.save(deferred, status_code=202) if idempotency is not None else deferred
            return idempotency.save(response, status_code=200) if idempotency is not None else response

    def archive_document(
        self, document_id: UUID, *, key: IdempotencyKey | None = None,
    ) -> DocumentResponse | IdempotencyReceipt:
        with self._transaction(mutation=True) as session:
            idempotency = None
            if key is not None:
                idempotency = PostIdempotency(session, key, f"/api/v1/documents/{document_id}/archive", {})
                if (receipt := idempotency.replay()) is not None:
                    return receipt
            repository = SQLAlchemyDocumentRepository(session)
            document = self._require(repository, document_id, write=True)
            if document.status != DocumentStatus.PUBLICADO:
                raise DomainConflict("Solo puede archivarse un Document PUBLICADO.")
            document.status = DocumentStatus.ARCHIVADO
            document.updated_at = datetime.now(timezone.utc)
            repository.update(document)
            response = DocumentResponse.model_validate(document)
            if document.content_type == DocumentContentType.POST or managed_landing(document, document.frozen_template):
                operation = self._delivery.enqueue(session, document, action="withdraw")
                accepted = DocumentArchiveAcceptedResponse(**response.model_dump(), operation_id=operation.operation_id)
                return idempotency.save(accepted, status_code=200) if idempotency is not None else accepted
            return idempotency.save(response, status_code=200) if idempotency is not None else response

    def delete_document(self, document_id: UUID) -> None:
        with self._repository() as repository:
            document = self._require(repository, document_id, write=True)
            if document.status != DocumentStatus.BORRADOR:
                raise DomainConflict("Solo puede eliminarse un BORRADOR.")
            if repository.has_review_reports(document_id):
                raise DomainConflict("Un BORRADOR con dictámenes históricos no puede eliminarse físicamente.")
            repository.delete(document)
