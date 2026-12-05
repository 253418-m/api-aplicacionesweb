"""CRUD administrativo de Templates; las reglas pertenecen al servicio."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.routing import APIRoute

from app.api.dependencies.auth import get_current_admin
from app.api.dependencies.idempotency import get_idempotency_key
from app.core.exceptions import BusinessRuleViolation, DomainConflict, ResourceNotFound
from app.domain.enums import TemplateTargetType
from app.infrastructure.database.session import SessionLocal
from app.schemas.template import (
    TemplateCreateRequest, TemplateDeleteResponse, TemplateListResponse,
    TemplateResponse, TemplateUpdateRequest,
)
from app.services.template_service import TemplateService, TemplateStorageUnavailable
from app.services.idempotency import IdempotencyInProgress, IdempotencyKey, IdempotencyReceipt


class _TemplateRoute(APIRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request):
            try:
                return await original(request)
            except IdempotencyInProgress as error:
                raise HTTPException(409, str(error), headers={"Retry-After": "1"}) from None
            except (ResourceNotFound, DomainConflict, BusinessRuleViolation, TemplateStorageUnavailable) as error:
                status = {
                    ResourceNotFound: 404, DomainConflict: 409,
                    BusinessRuleViolation: 422, TemplateStorageUnavailable: 503,
                }[type(error)]
                raise HTTPException(status_code=status, detail=str(error)) from None

        return handler


def get_template_service() -> TemplateService:
    return TemplateService(SessionLocal)


router = APIRouter(
    prefix="/templates", tags=["templates"], route_class=_TemplateRoute,
    dependencies=[Depends(get_current_admin)],
    responses={401: {"description": "Bearer ausente o inválido"},
               403: {"description": "Cuenta inactiva"},
               503: {"description": "Persistencia no disponible"}},
)
Service = Annotated[TemplateService, Depends(get_template_service)]


@router.post("", status_code=201, response_model=TemplateResponse,
             responses={409: {"description": "Nombre duplicado o conflicto de Idempotency-Key"}})
def create_template(
    request: TemplateCreateRequest, service: Service,
    key: Annotated[IdempotencyKey | None, Depends(get_idempotency_key)],
) -> TemplateResponse | Response:
    result = service.create_template(request, key=key)
    if isinstance(result, IdempotencyReceipt):
        return Response(result.body, status_code=result.status_code, media_type="application/json")
    return result


@router.get("", response_model=TemplateListResponse, response_model_exclude_unset=True)
def list_templates(
    service: Service,
    target_type: Annotated[TemplateTargetType | None, Query()] = None,
    cursor: Annotated[str | None, Query(min_length=1, max_length=512)] = None,
    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
) -> TemplateListResponse:
    return service.list_templates(target_type, cursor=cursor, limit=limit)


@router.get("/{template_id}", response_model=TemplateResponse,
            responses={404: {"description": "Template no encontrada"}})
def get_template(template_id: UUID, service: Service) -> TemplateResponse:
    return service.get_template(template_id)


@router.put("/{template_id}", response_model=TemplateResponse,
            responses={404: {"description": "Template no encontrada"},
                       409: {"description": "Name duplicado, campo inmutable o Template retirada"},
                       422: {"description": "Datos inválidos o pérdida de la Template default"}})
def update_template(template_id: UUID, request: TemplateUpdateRequest, service: Service) -> TemplateResponse:
    return service.update_template(template_id, request)


@router.delete("/{template_id}", response_model=TemplateDeleteResponse,
               responses={404: {"description": "Template activa no encontrada"},
                          409: {"description": "Última Template activa o sin reemplazo compatible"},
                          422: {"description": "Fallback inválido"}})
def delete_template(
    template_id: UUID, service: Service, fallback_template_id: Annotated[UUID | None, Query()] = None,
) -> TemplateDeleteResponse:
    return service.delete_template(template_id, fallback_template_id)
