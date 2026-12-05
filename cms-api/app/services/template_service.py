"""Administración transaccional del catálogo y sus referencias editoriales."""

from base64 import b64decode, urlsafe_b64encode
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from uuid import UUID

from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified
from uuid6 import uuid7

from app.core.exceptions import BusinessRuleViolation, DomainConflict, DomainError, ResourceNotFound
from app.domain.enums import DocumentStatus, TemplateTargetType
from app.domain.projects import PROJECTS
from app.infrastructure.database.document_repository import SQLAlchemyDocumentRepository
from app.infrastructure.database.models import DocumentModel, TemplateModel
from app.infrastructure.database.template_repository import SQLAlchemyTemplateRepository
from app.repositories.interfaces import DocumentRepository, TemplateRepository
from app.schemas.template import (
    TemplateCreateRequest, TemplateCursor, TemplateDeleteResponse, TemplateListResponse,
    TemplateResponse, TemplateUpdateRequest,
)
from app.services.idempotency import IdempotencyKey, IdempotencyReceipt, PostIdempotency
from app.services.metadata_validation import validate_metadata


_DEFAULT_PAGE_SIZE = 50


class TemplateStorageUnavailable(DomainError):
    """Fallo operativo sin detalles de SQL ni parámetros."""


class TemplateService:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    @contextmanager
    def _transaction(self) -> Iterator[Session]:
        try:
            with self._session_factory() as session, session.begin():
                yield session
        except IntegrityError as error:
            state = getattr(error.orig, "sqlstate", None)
            constraint = getattr(getattr(error.orig, "diag", None), "constraint_name", None)
            if state == "23505" and constraint == "uq_templates_name":
                raise DomainConflict("Ya existe una Template con ese name.") from None
            if state in {"23001", "23503"} and constraint == "fk_documents_template_id_templates":
                raise DomainConflict("La Template está siendo utilizada por documentos.") from None
            raise TemplateStorageUnavailable("Servicio de Templates no disponible.") from None
        except SQLAlchemyError:
            raise TemplateStorageUnavailable("Servicio de Templates no disponible.") from None

    @contextmanager
    def _repository(self, *, write: bool = False) -> Iterator[tuple[TemplateRepository, DocumentRepository]]:
        with self._transaction() as session:
            repository = SQLAlchemyTemplateRepository(session)
            if write:
                repository.lock_catalog()
            yield repository, SQLAlchemyDocumentRepository(session)

    @staticmethod
    def _require(repository: TemplateRepository, template_id: UUID) -> TemplateModel:
        template = repository.get_by_id(template_id)
        if template is None:
            raise ResourceNotFound("Template no encontrada.")
        return template

    @staticmethod
    def _check_name(repository: TemplateRepository, name: str, template_id: UUID | None = None) -> None:
        existing = repository.get_by_name(name)
        if existing is not None and existing.template_id != template_id:
            raise DomainConflict("Ya existe una Template con ese name.")

    @staticmethod
    def _clear_previous_default(repository: TemplateRepository, template_id: UUID) -> None:
        previous = repository.get_default()
        if previous is not None and previous.template_id != template_id:
            previous.is_default = False
            repository.update(previous)

    def create_template(
        self, request: TemplateCreateRequest, *, key: IdempotencyKey | None = None,
    ) -> TemplateResponse | IdempotencyReceipt:
        payload = request.model_dump(mode="json")
        with self._transaction() as session:
            idempotency = None
            if key is not None:
                idempotency = PostIdempotency(session, key, "/api/v1/templates", payload)
                if (receipt := idempotency.replay()) is not None:
                    return receipt
            repository = SQLAlchemyTemplateRepository(session)
            repository.lock_catalog()
            self._check_name(repository, request.name)
            if repository.count() == 0 and not request.is_default:
                raise BusinessRuleViolation("La primera Template debe ser default.")
            template = TemplateModel(
                template_id=uuid7(), created_at=datetime.now(timezone.utc),
                **payload,
            )
            if request.is_default:
                self._clear_previous_default(repository, template.template_id)
            repository.create(template)
            response = TemplateResponse.model_validate(template)
            return idempotency.save(response, status_code=201) if idempotency is not None else response

    def list_templates(
        self, target_type: TemplateTargetType | None = None, *,
        cursor: str | None = None, limit: int | None = None,
    ) -> TemplateListResponse:
        after = None
        if cursor is not None:
            try:
                position = TemplateCursor.model_validate_json(b64decode(cursor, altchars=b"-_", validate=True))
                if position.target_type != target_type:
                    raise ValueError
            except ValueError:
                raise BusinessRuleViolation("Cursor de Templates inválido para este listado.") from None
            after = (position.created_at, position.template_id)
            if limit is None:
                limit = _DEFAULT_PAGE_SIZE
        with self._repository() as (repository, _):
            if limit is None:
                return TemplateListResponse(items=[
                    TemplateResponse.model_validate(row) for row in repository.list_all(target_type)
                ])
            rows = repository.list_all(target_type, after=after, limit=limit + 1)
            items = [TemplateResponse.model_validate(row) for row in rows[:limit]]
            next_cursor = None
            if len(rows) > limit:
                last = items[-1]
                position = TemplateCursor(created_at=last.created_at, template_id=last.template_id, target_type=target_type)
                next_cursor = urlsafe_b64encode(position.model_dump_json().encode()).decode("ascii")
            return TemplateListResponse(items=items, next_cursor=next_cursor)

    def get_template(self, template_id: UUID) -> TemplateResponse:
        with self._repository() as (repository, _):
            return TemplateResponse.model_validate(self._require(repository, template_id))

    def update_template(self, template_id: UUID, request: TemplateUpdateRequest) -> TemplateResponse:
        with self._repository(write=True) as (repository, documents):
            template = self._require(repository, template_id)
            if template.retired_at is not None:
                raise DomainConflict("Una Template retirada no puede modificarse.")
            for field in ("target_type", "allow_published_edit"):
                if field in request.model_fields_set and getattr(request, field) != getattr(template, field):
                    raise DomainConflict(f"No se puede cambiar {field} de una Template.")
            self._check_name(repository, request.name, template_id)
            if template.is_default and not request.is_default:
                raise BusinessRuleViolation("Debe permanecer exactamente una Template default.")
            changes = request.model_dump(mode="json", exclude={"target_type", "allow_published_edit"})
            context_changes = {
                field for field in ("metadata_contract", "layout_structure")
                if json.dumps(getattr(template, field), sort_keys=True) != json.dumps(changes[field], sort_keys=True)
            }
            if context_changes:
                affected = repository.lock_editable_documents(template_id)
                when = datetime.now(timezone.utc)
                for document in affected:
                    self._invalidate_review(documents, document, when)
            if request.is_default:
                self._clear_previous_default(repository, template_id)
            for field, value in changes.items():
                setattr(template, field, value)
            # Python considera true == 1. Una diferencia de tipo JSON se debe persistir.
            for field in context_changes:
                flag_modified(template, field)
            repository.update(template)
            return TemplateResponse.model_validate(template)

    @staticmethod
    def _invalidate_review(documents: DocumentRepository, document: DocumentModel, when: datetime) -> None:
        if document.status == DocumentStatus.EN_REVISION:
            documents.invalidate_review(document.document_id, when)
            document.status = DocumentStatus.BORRADOR
            document.updated_at = when

    @staticmethod
    def _compatible(candidate: TemplateModel, source: TemplateModel, documents: list[DocumentModel]) -> bool:
        if (candidate.template_id == source.template_id or candidate.retired_at is not None
                or candidate.target_type != source.target_type):
            return False
        for document in documents:
            metadata = document.metadata_values
            if document.content_type != candidate.target_type:
                return False
            if (document.content_type == "LANDING"
                    and (candidate.layout_structure or {}).get("public_layout")
                    != (source.layout_structure or {}).get("public_layout")):
                return False
            if document.site_key is not None:
                project = PROJECTS.get(document.site_key)
                if project is None or document.content_type not in project.allowed_content_types:
                    return False
            if metadata is not None and not isinstance(metadata, dict):
                return False
            try:
                validate_metadata(candidate.metadata_contract, metadata or {}, require_required_fields=False)
            except (BusinessRuleViolation, KeyError, TypeError):
                return False
        return True

    def _fallback(
        self, repository: TemplateRepository, source: TemplateModel, affected: list[DocumentModel],
        explicit_id: UUID | None,
    ) -> TemplateModel | None:
        if explicit_id is not None:
            explicit = repository.get_by_id(explicit_id)
            if explicit is None or not self._compatible(explicit, source, affected):
                raise BusinessRuleViolation("fallback_template_id debe identificar otra Template activa y compatible.")
            return explicit if affected or source.is_default else None
        if affected:
            default = repository.get_default()
            if default is not None and self._compatible(default, source, affected):
                return default
            for candidate in reversed(repository.list_all()):
                if self._compatible(candidate, source, affected):
                    return candidate
            raise DomainConflict("No hay una Template activa compatible con los documentos afectados.")
        if source.is_default:
            return next(row for row in reversed(repository.list_all()) if row.template_id != source.template_id)
        return None

    def delete_template(self, template_id: UUID, fallback_template_id: UUID | None = None) -> TemplateDeleteResponse:
        with self._repository(write=True) as (repository, documents):
            template = self._require(repository, template_id)
            if template.retired_at is not None:
                raise ResourceNotFound("Template activa no encontrada.")
            if repository.count() == 1:
                raise DomainConflict("No se puede eliminar la última Template activa.")
            affected = repository.lock_editable_documents(template_id)
            fallback = self._fallback(repository, template, affected, fallback_template_id)
            now = datetime.now(timezone.utc)
            if fallback is not None:
                for document in affected:
                    document.template_id = fallback.template_id
                    document.updated_at = now
                    self._invalidate_review(documents, document, now)
            if template.is_default:
                assert fallback is not None
                template.is_default = False
                repository.update(template)
                fallback.is_default = True
                repository.update(fallback)
            retired = repository.has_historical_references(template_id)
            if retired:
                template.retired_at = now
                repository.update(template)
            else:
                repository.delete(template)
            return TemplateDeleteResponse(
                deleted_template_id=template_id, reassigned_drafts_count=len(affected),
                active_fallback_template_id=fallback.template_id if fallback is not None else None,
                retired=retired,
            )
