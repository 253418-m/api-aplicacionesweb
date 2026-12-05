"""Acceso SQLAlchemy; el servicio es dueño de la transacción."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, text, tuple_
from sqlalchemy.orm import Session

from app.domain.enums import DocumentStatus, TemplateTargetType
from app.infrastructure.database.models import DocumentModel, ReviewRequestModel, TemplateModel


class SQLAlchemyTemplateRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def lock_catalog(self, *, write: bool = True) -> None:
        # Las operaciones editoriales que consumen plantillas pueden coexistir.
        # Ambas modalidades preceden a cualquier bloqueo de fila de documento.
        mode = "SHARE ROW EXCLUSIVE" if write else "ROW EXCLUSIVE"
        self._session.execute(text(f"LOCK TABLE templates IN {mode} MODE"))

    def get_by_id(self, template_id: UUID) -> TemplateModel | None:
        return self._session.get(TemplateModel, template_id)

    def get_by_name(self, name: str) -> TemplateModel | None:
        return self._session.scalar(select(TemplateModel).where(TemplateModel.name == name))

    def count(self) -> int:
        return self._session.scalar(select(func.count()).select_from(TemplateModel).where(
            TemplateModel.retired_at.is_(None),
        ))

    def get_default(self) -> TemplateModel | None:
        return self._session.scalar(select(TemplateModel).where(
            TemplateModel.is_default.is_(True), TemplateModel.retired_at.is_(None),
        ))

    def list_all(
        self, target_type: TemplateTargetType | None = None, *,
        after: tuple[datetime, UUID] | None = None, limit: int | None = None,
    ) -> list[TemplateModel]:
        statement = select(TemplateModel).where(TemplateModel.retired_at.is_(None)).order_by(
            TemplateModel.created_at, TemplateModel.template_id,
        )
        if target_type is not None:
            statement = statement.where(TemplateModel.target_type == target_type.value)
        if after is not None:
            statement = statement.where(tuple_(TemplateModel.created_at, TemplateModel.template_id) > after)
        return list(self._session.scalars(statement.limit(limit)))

    def create(self, template: TemplateModel) -> None:
        self._session.add(template)
        self._session.flush()

    def update(self, template: TemplateModel) -> None:
        self._session.add(template)
        self._session.flush()

    def delete(self, template: TemplateModel) -> None:
        self._session.delete(template)
        self._session.flush()

    def lock_editable_documents(self, template_id: UUID) -> list[DocumentModel]:
        return list(self._session.scalars(select(DocumentModel).where(
            DocumentModel.template_id == template_id,
            DocumentModel.status.in_((DocumentStatus.BORRADOR, DocumentStatus.EN_REVISION)),
        ).order_by(DocumentModel.document_id).with_for_update()))

    def has_historical_references(self, template_id: UUID) -> bool:
        # Tras reasignar quedan solo referencias históricas en documents.
        # Los snapshots de revisión conservan la identidad original como JSON.
        self._session.flush()
        return bool(self._session.scalar(select(
            select(DocumentModel.document_id).where(DocumentModel.template_id == template_id).exists()
            | select(ReviewRequestModel.request_id).where(
                ReviewRequestModel.snapshot["template_id"].astext == str(template_id),
            ).exists()
        )))
