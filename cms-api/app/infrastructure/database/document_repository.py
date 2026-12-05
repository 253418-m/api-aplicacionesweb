"""Consultas y escrituras de Documents, sin reglas de lifecycle."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, select, update
from sqlalchemy.orm import Session, joinedload

from app.domain.enums import DocumentContentType, DocumentStatus
from app.domain.projects import SiteKey
from app.infrastructure.database.models import CanvasBlockModel, DocumentModel, ReviewReportModel, ReviewRequestModel, TemplateModel
from app.infrastructure.database.template_repository import SQLAlchemyTemplateRepository


class SQLAlchemyDocumentRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def lock_template_catalog(self) -> None:
        SQLAlchemyTemplateRepository(self._session).lock_catalog(write=False)

    def get_by_id(self, document_id: UUID, *, for_update: bool = False) -> DocumentModel | None:
        query = select(DocumentModel).where(DocumentModel.document_id == document_id)
        if for_update:
            return self._session.scalar(query.with_for_update())
        # Leer la proyección y el lienzo en el mismo snapshot de PostgreSQL.
        return self._session.execute(query.options(joinedload(DocumentModel.canvas_blocks))).unique().scalar_one_or_none()

    def get_detail_by_id(self, document_id: UUID) -> tuple[DocumentModel, ReviewRequestModel | None, ReviewReportModel | None] | None:
        statement = (
            select(DocumentModel, ReviewRequestModel, ReviewReportModel)
            .outerjoin(ReviewRequestModel, and_(
                ReviewRequestModel.document_id == DocumentModel.document_id,
                ReviewRequestModel.invalidated_at.is_(None),
                DocumentModel.status.in_((DocumentStatus.EN_REVISION, DocumentStatus.PUBLICADO, DocumentStatus.ARCHIVADO)),
            ))
            .outerjoin(ReviewReportModel, ReviewReportModel.request_id == ReviewRequestModel.request_id)
            .options(joinedload(DocumentModel.canvas_blocks))
            .where(DocumentModel.document_id == document_id)
        )
        return self._session.execute(statement).unique().tuples().one_or_none()

    def get_active_review(self, document_id: UUID) -> tuple[ReviewRequestModel, ReviewReportModel | None] | None:
        statement = (
            select(ReviewRequestModel, ReviewReportModel)
            .outerjoin(ReviewReportModel, ReviewReportModel.request_id == ReviewRequestModel.request_id)
            .where(ReviewRequestModel.document_id == document_id, ReviewRequestModel.invalidated_at.is_(None))
        )
        return self._session.execute(statement).tuples().one_or_none()

    def invalidate_review(self, document_id: UUID, when: datetime) -> None:
        self._session.execute(update(ReviewRequestModel).where(
            ReviewRequestModel.document_id == document_id, ReviewRequestModel.invalidated_at.is_(None),
        ).values(invalidated_at=when))

    def has_review_reports(self, document_id: UUID) -> bool:
        return bool(self._session.scalar(select(
            select(ReviewReportModel.report_id).where(ReviewReportModel.document_id == document_id).exists()
        )))

    def get_by_slug(self, slug: str) -> DocumentModel | None:
        return self._session.scalar(select(DocumentModel).where(DocumentModel.slug == slug))

    def list_all(
        self, content_type: DocumentContentType | None = None,
        status: DocumentStatus | None = None, *, site_key: SiteKey | None = None, title: str | None = None,
    ) -> list[DocumentModel]:
        query = select(DocumentModel).order_by(DocumentModel.created_at, DocumentModel.document_id)
        if content_type is not None:
            query = query.where(DocumentModel.content_type == content_type.value)
        if status is not None:
            query = query.where(DocumentModel.status == status.value)
        if site_key is not None:
            query = query.where(DocumentModel.site_key == site_key.value)
        if title:
            query = query.where(DocumentModel.title.icontains(title, autoescape=True))
        return list(self._session.scalars(query))

    def get_templates(self, template_ids: set[UUID]) -> dict[UUID, TemplateModel]:
        # Lectura estable del contrato durante validación/escritura. El orden
        # común evita adquirir las mismas filas en distinto orden al cambiarlas.
        rows = self._session.scalars(
            select(TemplateModel).where(TemplateModel.template_id.in_(template_ids))
            .order_by(TemplateModel.template_id).with_for_update(read=True)
        )
        return {row.template_id: row for row in rows}

    def create(self, document: DocumentModel) -> None:
        self._session.add(document)
        self._session.flush()

    def replace_canvas(self, document: DocumentModel, blocks: list[CanvasBlockModel]) -> None:
        current = {block.block_id: block for block in document.canvas_blocks}
        retained = [current[block.block_id] for block in blocks if block.block_id in current]
        occupied = {block.order_index for block in current.values()}
        temporary = len(blocks) + 1
        # Liberar posiciones finales antes de un intercambio. La fila de
        # Document ya está bloqueada por el servicio hasta el commit.
        for block in blocks:
            previous = current.get(block.block_id)
            if previous is not None and previous.order_index != block.order_index:
                while temporary in occupied:
                    temporary += 1
                previous.order_index = temporary
                temporary += 1
        document.canvas_blocks = retained
        self._session.flush()

        ordered = []
        for block in blocks:
            target = current.get(block.block_id, block)
            target.order_index = block.order_index
            target.block_type = block.block_type
            target.content_payload = block.content_payload
            target.style_config = block.style_config
            ordered.append(target)
        document.canvas_blocks = ordered

    def update(self, document: DocumentModel) -> None:
        self._session.add(document)
        self._session.flush()

    def delete(self, document: DocumentModel) -> None:
        self._session.delete(document)
        self._session.flush()
