"""API administrativa de Documents y aceptación diferida de entregas."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.routing import APIRoute

from app.api.dependencies.auth import get_current_admin
from app.api.dependencies.idempotency import get_idempotency_key
from app.core.delivery_config import get_delivery_settings
from app.core.exceptions import BusinessRuleViolation, DomainConflict, ResourceNotFound
from app.domain.enums import DocumentContentType, DocumentStatus
from app.domain.projects import SiteKey
from app.infrastructure.database.session import SessionLocal
from app.schemas.document import (
    DocumentArchiveAcceptedResponse, DocumentCreateRequest, DocumentDeferredEditResponse,
    DocumentDeferredPublishResponse, DocumentDetailResponse, DocumentEditResponse, DocumentListResponse,
    DocumentPublishRequest, DocumentPublishResponse, DocumentResponse, DocumentUpdateRequest, FeaturedArticleCandidate,
)
from app.services.delivery_queue import DeliveryQueue, DeliveryUnavailable
from app.services.idempotency import IdempotencyInProgress, IdempotencyKey, IdempotencyReceipt
from app.services.document_service import DocumentOperationFailure, DocumentService, DocumentStorageUnavailable


class _DocumentRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request):
            try:
                return await original(request)
            except IdempotencyInProgress as error:
                raise HTTPException(409, str(error), headers={"Retry-After": "1"}) from None
            except DocumentOperationFailure as error:
                raise HTTPException(status_code=500, detail=str(error)) from None
            except (ResourceNotFound, DomainConflict, BusinessRuleViolation, DocumentStorageUnavailable,
                    DeliveryUnavailable) as error:
                status = {ResourceNotFound: 404, DomainConflict: 409, BusinessRuleViolation: 422,
                          DocumentStorageUnavailable: 503, DeliveryUnavailable: 503}[type(error)]
                raise HTTPException(status_code=status, detail=str(error)) from None

        return handler


def get_document_service() -> DocumentService:
    return DocumentService(SessionLocal, DeliveryQueue(get_delivery_settings()))


router = APIRouter(
    prefix="/documents", tags=["documents"], route_class=_DocumentRoute,
    dependencies=[Depends(get_current_admin)],
    responses={401: {"description": "Bearer ausente o inválido"}, 403: {"description": "Cuenta inactiva"},
               404: {"description": "Document o Template no encontrado"},
               409: {"description": "Conflicto de slug, estado, proyecto o representación del lienzo"},
               422: {"description": "Solicitud, lienzo o metadatos inválidos"},
               503: {"description": "Persistencia o aceptación de entrega no disponible"}},
)
Service = Annotated[DocumentService, Depends(get_document_service)]
Key = Annotated[IdempotencyKey | None, Depends(get_idempotency_key)]


@router.post("", status_code=201, response_model=DocumentDetailResponse,
             responses={409: {"description": "Slug duplicado o conflicto de Idempotency-Key"}})
def create_document(request: DocumentCreateRequest, service: Service, key: Key) -> DocumentDetailResponse | Response:
    result = service.create_document(request, key=key)
    if isinstance(result, IdempotencyReceipt):
        return Response(result.body, status_code=result.status_code, media_type="application/json")
    return result


@router.get("", response_model=DocumentListResponse)
def list_documents(
    service: Service,
    content_type: Annotated[DocumentContentType | None, Query()] = None,
    status: Annotated[DocumentStatus | None, Query()] = None,
    site_key: Annotated[SiteKey | None, Query()] = None,
    title: Annotated[str | None, Query(max_length=200)] = None,
) -> DocumentListResponse:
    options = {"title": title.strip()} if title and title.strip() else {}
    return DocumentListResponse(items=service.list_documents(content_type, status, site_key=site_key, **options))


@router.get("/featured-candidates", response_model=list[FeaturedArticleCandidate])
def featured_candidates(service: Service, project: bool = False) -> list[FeaturedArticleCandidate]:
    return service.featured_candidates(project=project)


@router.get("/{document_id}", response_model=DocumentDetailResponse)
def get_document(document_id: UUID, service: Service) -> DocumentDetailResponse:
    return service.get_document(document_id)


def _mutation_response(result):
    if isinstance(result, IdempotencyReceipt):
        return Response(result.body, status_code=result.status_code, media_type="application/json")
    if isinstance(result, (DocumentDeferredPublishResponse, DocumentDeferredEditResponse)):
        return Response(result.model_dump_json(), status_code=202, media_type="application/json")
    return result


@router.put("/{document_id}", response_model=DocumentEditResponse,
            responses={202: {"model": DocumentDeferredEditResponse}})
def update_document(
    document_id: UUID, request: DocumentUpdateRequest, service: Service, key: Key,
    if_match: Annotated[str | None, Header(max_length=80)] = None,
) -> DocumentEditResponse | Response:
    condition = {"if_match": if_match} if if_match is not None else {}
    return _mutation_response(service.update_document(document_id, request, key=key, **condition))


@router.post("/{document_id}/publish", response_model=DocumentPublishResponse,
             responses={202: {"model": DocumentDeferredPublishResponse},
                        409: {"description": "Conflicto editorial o de Idempotency-Key"}})
def publish_document(
    document_id: UUID, service: Service, key: Key, request: DocumentPublishRequest | None = None,
) -> DocumentPublishResponse | Response:
    return _mutation_response(service.publish_document(document_id, request, key=key))


async def archive_key(request: Request, key: Key) -> IdempotencyKey | None:
    if key is not None:
        async for chunk in request.stream():
            if chunk:
                raise HTTPException(422, "El archivado idempotente no admite cuerpo.")
    return key


@router.post("/{document_id}/archive", response_model=DocumentArchiveAcceptedResponse | DocumentResponse,
             responses={409: {"description": "Conflicto editorial o de Idempotency-Key"}})
def archive_document(
    document_id: UUID, service: Service, key: Annotated[IdempotencyKey | None, Depends(archive_key)],
) -> DocumentResponse | Response:
    result = service.archive_document(document_id, key=key)
    if isinstance(result, IdempotencyReceipt):
        return Response(result.body, status_code=result.status_code, media_type="application/json")
    return result


@router.delete("/{document_id}", status_code=204, response_class=Response)
def delete_document(document_id: UUID, service: Service) -> Response:
    service.delete_document(document_id)
    return Response(status_code=204)
