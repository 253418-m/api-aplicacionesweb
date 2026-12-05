"""Biblioteca privada y subida binaria acotada."""

from datetime import datetime, timezone
from hashlib import sha256
from threading import BoundedSemaphore
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import AwareDatetime, BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.dependencies.auth import get_current_admin
from app.core.exceptions import BusinessRuleViolation
from app.domain.projects import SiteKey
from app.infrastructure.database.models.media import MediaAsset, MediaReference
from app.infrastructure.database.session import SessionLocal, get_session
from app.services.media import MAX_UPLOAD, media_path, store_root, upload

router = APIRouter(prefix="/media", tags=["media"], dependencies=[Depends(get_current_admin)])
Db = Annotated[Session, Depends(get_session)]
decoder = BoundedSemaphore(1)


class MediaItem(BaseModel):
    media_id: UUID
    name: str
    site_key: SiteKey
    path: str
    size: int
    width: int
    height: int
    created_at: AwareDatetime


def item(row: MediaAsset) -> MediaItem:
    return MediaItem(media_id=row.media_id, name=row.name, site_key=row.site_key, path=media_path(row.media_id),
                     size=row.size, width=row.width, height=row.height, created_at=row.created_at)


def get_asset(session: Session, media_id: UUID, *, lock: bool = False) -> MediaAsset:
    query = select(MediaAsset).where(MediaAsset.media_id == media_id, MediaAsset.retired_at.is_(None))
    row = session.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise HTTPException(404, "Recurso multimedia no encontrado.")
    return row


@router.get("", response_model=list[MediaItem])
def list_media(session: Db, site_key: SiteKey | None = None, q: Annotated[str, Query(max_length=120)] = "",
               before: UUID | None = None, limit: Annotated[int, Query(ge=1, le=100)] = 24):
    query = select(MediaAsset).where(MediaAsset.retired_at.is_(None))
    if site_key:
        query = query.where(MediaAsset.site_key == site_key)
    if q.strip():
        query = query.where(MediaAsset.name.icontains(q.strip(), autoescape=True))
    if before:
        query = query.where(MediaAsset.media_id < before)
    return [item(row) for row in session.scalars(query.order_by(MediaAsset.media_id.desc()).limit(limit))]


def create_asset(data: bytes, name: str, site_key: SiteKey) -> MediaItem:
    if not decoder.acquire(blocking=False):
        raise HTTPException(503, "El procesador multimedia está ocupado. Reintenta.")
    try:
        with SessionLocal.begin() as session:
            return item(upload(session, data, name=name, site_key=site_key.value))
    except BusinessRuleViolation as error:
        raise HTTPException(422, str(error)) from None
    except OSError:
        raise HTTPException(503, "El almacenamiento multimedia no está disponible.") from None
    finally:
        decoder.release()


@router.post("", status_code=201, response_model=MediaItem,
             openapi_extra={"requestBody": {"required": True, "content": {"application/octet-stream":
                            {"schema": {"type": "string", "format": "binary"}}}}})
async def create_media(request: Request, site_key: SiteKey, name: Annotated[str, Query(min_length=1, max_length=180)]):
    if request.headers.get("content-type", "").split(";")[0].lower() != "application/octet-stream":
        raise HTTPException(415, "Usa application/octet-stream.")
    received = bytearray()
    async for chunk in request.stream():
        if len(received) + len(chunk) > MAX_UPLOAD:
            raise HTTPException(413, "La imagen supera 10 MiB.")
        received.extend(chunk)
    return await run_in_threadpool(create_asset, bytes(received), name, site_key)


@router.get("/{media_id}", response_model=MediaItem)
def get_media(media_id: UUID, session: Db):
    return item(get_asset(session, media_id))


@router.get("/{media_id}/file")
def get_file(media_id: UUID, session: Db):
    row = get_asset(session, media_id)
    try:
        file = store_root() / f"{media_id}.webp"
        if file.resolve() != file:
            raise OSError
        with file.open("rb") as stream:
            data = stream.read(row.size + 1)
        if len(data) != row.size or sha256(data).hexdigest() != row.sha256:
            raise OSError
    except OSError:
        raise HTTPException(503, "El archivo multimedia no está disponible o no coincide con su huella.") from None
    return Response(data, media_type="image/webp", headers={
        "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
    })


@router.delete("/{media_id}", status_code=204)
def retire_media(media_id: UUID):
    with SessionLocal.begin() as session:
        row = get_asset(session, media_id, lock=True)
        if session.scalar(select(MediaReference.media_id).where(MediaReference.media_id == media_id).limit(1)):
            raise HTTPException(409, "El recurso está protegido por su historial editorial.")
        row.retired_at = datetime.now(timezone.utc)
    return Response(status_code=204)
