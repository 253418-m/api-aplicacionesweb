"""Rutas HTTP privadas, límites de cuerpo y errores estructurados."""

from secrets import compare_digest
import sqlite3
from typing import Annotated
from uuid import UUID
from zipfile import BadZipFile

from fastapi import APIRouter, Depends, FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from starlette.exceptions import HTTPException

from .contracts import Acceptance, ArtifactManifest, BuildRequest, BuildStatus, Digest, GeneratorError
from .files import digest, validate_bundle


MAX_BODY = 2 * 1024 * 1024
bearer = HTTPBearer(auto_error=False, scheme_name="GeneratorBearer")


class ErrorDetail(BaseModel):
    code: str
    message: str
    retryable: bool


class ErrorResponse(BaseModel):
    error: ErrorDetail


class Verification(BaseModel):
    build_id: UUID
    archive_sha256: str
    files_verified: int
    verified: bool = True


def authorize(request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
    if credentials is None or not compare_digest(credentials.credentials.encode(), request.app.state.token):
        raise GeneratorError("unauthorized", "Credencial de servicio inválida.", status=401)


class BoundedBuildRoute(APIRoute):
    def get_route_handler(self):
        handle = super().get_route_handler()

        async def bounded(request: Request):
            if request.method != "POST":
                return await handle(request)
            authorize(request, await bearer(request))
            if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
                raise GeneratorError("invalid_content_type", "Se requiere application/json.", status=415)
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > MAX_BODY:
                    raise GeneratorError("body_too_large", "El cuerpo excede 2 MiB.", status=413)
                body.extend(chunk)

            async def receive():
                return {"type": "http.request", "body": bytes(body), "more_body": False}

            return await handle(Request(request.scope, receive=receive))

        return bounded


health_router = APIRouter()
sources_router = APIRouter(prefix="/api/v1/sources", dependencies=[Depends(authorize)],
                          responses={code: {"model": ErrorResponse} for code in (401, 404, 422, 503)})
router = APIRouter(prefix="/api/v1/builds", dependencies=[Depends(authorize)], route_class=BoundedBuildRoute,
                   responses={code: {"model": ErrorResponse} for code in (401, 404, 409, 422, 503)})


def configure_errors(app: FastAPI):
    @app.exception_handler(GeneratorError)
    async def domain_error(_request: Request, error: GeneratorError):
        body = ErrorResponse(error=ErrorDetail(code=error.code, message=str(error), retryable=error.retryable))
        return JSONResponse(body.model_dump(), error.status,
                            headers={"WWW-Authenticate": "Bearer"} if error.status == 401 else None)

    @app.exception_handler(RequestValidationError)
    async def invalid(_request: Request, _error: RequestValidationError):
        return await domain_error(_request, GeneratorError("invalid_request", "Cuerpo, cabecera o ruta inválidos."))

    @app.exception_handler(sqlite3.Error)
    async def unavailable(_request: Request, _error: sqlite3.Error):
        return await domain_error(_request, GeneratorError("storage_unavailable", "Persistencia no disponible.",
                                                           status=503, retryable=True))

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, error: HTTPException):
        return await domain_error(_request, GeneratorError("http_error", "Operación HTTP no admitida.",
                                                           status=error.status_code))


@health_router.get("/health", responses={503: {"model": ErrorResponse}})
def health(request: Request) -> dict[str, str]:
    if not request.app.state.store.ready():
        raise GeneratorError("storage_unavailable", "Persistencia no disponible.", status=503, retryable=True)
    return {"status": "ok"}


class SourceInventory(BaseModel):
    source_revision: Digest
    reserved_routes: list[str]
    asset_digests: dict[str, Digest]


@sources_router.get("/{source_revision}")
def source_inventory(source_revision: Digest, request: Request) -> SourceInventory:
    routes, assets = request.app.state.store.source_policy(source_revision)
    return SourceInventory(source_revision=source_revision, reserved_routes=routes, asset_digests=assets)


@sources_router.get("/{source_revision}/articles")
def source_articles(source_revision: Digest, request: Request) -> dict[str, dict]:
    return request.app.state.store.article_inventory(source_revision)


@router.post("", status_code=202, responses={413: {"model": ErrorResponse}, 415: {"model": ErrorResponse}})
def submit(
    request: Request, response: Response, build: BuildRequest,
    key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128, pattern=r"^[!-~]+$")],
) -> Acceptance:
    if len(request.headers.getlist("Idempotency-Key")) != 1:
        raise GeneratorError("invalid_request", "Envía una sola Idempotency-Key.")
    accepted = request.app.state.store.submit(build, key, request.app.state.settings.attempts)
    response.headers["Location"] = f"/api/v1/builds/{accepted.build_id}"
    return accepted


@router.get("/{build_id}")
def status(build_id: UUID, request: Request) -> BuildStatus:
    return request.app.state.store.status(build_id)


@router.get("/{build_id}/artifact")
def artifact(build_id: UUID, request: Request) -> ArtifactManifest:
    manifest, _ = request.app.state.store.artifact(build_id)
    return manifest


def _checked_zip(build_id: UUID, request: Request) -> tuple[ArtifactManifest, bytes]:
    manifest, archive = request.app.state.store.artifact(build_id, include_zip=True)
    if archive is None or digest(archive) != manifest.archive_sha256:
        raise GeneratorError("checksum_mismatch", "La huella del ZIP no coincide.", status=409)
    return manifest, archive


@router.get("/{build_id}/artifact/verify")
def verify(build_id: UUID, request: Request) -> Verification:
    manifest, archive = _checked_zip(build_id, request)
    try:
        validate_bundle(archive, manifest.files)
    except (BadZipFile, GeneratorError):
        raise GeneratorError("checksum_mismatch", "La verificación del inventario falló.", status=409) from None
    return Verification(build_id=build_id, archive_sha256=manifest.archive_sha256, files_verified=len(manifest.files))


@router.get("/{build_id}/artifact/download", response_class=Response,
            responses={200: {"content": {"application/zip": {"schema": {"type": "string", "format": "binary"}}}}})
def download(build_id: UUID, request: Request) -> Response:
    manifest, archive = _checked_zip(build_id, request)
    return Response(archive, media_type="application/zip", headers={
        "ETag": f'"{manifest.archive_sha256}"', "Content-Disposition": f'attachment; filename="{build_id}.zip"',
        "Cache-Control": "private, no-store",
    })
