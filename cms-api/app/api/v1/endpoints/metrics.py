"""Consulta autorizada de métricas sin almacenamiento editorial."""

import asyncio
from datetime import date, timedelta
import os
from urllib.parse import urlsplit
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import JSONResponse
import httpx2
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from app.api.dependencies.auth import get_current_admin
from app.api.v1.endpoints.documents import Service, _DocumentRoute
from app.domain.enums import DocumentStatus
from app.domain.projects import SiteKey
from app.schemas.metrics import AudienceReport, DocumentMetrics


router = APIRouter(tags=["metrics"], route_class=_DocumentRoute, dependencies=[Depends(get_current_admin)])
TIMEOUT = 15
NO_STORE = {"Cache-Control": "no-store"}


def validate_period(start, end):
    if not 1 <= (end - start).days <= 90:
        raise HTTPException(422, "El intervalo UTC debe tener entre 1 y 90 días.")


def unavailable(code, status, **details):
    return JSONResponse({"code": code, **details}, status_code=status, headers=NO_STORE)


async def external_report(start, end, site, document_id, search="", *, historical_path=None):
    origin = os.environ.get("METRICS_SERVICE_ORIGIN", "")
    token = os.environ.get("METRICS_QUERY_TOKEN", "")
    try:
        url = urlsplit(origin)
        loopback = url.hostname in {"127.0.0.1", "::1", "localhost"}
        valid = (url.hostname and url.scheme in ({"http", "https"} if loopback else {"https"})
                 and url.path in {"", "/"} and url.port != 0
                 and not any(c.isspace() or c in "@?#\\" for c in origin))
    except ValueError:
        valid = False
    if not valid or len(token.encode()) < 32:
        return unavailable("METRICS_UNAVAILABLE", 503)
    params = {"date_from": start.isoformat(), "date_to": end.isoformat()}
    if site:
        params["site_key"] = SiteKey(site).value
    if document_id:
        params["document_id"] = str(document_id)
    if historical_path:
        params["historical_path"] = historical_path
    if search:
        params["q"] = search
    try:
        async with httpx2.AsyncClient(timeout=TIMEOUT, trust_env=False) as client:
            response = await client.get(origin.rstrip("/") + "/v1/reports", params=params,
                                        headers={"Authorization": f"Bearer {token}"})
        if response.status_code == 422:
            return unavailable("METRICS_QUERY_LIMIT", 422)
        response.raise_for_status()
        if len(response.content) > 65_536:
            raise ValueError("Respuesta demasiado grande")
        report = AudienceReport.model_validate_json(response.content)
        expected_days = [start + timedelta(days=offset) for offset in range((end - start).days)]
        if ([item.date for item in report.daily] != expected_days or
                any((site and item.site_key != site) or (document_id and item.document_id != document_id)
                    or (historical_path and item.path != historical_path) for item in report.top) or
                (site and any(item.site_key != site for item in report.projects)) or
                len({item.site_key for item in report.projects}) != len(report.projects)):
            raise ValueError("Cobertura incompatible")
        if not site and report.summary.unique_visitors is not None:
            report.summary.unique_visitors = None
        return report
    except (TimeoutError, httpx2.TimeoutException):
        return unavailable("METRICS_TIMEOUT", 504)
    except (httpx2.HTTPError, ValidationError, ValueError):
        return unavailable("METRICS_BAD_GATEWAY", 502)


async def resolve_report(date_from, date_to, service, site_key, document_id, search=""):
    validate_period(date_from, date_to)
    try:
        async with asyncio.timeout(TIMEOUT):
            if document_id:
                document = await run_in_threadpool(service.get_document, document_id)
                if document.status in (DocumentStatus.BORRADOR, DocumentStatus.EN_REVISION):
                    raise HTTPException(409, "El documento todavía no admite métricas.")
                if site_key and site_key != document.site_key:
                    raise HTTPException(422, "El documento pertenece a otro proyecto.")
                site_key = document.site_key
                if getattr(document, "historical_source_sha256", None):
                    return await external_report(date_from, date_to, site_key, document_id, search,
                                                 historical_path=f"/posts/{document.slug}/")
            return await external_report(date_from, date_to, site_key, document_id, search)
    except TimeoutError:
        return unavailable("METRICS_TIMEOUT", 504)


@router.get("/metrics", response_model=AudienceReport)
async def get_audience(date_from: date, date_to: date, service: Service, response: Response,
                       site_key: SiteKey | None = None, document_id: UUID | None = None,
                       q: Annotated[str, Query(max_length=120)] = ""):
    response.headers.update(NO_STORE)
    return await resolve_report(date_from, date_to, service, site_key, document_id, q.strip())


@router.get("/documents/{document_id}/metrics", response_model=DocumentMetrics,
            responses={409: {"description": "Documento sin publicación"},
                       503: {"description": "Métricas incompletas o proveedor desactivado"},
                       504: {"description": "El proveedor agotó el plazo"}})
async def get_document_metrics(document_id: UUID, date_from: date, date_to: date, service: Service):
    report = await resolve_report(date_from, date_to, service, None, document_id)
    if isinstance(report, Response):
        return report
    fields = report.summary.model_dump()
    missing = [field for field, value in fields.items() if value is None]
    # Neither advertising nor an editorial lifecycle taxonomy is instrumented.
    return unavailable("METRICS_INCOMPLETE", 503, document_id=str(document_id),
                       metric_reference_id=report.metric_reference_id,
                       available={field: value for field, value in fields.items() if value is not None},
                       unavailable=missing + ["ad_impressions", "post_lifecycle_stage"])
