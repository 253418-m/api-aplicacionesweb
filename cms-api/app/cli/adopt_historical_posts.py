"""Incorpora artículos públicos de una revisión Quarto ya registrada."""

import argparse
import asyncio
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import posixpath
import re

import httpx2
from pydantic import BaseModel, TypeAdapter
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from uuid6 import uuid7

from app.core.delivery_config import SLUG, DeliverySettings
from app.core.exceptions import DomainError
from app.domain.enums import DocumentContentType, DocumentStatus
from app.domain.projects import SiteKey
from app.infrastructure.database.document_repository import SQLAlchemyDocumentRepository
from app.infrastructure.database.models import DocumentModel, TemplateModel
from app.infrastructure.database.template_repository import SQLAlchemyTemplateRepository
from app.infrastructure.delivery_http import DeliveryError, GeneratorHTTP
from app.schemas.document import FrozenTemplate
from app.services.delivery_queue import DeliveryQueue


NAME = "Artículo histórico importado"
LAYOUT = {"source_format": "quarto-historical-v1"}
CONTRACT = [{"field_key": key, "expected_type": "STRING", "is_required": False} for key in (
    "author", "description", "category", "categories", "image", "image-alt", "cover_source", "resources",
)]
FRONT = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*\r?\n", re.S)
TOKEN = re.compile(r'''\s*("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^,\[\]{}]+)\s*(,|$)''')


class SourceArticle(BaseModel):
    sha256: str
    resources: list[str]
    editorial_cover: str | None


@dataclass(frozen=True)
class Article:
    slug: str
    title: str
    published_at: datetime
    content: str
    metadata: dict[str, str]
    sha256: str


