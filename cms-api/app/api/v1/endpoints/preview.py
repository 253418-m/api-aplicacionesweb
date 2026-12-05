"""Autoriza sesiones de previsualización para el servicio externo."""

from datetime import datetime, timedelta, timezone
import os
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
import jwt
from pydantic import BaseModel
from uuid6 import uuid7

from app.api.dependencies.auth import get_current_admin
from app.api.v1.endpoints.documents import Service, _DocumentRoute
from app.infrastructure.database.models import AdminUserModel


router = APIRouter(prefix="/documents", tags=["preview"], route_class=_DocumentRoute)


class PreviewTicket(BaseModel):
    ticket: str
    websocket_url: str
    expires_in: int


@router.post("/{document_id}/live-preview-ticket", response_model=PreviewTicket,
             responses={409: {"description": "El documento no admite previsualización"},
                        503: {"description": "Previsualización no configurada"}})
def issue_preview_ticket(document_id: UUID, response: Response, service: Service,
                         admin: Annotated[AdminUserModel, Depends(get_current_admin)]) -> PreviewTicket:
    document = service.get_document(document_id)
    snapshot = document.frozen_template
    if document.status == "ARCHIVADO" or (
        document.status == "PUBLICADO" and (snapshot is None or not snapshot.allow_published_edit)
    ):
        raise HTTPException(409, "El estado editorial no admite previsualización.")
    secret = os.environ.get("PREVIEW_TICKET_SECRET", "")
    origin = os.environ.get("PREVIEW_WS_ORIGIN", "")
    try:
        url = urlsplit(origin)
        loopback = url.hostname in {"localhost", "127.0.0.1", "::1"}
        valid = (url.hostname and url.scheme in ({"ws", "wss"} if loopback else {"wss"})
                 and not any(char.isspace() or char in "@?#\\" for char in origin)
                 and url.path in {"", "/"} and url.port != 0)
    except ValueError:
        valid = False
    if len(secret.encode()) < 32 or not valid:
        raise HTTPException(503, "Servicio de previsualización no configurado.")
    now = datetime.now(timezone.utc)
    duration = 45
    layout = snapshot.layout_structure.get("public_layout") if snapshot else None
    if layout not in ("professional-v1", "product-v1"):
        layout = None
    ticket = jwt.encode({
        "iss": "cms-core", "aud": "cms-live-preview", "sub": str(admin.user_id),
        "jti": str(uuid7()), "iat": now, "exp": now + timedelta(seconds=duration),
        "document_id": str(document_id), "site_key": document.site_key,
        "content_type": document.content_type.value,
        "layout": layout,
        "template_id": str(document.template_id), "frozen": document.status == "PUBLICADO",
    }, secret, algorithm="HS256")
    response.headers["Cache-Control"] = "no-store"
    return PreviewTicket(ticket=ticket, websocket_url=f"{origin.rstrip('/')}/api/v1/documents/{document_id}/live-preview",
                         expires_in=duration)
