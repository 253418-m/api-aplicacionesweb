"""API de ingesta pública y consulta analítica privada."""

from base64 import urlsafe_b64decode
from binascii import Error as Base64Error
from datetime import date
from hashlib import sha256
from hmac import compare_digest, digest
import json
import os
from pathlib import Path
import re
from threading import Lock
from time import monotonic, time
from typing import Annotated, Literal
from uuid import UUID

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from .store import Store


Project = Literal["personal-landing", "personal-blog", "cms-product"]
ROUTES = {
    "personal-landing": re.compile(r"/"),
    "personal-blog": re.compile(r"/(?:(?:posts|proyectos)/(?:[a-z0-9]+(?:-[a-z0-9]+)*/)?|about\.html)"),
    "cms-product": re.compile(r"/cms/"),
}


class Context(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project: Project
    path: str = Field(max_length=200)
    document: str | None
    goal: bool


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid")
    context: str = Field(max_length=1100, pattern=r"^[A-Za-z0-9_-]{1,1000}\.[a-f0-9]{64}$")
    visitor: UUID
    session: UUID
    view_id: UUID
    dwell_ms: Annotated[int, Field(strict=True, ge=0, le=14_400_000)] | None = None
    conversion: bool = False


def verify(token, secret):
    body, signature = token.split(".")
    if not compare_digest(digest(secret, body.encode(), sha256).hex(), signature):
        raise ValueError("Firma inválida")
    context = Context.model_validate_json(urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    if not ROUTES[context.project].fullmatch(context.path) or (context.goal and context.project != "cms-product"):
        raise ValueError("Ruta inválida")
    if context.document:
        context.document = str(UUID(context.document))
    return context


def create_app() -> FastAPI:
    secret = os.environ.get("METRICS_ROUTE_SECRET", "").encode()
    query_token = os.environ.get("METRICS_QUERY_TOKEN", "")
    origins = {origin.strip() for origin in os.environ.get("METRICS_ALLOWED_ORIGINS", "").split(",") if origin.strip()}
    if len(secret) < 32 or len(query_token) < 32 or not origins or "*" in origins or secret == query_token.encode():
        raise RuntimeError("Configura orígenes exactos y secretos independientes de al menos 32 bytes.")
    store = Store(Path(os.environ["METRICS_DB_PATH"]))
    app = FastAPI(title="Metrics Navigation", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(CORSMiddleware, allow_origins=list(origins), allow_methods=["POST"])
    lock = Lock()
    window, used = 0, 0

    @app.get("/health")
    def health():
        with store.connection() as db:
            db.execute("SELECT 1 FROM views LIMIT 1")
        return {"status": "ready"}

    @app.get("/v1/beacon.js")
    def beacon():
        return FileResponse(Path(__file__).with_name("beacon.js"), media_type="text/javascript",
                            headers={"Cache-Control": "public, max-age=300", "X-Content-Type-Options": "nosniff"})

    @app.post("/v1/collect", status_code=204)
    async def collect(request: Request):
        nonlocal window, used
        if request.headers.get("origin") not in origins:
            raise HTTPException(403, "Origen no permitido.")
        if request.headers.get("content-type", "").split(";")[0] != "text/plain":
            raise HTTPException(415, "Se requiere text/plain.")
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 2048:
                raise HTTPException(413, "Evento demasiado grande.")
            body.extend(chunk)
        try:
            event = Event.model_validate_json(body)
            context = verify(event.context, secret)
            if event.conversion and not context.goal:
                raise ValueError("Objetivo no instrumentado")
        except (ValueError, ValidationError, Base64Error):
            raise HTTPException(422, "Evento o contexto inválido.") from None
        if request.headers.get("sec-gpc") == "1" or request.headers.get("dnt") == "1":
            return Response(status_code=204)
        with lock:
            minute = int(monotonic() // 60)
            if minute != window:
                window, used = minute, 0
            if used >= 1200:
                raise HTTPException(429, "Capacidad de ingesta excedida.", headers={"Retry-After": "60"})
            used += 1
        await run_in_threadpool(store.record, context, event, int(time()))
        return Response(status_code=204)

    @app.get("/v1/reports")
    def report(date_from: date, date_to: date, site_key: Project | None = None, document_id: UUID | None = None,
               q: Annotated[str, Query(max_length=120)] = "",
               historical_path: Annotated[str | None, Query(max_length=200, pattern=r"^/posts/[a-z0-9]+(?:-[a-z0-9]+)*/$")] = None,
               authorization: Annotated[str, Header()] = ""):
        if not compare_digest(authorization.encode(), f"Bearer {query_token}".encode()):
            raise HTTPException(401, "Credencial de consulta inválida.")
        if (not 1 <= (date_to - date_from).days <= 90 or (document_id and not site_key)
                or (historical_path and (site_key != "personal-blog" or not document_id))):
            raise HTTPException(422, "Intervalo UTC inválido o proyecto ausente.")
        try:
            result = store.report(date_from, date_to, site_key, str(document_id) if document_id else None,
                                  int(time()), q.strip(), historical_path=historical_path)
        except OverflowError:
            raise HTTPException(422, "Reduce el intervalo de consulta.") from None
        return Response(json.dumps(result), media_type="application/json", headers={"Cache-Control": "no-store"})

    return app