def scalar(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith('"'):
        value = json.loads(raw)
        if isinstance(value, str):
            return value
        raise ValueError("Se esperaba texto entre comillas.")
    if raw.startswith("'") and re.fullmatch(r"'(?:[^']|'')*'", raw):
        return raw[1:-1].replace("''", "'")
    if not raw or raw[0] in "'\"{[&*!|>" or " #" in raw or ": " in raw:
        raise ValueError("Metadato fuera del formato de importación.")
    return raw


def front_fields(header: str) -> dict:
    # El inventario usa un subconjunto plano de YAML. Se rechazan las
    # estructuras que el importador no puede proyectar sin pérdida.
    values = {}
    for line in header.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, separator, raw = line.partition(":")
        if not separator or not re.fullmatch(r"[a-z][a-z-]*", key) or key in values:
            raise ValueError("Se esperaban claves YAML planas y únicas.")
        raw = raw.strip()
        if key == "categories" and raw.startswith("[") and raw.endswith("]"):
            inner = raw[1:-1].strip()
            items = []
            while inner:
                token = TOKEN.match(inner)
                if token is None:
                    raise ValueError("La lista de categorías contiene un valor no admitido.")
                items.append(scalar(token[1]))
                inner = inner[token.end():].strip()
            values[key] = items
        else:
            values[key] = scalar(raw)
    return values


def collect(root: Path, sources: dict[str, SourceArticle]) -> list[Article]:
    posts = root / "posts"
    inherited = posts / "_metadata.yml"
    defaults = front_fields(inherited.read_text(encoding="utf-8-sig")) if inherited.exists() else {}
    found = []
    for path in sorted(posts.glob("*/index.qmd")):
        slug = path.parent.name
        data = path.read_bytes()
        text = data.decode("utf-8-sig")
        front = FRONT.match(text)
        if front is None:
            raise ValueError(f"{slug}: falta el encabezado YAML.")
        meta = front_fields(front[1])
        if meta.get("draft", "").casefold() in {"true", "yes", "on"}:
            continue
        source = sources.get(slug)
        digest = sha256(data).hexdigest()
        if not SLUG.fullmatch(slug) or source is None or digest != source.sha256:
            raise ValueError(f"{slug}: el QMD no coincide con la revisión registrada.")
        if set(meta) - {"title", "author", "date", "categories", "description", "image", "image-alt",
                        "body-classes", "title-block-style", "toc", "draft"}:
            raise ValueError(f"{slug}: hay metadatos que requieren conciliación.")
        for key, expected in (("body-classes", "article-page"), ("title-block-style", "none"), ("toc", "false")):
            if key in meta and meta[key] != expected:
                raise ValueError(f"{slug}: {key} requiere conciliación.")
        content = text[front.end():]
        title = meta.get("title", "")
        if (not title.strip() or not content.strip() or len(content) > 120_000 or "\x00" in content
                or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", meta.get("date", ""))):
            raise ValueError(f"{slug}: faltan título, contenido o fecha válida.")
        # Quarto solo conserva una fecha civil. El mediodía UTC mantiene el día en la demo.
        published_at = datetime.combine(date.fromisoformat(meta["date"]), time(12), timezone.utc)
        metadata = {key: meta[key] for key in ("description", "image-alt") if key in meta}
        author = meta.get("author", defaults.get("author"))
        if author is not None:
            metadata["author"] = author
        if "categories" in meta:
            categories = meta["categories"]
            if not isinstance(categories, list):
                raise ValueError(f"{slug}: se esperaba una lista de categorías.")
            if len(categories) == 1:
                metadata["category"] = categories[0]
            else:
                metadata["categories"] = json.dumps(categories, ensure_ascii=False)
        if "image" in meta:
            image = meta["image"]
            if "\\" in image or any(char in image for char in "?#:"):
                raise ValueError(f"{slug}: la portada requiere una ruta local.")
            resolved = posixpath.normpath(image.lstrip("/") if image.startswith("/") else f"posts/{slug}/{image}")
            if not resolved.startswith("images/") and resolved not in source.resources:
                raise ValueError(f"{slug}: portada fuera de los recursos registrados.")
            metadata["image"] = resolved
        elif source.editorial_cover:
            metadata["cover_source"] = source.editorial_cover
        if source.resources:
            metadata["resources"] = json.dumps(source.resources, ensure_ascii=False)
        found.append(Article(slug, title, published_at, content, metadata, digest))
    if set(sources) != {item.slug for item in found}:
        raise ValueError("La revisión registrada y el inventario local de artículos públicos difieren.")
    return found


def adopt(session: Session, queue: DeliveryQueue, articles: list[Article], *, apply: bool) -> dict:
    templates = SQLAlchemyTemplateRepository(session)
    if apply:
        templates.lock_catalog()
    repository = SQLAlchemyDocumentRepository(session)
    pending, existing = [], []
    for item in articles:
        row = repository.get_by_slug(item.slug)
        if row is None:
            pending.append(item)
        elif row.historical_source_sha256 == item.sha256 and row.site_key == SiteKey.PERSONAL_BLOG:
            existing.append(item.slug)
        else:
            raise ValueError(f"{item.slug}: colisión con un documento existente, requiere conciliación.")
    report = {"pending": [item.slug for item in pending], "existing": existing}
    if not apply or not pending:
        return report
    template = templates.get_by_name(NAME)
    snapshot = FrozenTemplate(layout_structure=LAYOUT, metadata_contract=CONTRACT, allow_published_edit=False)
    now = datetime.now(timezone.utc)
    if template is None:
        template = TemplateModel(template_id=uuid7(), name=NAME, target_type=DocumentContentType.POST,
                                 is_default=False, created_at=now, retired_at=now, **snapshot.model_dump(mode="json"))
        templates.create(template)
    elif (FrozenTemplate.model_validate(template) != snapshot or template.target_type != DocumentContentType.POST
          or template.retired_at is None):
        raise ValueError("La plantilla de adopción existente requiere conciliación.")
    for item in pending:
        document = DocumentModel(
            document_id=uuid7(), slug=item.slug, title=item.title, content_type=DocumentContentType.POST,
            site_key=SiteKey.PERSONAL_BLOG, status=DocumentStatus.PUBLICADO, template_id=template.template_id,
            frozen_template=snapshot.model_dump(mode="json"), metadata_values=item.metadata, content=item.content,
            created_at=now, updated_at=now, published_at=item.published_at, historical_source_sha256=item.sha256,
        )
        repository.create(document)
    operation = queue.enqueue(session, document, action="publish")
    return {"adopted": report["pending"], "existing": existing, "operation_id": str(operation.operation_id)}


async def inventory(settings: DeliverySettings) -> dict[str, SourceArticle]:
    async with httpx2.AsyncClient(trust_env=False, follow_redirects=False) as client:
        generator = GeneratorHTTP(settings, client)
        return await generator.article_inventory(TypeAdapter(dict[str, SourceArticle]))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_root", type=Path)
    parser.add_argument("--apply", action="store_true", help="Persiste la adopción; por defecto solo inventaría.")
    args = parser.parse_args()
    try:
        url = make_url(os.environ.get("DATABASE_URL", ""))
        if url.drivername != "postgresql+psycopg" or url.host not in {"127.0.0.1", "::1"} or url.query:
            raise ValueError("Se requiere DATABASE_URL explícita de PostgreSQL en loopback.")
        settings = DeliverySettings()
        articles = collect(args.source_root, asyncio.run(inventory(settings)))
        engine = create_engine(url, hide_parameters=True)
        with Session(engine) as session, session.begin():
            report = adopt(session, DeliveryQueue(settings), articles, apply=args.apply)
        print(json.dumps(report, ensure_ascii=False))
    except (DeliveryError, SQLAlchemyError):
        print("La adopción no pudo verificar el generador o la base indicada.")
        return 1
    except (DomainError, OSError, ValueError) as exc:
        print(f"Adopción detenida: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
