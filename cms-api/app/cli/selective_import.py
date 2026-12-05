"""Transferencia selectiva desde un respaldo restaurado y hacia una base nueva."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
from uuid import UUID

from sqlalchemy import create_engine, insert, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.delivery_config import DeliverySettings
from app.core.exceptions import DomainError
from app.infrastructure.database.models import DeliveryOperation, DocumentModel, TemplateModel
from app.infrastructure.database.models.canvas_block import CanvasBlockModel
from app.infrastructure.database.models.media import MediaAsset, MediaReference
from app.infrastructure.database.models.review_report import ReviewReportModel
from app.infrastructure.database.models.review_request import ReviewRequestModel
from app.services.delivery_queue import DeliveryQueue, lock_destination


HEAD = "0012_project_publications"


def rows(session, model, condition=True):
    return [dict(row) for row in session.execute(select(model.__table__).where(condition)).mappings()]


def choose(rows_, ids, key):
    chosen = [row for row in rows_ if row[key] in ids]
    if {row[key] for row in chosen} != ids:
        raise ValueError(f"La selección contiene identificadores inexistentes en {key}.")
    return chosen


def snapshot(source, plan, *, requeue_pending_reviews=False):
    all_docs = rows(source, DocumentModel)
    ids = {UUID(value) for value in plan["documents"]}
    docs = choose(all_docs, ids, "document_id")
    if not docs or not any(row["status"] == "PUBLICADO" for row in docs):
        raise ValueError("Selecciona al menos un documento publicado.")
    for row in docs:
        if row["site_key"] is None:
            raise ValueError("La selección incluye un documento sin proyecto.")
        for field in ("featured_article_ids", "featured_project_ids"):
            if row[field] is not None:
                row[field] = [value for value in row[field] if UUID(value) in ids]
    template_ids = {row["template_id"] for row in docs} | {UUID(value) for value in plan.get("templates", [])}
    templates = choose(rows(source, TemplateModel), template_ids, "template_id")
    if not any(row["is_default"] and row["retired_at"] is None for row in templates):
        raise ValueError("Incluye la plantilla activa predeterminada de origen.")
    refs = rows(source, MediaReference, MediaReference.document_id.in_(ids))
    media_ids = {row["media_id"] for row in refs} | {UUID(value) for value in plan.get("media", [])}
    media = choose(rows(source, MediaAsset), media_ids, "media_id")
    blocks = rows(source, CanvasBlockModel, CanvasBlockModel.document_id.in_(ids))
    requests = rows(source, ReviewRequestModel, ReviewRequestModel.document_id.in_(ids))
    active_reviews = {row["document_id"]: row for row in requests if row["invalidated_at"] is None}
    for doc in docs:
        if doc["status"] == "EN_REVISION":
            active = active_reviews.get(doc["document_id"])
            if active is None:
                raise ValueError("Un documento en revisión carece de su encargo activo.")
            if active["completed_at"] is None and not requeue_pending_reviews:
                raise ValueError("Usa --requeue-pending-reviews para trasladar los encargos activos incompletos.")
    pending_ids = {active_reviews[doc["document_id"]]["request_id"] for doc in docs
                   if doc["status"] == "EN_REVISION"}
    requests = [row for row in requests
                if row["completed_at"] is not None or row["request_id"] in pending_ids]
    for row in requests:
        status = "pending" if row["completed_at"] is None else "delivered"
        row.update(dispatch_status=status, analysis_attempts=0, delivery_attempts=0,
                   next_attempt_at=None, lease_token=None, lease_until=None,
                   pending_report=None, callback_key=None, dispatch_error=None)
    reports = rows(source, ReviewReportModel, ReviewReportModel.document_id.in_(ids))
    known_requests = {row["request_id"] for row in requests}
    if any(row["request_id"] is not None and row["request_id"] not in known_requests for row in reports):
        raise ValueError("La selección contiene un dictamen sin solicitud concluida.")
    omitted = {row["slug"] for row in all_docs if row["historical_source_sha256"]
               and row["document_id"] not in ids}
    return [(TemplateModel, templates), (DocumentModel, docs), (CanvasBlockModel, blocks),
            (MediaAsset, media), (MediaReference, refs), (ReviewRequestModel, requests),
            (ReviewReportModel, reports)], omitted


def head(session):
    if session.scalar(text("select version_num from alembic_version")) != HEAD:
        raise ValueError(f"Se requiere Alembic {HEAD} en ambos destinos.")


def transfer(target, tables, omitted, media_source, media_target, created):
    destination = lock_destination(target)
    if (destination.desired_revision or target.scalar(select(DocumentModel.document_id).limit(1))
            or target.scalar(select(TemplateModel.template_id).limit(1)) or any(media_target.iterdir())):
        raise ValueError("El destino editorial y el directorio de medios deben estar vacíos.")
    if not destination.binding or destination.reserved_routes is None:
        raise ValueError("Verifica el vínculo del destino antes de importar.")
    if any(f"/posts/{slug}/" in destination.reserved_routes for slug in omitted):
        raise ValueError("El registro público aún incluye históricos omitidos por el plan.")
    for model, records in tables:
        if model is MediaAsset:
            for row in records:
                name = f"{row['media_id']}.webp"
                source = media_source / name
                if not source.is_file() or source.is_symlink() or source.stat().st_size != row["size"]:
                    raise ValueError(f"Falta un medio autorizado o su tamaño difiere: {name}")
                data = source.read_bytes()
                if sha256(data).hexdigest() != row["sha256"]:
                    raise ValueError(f"El hash del medio difiere: {name}")
                file = media_target / name
                with file.open("xb") as stream:
                    created.append(file)
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
        if records:
            target.execute(insert(model.__table__), records)
    queue = DeliveryQueue(DeliverySettings())
    for row in target.scalars(select(DocumentModel).where(DocumentModel.status == "PUBLICADO")
                              .order_by(DocumentModel.slug)):
        operation = queue.enqueue(target, row, action="publish", first_publication=True, initial_import=True)
    return operation.manifest_revision


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--requeue-pending-reviews", action="store_true",
                        help="Conserva los encargos activos y reinicia su despacho en el destino.")
    parser.add_argument("--media-source", type=Path)
    parser.add_argument("--media-target", type=Path)
    args = parser.parse_args()
    created = []
    try:
        plan = json.loads(args.plan.read_text(encoding="utf-8-sig"))
        source = make_url(os.environ["CMS_IMPORT_SOURCE_URL"])
        if source.drivername != "postgresql+psycopg" or source.host not in {"127.0.0.1", "::1"}:
            raise ValueError("El origen debe ser el respaldo restaurado en loopback.")
        with Session(create_engine(source, hide_parameters=True)) as session, session.begin():
            session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            head(session)
            tables, omitted = snapshot(session, plan, requeue_pending_reviews=args.requeue_pending_reviews)
        result = {"rows": {model.__tablename__: len(records) for model, records in tables},
                  "exclude_managed_slugs": sorted(omitted)}
        if args.apply:
            target = make_url(os.environ["CMS_IMPORT_TARGET_URL"])
            if target.drivername != source.drivername or (
                target.host, target.port or 5432, target.database
            ) == (source.host, source.port or 5432, source.database):
                raise ValueError("Usa un destino PostgreSQL separado.")
            if not (args.media_source and args.media_target and args.media_target.is_dir()
                    and not args.media_target.is_symlink()
                    and args.media_source.resolve() != args.media_target.resolve()):
                raise ValueError("Indica directorios de medios separados y crea el destino vacío.")
            with Session(create_engine(target, hide_parameters=True)) as session, session.begin():
                head(session)
                result["desired_revision"] = transfer(session, tables, omitted, args.media_source,
                                                      args.media_target, created)
            created.clear()
        print(json.dumps(result, ensure_ascii=False))
    except (SQLAlchemyError, DomainError, ValueError, KeyError, OSError) as error:
        # Si se pierde la conexión al confirmar, conserva los medios para conciliación.
        if not isinstance(error, SQLAlchemyError):
            for file in created:
                file.unlink(missing_ok=True)
        message = str(error) if isinstance(error, (ValueError, DomainError)) else type(error).__name__
        parser.exit(1, f"Importación detenida. {message}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
