"""Snapshots autorizados y registro transaccional de revisiones del destino."""

from datetime import timezone
import json
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload
from uuid6 import uuid7

from app.core.delivery_config import DEPLOYMENT, PUBLICATION_HOLD, SLUG, DeliverySettings
from app.core.exceptions import BusinessRuleViolation, DomainConflict, DomainError, ResourceNotFound
from app.domain.enums import DocumentContentType, DocumentStatus
from app.domain.projects import SiteKey
from app.domain.public_landing import PUBLIC_LANDINGS, managed_landing
from app.domain.review import editorial_data, review_hash
from app.infrastructure.database.models import DeliveryDestination, DeliveryOperation, DocumentModel
from app.schemas.document import FrozenTemplate
from app.services.media import snapshot_assets


class DeliveryUnavailable(DomainError):
    """El Core aún no puede asumir el encargo de entrega."""


def lock_destination(session: Session) -> DeliveryDestination:
    return session.scalars(
        select(DeliveryDestination).where(DeliveryDestination.deployment_key == DEPLOYMENT).with_for_update()
    ).one()


def live_article_ids(session: Session, *, project: bool = False) -> set[str]:
    payload = session.scalar(select(DeliveryOperation.payload).join(
        DeliveryDestination, DeliveryDestination.public_operation_id == DeliveryOperation.operation_id,
    ).where(DeliveryDestination.deployment_key == DEPLOYMENT))
    return {
        item["document_id"] for item in (payload or {}).get("manifest", {}).get("documents", [])
        if item.get("content_type", "POST") == "POST" and (item.get("project_details") is not None) == project
    }


def _route(document: DocumentModel) -> str:
    if document.content_type == DocumentContentType.LANDING:
        return PUBLIC_LANDINGS[document.site_key][2]
    slug = document.slug
    if len(slug) > 120 or not SLUG.fullmatch(slug):
        raise BusinessRuleViolation("El slug excede los límites del generador.")
    if document.project_details is not None:
        if slug in {"puravida", "index"}:
            raise DomainConflict("La ruta pertenece al catálogo o a un proyecto histórico.")
        return f"/proyectos/{slug}/"
    return f"/posts/{slug}/"


def _snapshot(session: Session, document: DocumentModel) -> dict:
    template = FrozenTemplate.from_stored(document.frozen_template)
    if template is None or document.published_at is None:
        raise DomainConflict("Un documento gestionado carece de snapshot o fecha histórica verificable.")
    editorial = editorial_data(document)
    blocks = editorial["blocks"]
    if not blocks and document.content.strip():
        blocks = [{
            "block_id": str(uuid5(NAMESPACE_URL, f"cms:{document.document_id}:legacy")),
            "order_index": 1,
            "block_type": "MARKDOWN_LEGACY",
            "content_payload": {"markdown": document.content},
        }]
    if not blocks or len(blocks) > 500 or len(document.title) > 1000:
        raise BusinessRuleViolation("El documento excede los límites de publicación del generador.")
    result = {
        "document_id": str(document.document_id),
        "editorial_version": review_hash(editorial),
        "canonical_path": _route(document),
        "site_key": document.site_key,
        "content_type": document.content_type,
        "slug": document.slug,
        "title": document.title,
        "published_at": document.published_at.astimezone(timezone.utc).isoformat(),
        "frozen_template": template.model_dump(mode="json"),
        "metadata_values": document.metadata_values or {},
        "canvas_blocks": blocks,
        "engine": "quarto",
    }
    if assets := snapshot_assets(session, document):
        result["media"] = assets
    if document.cover:
        result["cover"] = document.cover
    if document.project_details is not None:
        result["project_details"] = document.project_details
    return result


