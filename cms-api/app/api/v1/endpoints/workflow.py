"""Solicitud de revisión administrativa y recepción autenticada del dictamen."""

from secrets import compare_digest
from time import monotonic
from typing import Annotated
from uuid import UUID

from anyio import fail_after
from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import UUID7

from app.api.dependencies.auth import get_current_admin
from app.api.v1.endpoints.documents import _DocumentRoute
from app.core.config import Settings, get_settings
from app.infrastructure.database.models import AdminUserModel
from app.infrastructure.database.session import SessionLocal
from app.schemas.review import ReviewReportResponse, ReviewReportSchema, SubmitReviewResponse, VersionHash
from app.services.review_service import ReviewService


class _ReviewRoute(_DocumentRoute):
    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request):
            request.state.review_deadline = monotonic() + 10
            try:
                with fail_after(10):
                    return await original(request)
            except TimeoutError:
                raise HTTPException(status_code=503, detail="La revisión agotó el plazo de aceptación.") from None

        return handler


router = APIRouter(
    prefix="/documents", tags=["workflow"], route_class=_ReviewRoute,
    responses={401: {"description": "Credencial ausente o inválida"},
               404: {"description": "Documento inexistente"},
               409: {"description": "Conflicto de estado, correlación o idempotencia"},
               422: {"description": "Solicitud o dictamen inválidos"},
               503: {"description": "Aceptación de revisión no disponible"}},
)
reviewer_bearer = HTTPBearer(auto_error=False, scheme_name="ReviewServiceBearer")


def review_settings(settings: Annotated[Settings, Depends(get_settings)]) -> Settings:
    if not settings.editorial_review_enabled or settings.review_callback_token is None:
        raise HTTPException(status_code=503, detail="La integración editorial de revisión no está habilitada o configurada.")
    return settings


def authorize_reviewer(
    settings: Annotated[Settings, Depends(review_settings)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(reviewer_bearer)],
) -> None:
    token = settings.review_callback_token
    assert token is not None
    if credentials is None or not compare_digest(credentials.credentials.encode(), token.get_secret_value().encode()):
        raise HTTPException(status_code=401, detail="Credencial de servicio inválida.",
                            headers={"WWW-Authenticate": "Bearer"})


async def require_empty_submit(request: Request) -> None:
    async for chunk in request.stream():
        if chunk:
            raise HTTPException(status_code=422, detail="La solicitud de revisión no admite cuerpo.")


def get_review_service() -> ReviewService:
    return ReviewService(SessionLocal)


Service = Annotated[ReviewService, Depends(get_review_service)]
IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[!-~]+$")]


@router.post("/{document_id}/submit-review", status_code=202, response_model=SubmitReviewResponse,
             responses={403: {"description": "Cuenta administrativa inactiva"}})
def submit_review(
    document_id: UUID, request: Request,
    admin: Annotated[AdminUserModel, Depends(get_current_admin)],
    _settings: Annotated[Settings, Depends(review_settings)],
    _body: Annotated[None, Depends(require_empty_submit)],
    key: IdempotencyKey, service: Service,
) -> SubmitReviewResponse:
    return service.submit(document_id, admin.user_id, key, request.state.review_deadline)


@router.post("/{document_id}/review-report", response_model=ReviewReportResponse,
             dependencies=[Depends(authorize_reviewer)])
def receive_review_report(
    document_id: UUID, request: Request, report: ReviewReportSchema, key: IdempotencyKey,
    request_id: Annotated[UUID7, Header(alias="Review-Request-Id")],
    editorial_version: Annotated[VersionHash, Header(alias="Review-Version")],
    service: Service,
) -> ReviewReportResponse:
    return service.receive(document_id, request_id, editorial_version, report, key, request.state.review_deadline)
