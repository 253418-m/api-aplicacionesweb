"""Autenticación, límites de transporte y operación sin efectos externos."""

import os
import re
from datetime import datetime, timezone
from secrets import compare_digest
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from uuid6 import uuid7

from .contract import AnalysisResponse, Report, ReviewJob
from .engine import analyze


MAX_BODY_BYTES = 512 * 1024
bearer = HTTPBearer(auto_error=False)


class BoundedReviewRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def bounded(request: Request):
            authenticated(request, await bearer(request))
            if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
                raise HTTPException(415, "Se requiere application/json.")
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_BODY_BYTES:
                    raise HTTPException(413, "El cuerpo supera 512 KiB.")
                body.extend(chunk)

            async def receive():
                return {"type": "http.request", "body": bytes(body), "more_body": False}

            return await handle(Request(request.scope, receive=receive))

        return bounded


router = APIRouter()
reviews = APIRouter(route_class=BoundedReviewRoute)


def configure(app: FastAPI) -> None:
    token = os.environ.get("REVIEW_AGENT_TOKEN", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", token):
        raise RuntimeError("Configura REVIEW_AGENT_TOKEN con un token base64url aleatorio de 32 a 256 caracteres.")
    app.state.review_token = token.encode("ascii")

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, _error: RequestValidationError):
        return JSONResponse({"detail": "Encargo de revisión inválido."}, status_code=422)


def authenticated(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> None:
    if credentials is None or not compare_digest(credentials.credentials.encode(), request.app.state.review_token):
        raise HTTPException(401, "Credencial de servicio inválida.", headers={"WWW-Authenticate": "Bearer"})


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@reviews.post("/v1/reviews", response_model_exclude_none=True, dependencies=[Depends(authenticated)],
              responses={401: {"description": "Credencial inválida"}, 413: {"description": "Cuerpo demasiado grande"},
                         415: {"description": "Formato distinto de JSON"}})
def review(job: ReviewJob) -> AnalysisResponse:
    findings = analyze(job.snapshot)
    return AnalysisResponse(
        review_request_id=job.review_request_id, document_id=job.document_id, editorial_version=job.editorial_version,
        report=Report(report_id=uuid7(), audited_at=datetime.now(timezone.utc), findings=findings),
    )


router.include_router(reviews)