class DeliveryQueue:
    def __init__(self, settings: DeliverySettings | None) -> None:
        self.settings = settings

    def _ready_destination(self, session: Session) -> DeliveryDestination:
        settings = self.settings
        if settings is None:
            raise DeliveryUnavailable("Configura el generador y la entrega local antes de publicar POSTS.")
        destination = lock_destination(session)
        if destination.binding != settings.binding or destination.reserved_routes is None:
            raise DeliveryUnavailable("La configuración de entrega aún no ha sido verificada por el worker.")
        if settings.delivery_public_origin:
            try:
                (settings.delivery_local_root / PUBLICATION_HOLD).lstat()
            except FileNotFoundError:
                pass
            except OSError:
                raise DeliveryUnavailable("No se pudo verificar la disponibilidad de la entrega.") from None
            else:
                raise DeliveryUnavailable("Hay una promoción pública en conciliación. Reintenta después.")
        return destination

    def retry(self, session: Session, operation_id: UUID) -> DeliveryOperation:
        destination = self._ready_destination(session)
        failed = session.get(DeliveryOperation, operation_id, with_for_update=True)
        if failed is None or failed.deployment_key != destination.deployment_key:
            raise ResourceNotFound("No se encontró la operación de entrega.")
        if (failed.delivery_state != "FAILED" or failed.manifest_revision != destination.desired_revision
                or failed.manifest_revision <= destination.public_revision):
            raise DomainConflict("Solo se puede reintentar el último manifiesto fallido del sitio.")
        return self._append(session, destination, failed.document_id, failed.payload)

    def enqueue(self, session: Session, document: DocumentModel, *, action: str,
                first_publication: bool = False, initial_import: bool = False) -> DeliveryOperation:
        destination = self._ready_destination(session)
        settings = self.settings
        if initial_import and destination.public_revision:
            raise DomainConflict("La importación requiere un destino sin entrega activa.")
        route = _route(document)
        if route in destination.reserved_routes and not document.historical_source_sha256:
            raise DomainConflict("La ruta está reservada por las fuentes históricas.")

        managed = select(DeliveryOperation.operation_id).where(DeliveryOperation.document_id == DocumentModel.document_id,
                                                                DeliveryOperation.deployment_key == DEPLOYMENT).exists()
        if (not first_publication and not document.historical_source_sha256 and document.slug not in settings.adopted_slugs
                and not session.scalar(select(managed).where(DocumentModel.document_id == document.document_id))):
            raise DomainConflict("El documento histórico requiere conciliación y adopción antes de cambiar su entrega.")

        adopted = list(session.scalars(select(DocumentModel.slug).where(
            DocumentModel.historical_source_sha256.is_not(None),
        ).order_by(DocumentModel.slug)))
        historical_routes = {f"/posts/{slug}/" for slug in adopted}
        query = select(DocumentModel).where(
            DocumentModel.status == DocumentStatus.PUBLICADO,
            managed | (DocumentModel.historical_source_sha256.is_not(None)) | (DocumentModel.site_key == SiteKey.PERSONAL_BLOG)
            & DocumentModel.slug.in_(settings.adopted_slugs) | (DocumentModel.document_id == document.document_id),
        ).options(joinedload(DocumentModel.canvas_blocks)).order_by(DocumentModel.slug)
        rows = [row for row in session.scalars(query).unique()
                if row.content_type == DocumentContentType.POST or managed_landing(row, row.frozen_template)]
        documents = [_snapshot(session, row) for row in rows]
        if len(documents) > 500 or any(item["canonical_path"] in destination.reserved_routes
                                       and item["canonical_path"] not in historical_routes for item in documents):
            raise DomainConflict("El manifiesto excede su alcance o coincide con una fuente histórica.")
        for row, snapshot in zip(rows, documents, strict=True):
            for field, project in (("featured_article_ids", False), ("featured_project_ids", True)):
                if (selection := getattr(row, field)) is not None:
                    effective = ({item["document_id"] for item in documents
                                  if item["content_type"] == "POST" and ("project_details" in item) == project}
                                 if initial_import else live_article_ids(session, project=project))
                    snapshot[field] = [value for value in selection if value in effective]
        manifest = {"source_revision": settings.delivery_source_revision, "documents": documents}
        if adopted:
            manifest["adopted_slugs"] = adopted
        payload = {
            "site_key": document.site_key, "deployment_key": DEPLOYMENT, "action": action,
            "target": {"document_id": str(document.document_id), "canonical_path": route},
            "manifest": manifest,
        }
        return self._append(session, destination, document.document_id, payload)

    @staticmethod
    def _append(session: Session, destination: DeliveryDestination, document_id: UUID, payload: dict) -> DeliveryOperation:
        operation_id = uuid7()
        revision = destination.desired_revision + 1
        payload = {**payload, "operation_id": str(operation_id), "manifest_revision": revision}
        if len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > 2 * 1024 * 1024:
            raise BusinessRuleViolation("El manifiesto excede el límite HTTP del generador.")
        now = session.scalar(select(func.clock_timestamp()))
        row = DeliveryOperation(operation_id=operation_id, document_id=document_id,
                                deployment_key=DEPLOYMENT, manifest_revision=revision, action=payload["action"],
                                payload=payload, delivery_state="PENDING", attempts=0,
                                next_attempt_at=now, created_at=now, updated_at=now)
        destination.desired_revision = revision
        session.add(row)
        session.flush()
        return row
