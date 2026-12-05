"""Normalización de imágenes y autorización editorial de referencias."""

from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from uuid import UUID

from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from uuid6 import uuid7

from app.core.exceptions import BusinessRuleViolation
from app.infrastructure.database.models.media import MediaAsset, MediaReference

MAX_UPLOAD = 10 * 1024 * 1024
MAX_PIXELS = 24_000_000
FORMATS = {"JPEG", "PNG", "WEBP"}
MEDIA_PREFIX = "images/media/"
MEDIA_NAME = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.webp")


def media_path(media_id: UUID) -> str:
    return f"{MEDIA_PREFIX}{media_id}.webp"


def store_root() -> Path:
    value = os.getenv("CMS_MEDIA_DIR")
    if not value or not Path(value).is_absolute():
        raise OSError("CMS_MEDIA_DIR debe apuntar a almacenamiento persistente absoluto.")
    return Path(value).resolve()


def optimize(data: bytes) -> tuple[bytes, int, int]:
    try:
        with Image.open(BytesIO(data), formats=sorted(FORMATS)) as original:
            width, height = original.size
            if (not width or not height or width * height > MAX_PIXELS
                    or max(width, height) > 8192 or max(width, height) > 12 * min(width, height)
                    or getattr(original, "is_animated", False)):
                raise ValueError("Dimensiones o animación fuera de los límites.")
            original.load()
            aligned = ImageOps.exif_transpose(original)
            alpha = aligned.mode in {"RGBA", "LA"} or "transparency" in aligned.info
            converted = aligned.convert("RGBA" if alpha else "RGB")
            converted.thumbnail((1920, 1920), Image.Resampling.LANCZOS)
            # Una superficie nueva impide propagar perfiles, EXIF y metadatos del archivo recibido.
            clean = Image.new(converted.mode, converted.size)
            clean.paste(converted)
            output = BytesIO()
            clean.save(output, "WEBP", quality=85, method=4)
            return output.getvalue(), clean.width, clean.height
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise BusinessRuleViolation("Se requiere una imagen JPEG, PNG o WebP válida y de proporciones admitidas.") from None


def upload(session, data: bytes, *, name: str, site_key: str) -> MediaAsset:
    image, width, height = optimize(data)
    media_id = uuid7()
    root = store_root()
    root.mkdir(parents=True, exist_ok=True)
    if any(ord(char) < 32 or char in "/\\" for char in name) or not name.strip():
        raise BusinessRuleViolation("El nombre del archivo no es válido.")
    with NamedTemporaryFile(dir=root, delete=False) as temporary:
        pending = Path(temporary.name)
    try:
        with pending.open("wb") as stream:
            stream.write(image)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(pending, root / f"{media_id}.webp")
    finally:
        pending.unlink(missing_ok=True)
    row = MediaAsset(media_id=media_id, site_key=site_key, name=name.strip(), width=width, height=height,
                     size=len(image), sha256=sha256(image).hexdigest(), created_at=datetime.now(timezone.utc))
    session.add(row)
    session.flush()
    return row


def authorized_ids(document) -> set[UUID]:
    paths = [block.content_payload["url"] for block in document.canvas_blocks if block.block_type == "IMAGE"]
    identifiers = {UUID(path[len(MEDIA_PREFIX):-5]) for path in paths
                   if path.startswith(MEDIA_PREFIX) and MEDIA_NAME.fullmatch(path[len(MEDIA_PREFIX):])}
    if any(path.startswith(MEDIA_PREFIX) and not MEDIA_NAME.fullmatch(path[len(MEDIA_PREFIX):]) for path in paths):
        raise BusinessRuleViolation("La ruta multimedia no es válida.")
    if document.cover is not None:
        if document.content_type != "POST":
            raise BusinessRuleViolation("La portada solo está disponible para artículos.")
        identifiers.add(UUID(document.cover["media_id"]))
    return identifiers


def record_references(session, document) -> None:
    ids = authorized_ids(document)
    if not ids:
        return
    rows = session.scalars(select(MediaAsset).where(MediaAsset.media_id.in_(ids))
                           .order_by(MediaAsset.media_id).with_for_update()).all()
    if len(rows) != len(ids) or any(row.retired_at is not None for row in rows):
        raise BusinessRuleViolation("El documento referencia un recurso inexistente o retirado.")
    session.execute(insert(MediaReference).values(
        [{"media_id": row.media_id, "document_id": document.document_id} for row in rows]
    ).on_conflict_do_nothing())


def snapshot_assets(session, document) -> list[dict]:
    ids = authorized_ids(document)
    if not ids:
        return []
    rows = session.scalars(select(MediaAsset).join(MediaReference).where(
        MediaAsset.media_id.in_(ids), MediaReference.document_id == document.document_id,
        MediaAsset.retired_at.is_(None),
    ).order_by(MediaAsset.media_id)).all()
    if len(rows) != len(ids):
        raise BusinessRuleViolation("El manifiesto requiere referencias multimedia verificadas.")
    return [{"path": media_path(row.media_id), "sha256": row.sha256, "size": row.size} for row in rows]
