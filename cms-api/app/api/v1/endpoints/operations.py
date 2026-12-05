"""Consulta autenticada de compilación y entrega local."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.api.dependencies.auth import get_current_admin
from app.core.delivery_config import get_delivery_settings
from app.core.exceptions import BusinessRuleViolation, DomainConflict, ResourceNotFound
from app.domain.projects import SiteKey
from app.infrastructure.database.models import DeliveryDestination, DeliveryOperation, DocumentModel
from app.infrastructure.database.session import SessionLocal
from app.schemas.delivery import DeliveryList, DeliveryListItem, DeliveryStatus
from app.services.delivery_queue import DeliveryQueue, DeliveryUnavailable


router = APIRouter(prefix="/operations", tags=["workflow"], dependencies=[Depends(get_current_admin)])


def delivery_query():
    return (select(DeliveryOperation, DeliveryDestination.public_revision, DeliveryDestination.public_operation_id,
                   DocumentModel.status, DeliveryDestination.desired_revision)
            .join(DeliveryDestination, DeliveryDestination.deployment_key == DeliveryOperation.deployment_key)
            .join(DocumentModel, DocumentModel.document_id == DeliveryOperation.document_id))


def delivery_status(row, public_revision, public_operation_id, editorial, desired_revision) -> DeliveryStatus:
    return DeliveryStatus(
        operation_id=row.operation_id, document_id=row.document_id, action=row.action,
        deployment_key=row.deployment_key, manifest_revision=row.manifest_revision,
        public_revision=public_revision, public_operation_id=public_operation_id,
        build_id=row.build_id, build_state=row.build_state, delivery_state=row.delivery_state,
        editorial_status=editorial, artifact_sha256=row.artifact_sha256,
        error_code=row.error_code, updated_at=row.updated_at,
        delivery_seconds=round((row.updated_at - row.created_at).total_seconds(), 2)
        if row.delivery_state in {"LIVE", "WITHDRAWN"} else None,
        retry_available=row.delivery_state == "FAILED" and row.manifest_revision == desired_revision > public_revision,
    )


@router.get("", response_model=DeliveryList)
def list_operations(response: Response, site_key: SiteKey | None = None, document_id: UUID | None = None,
                    limit: Annotated[int, Query(ge=1, le=100)] = 50) -> DeliveryList:
    try:
        response.headers["Cache-Control"] = "no-store"
        with SessionLocal() as session:
            query = delivery_query().add_columns(DocumentModel.title)
            if site_key is not None:
                query = query.where(DeliveryOperation.payload["site_key"].as_string() == site_key.value)
            if document_id is not None:
                query = query.where(DeliveryOperation.document_id == document_id)
            rows = session.execute(query.order_by(DeliveryOperation.manifest_revision.desc()).limit(limit))
            return DeliveryList(items=[
                DeliveryListItem(**delivery_status(row, revision, active, editorial, desired).model_dump(),
                                 title=title, site_key=row.payload["site_key"])
                for row, revision, active, editorial, desired, title in rows
            ])
    except SQLAlchemyError:
        raise HTTPException(503, "No fue posible consultar las entregas.") from None


@router.get("/{operation_id}", response_model=DeliveryStatus,
            responses={404: {"description": "Operación inexistente"}, 503: {"description": "Persistencia no disponible"}})
def get_operation(operation_id: UUID, response: Response) -> DeliveryStatus:
    try:
        response.headers["Cache-Control"] = "no-store"
        with SessionLocal() as session:
            result = session.execute(
                delivery_query()
                .where(DeliveryOperation.operation_id == operation_id)
            ).one_or_none()
            if result is None:
                raise HTTPException(404, "Operación de entrega no encontrada.")
            return delivery_status(*result)
    except SQLAlchemyError:
        raise HTTPException(503, "No fue posible consultar la entrega.") from None


@router.post("/{operation_id}/retry", status_code=202, response_model=DeliveryStatus)
def retry_operation(operation_id: UUID) -> DeliveryStatus:
    try:
        with SessionLocal.begin() as session:
            row = DeliveryQueue(get_delivery_settings()).retry(session, operation_id)
            result = session.execute(delivery_query().where(
                DeliveryOperation.operation_id == row.operation_id
            )).one()
            return delivery_status(*result)
    except ResourceNotFound as error:
        raise HTTPException(404, str(error)) from None
    except DomainConflict as error:
        raise HTTPException(409, str(error)) from None
    except BusinessRuleViolation as error:
        raise HTTPException(422, str(error)) from None
    except (SQLAlchemyError, DeliveryUnavailable):
        raise HTTPException(503, "La entrega no está disponible para reintentar.") from None
