"""Dictamen editorial asociado a un documento, sin información duplicada."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, ForeignKeyConstraint, Index, PrimaryKeyConstraint, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.infrastructure.database.base import Base

if TYPE_CHECKING:
    from app.infrastructure.database.models.document import DocumentModel


class ReviewReportModel(Base):
    """Un dictamen histórico puede carecer de una solicitud verificable."""

    __tablename__ = "review_reports"

    report_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True), primary_key=True
    )
    document_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey(
            "documents.document_id",
            name="fk_review_reports_document_id_documents",
            ondelete="CASCADE",
        ),
        nullable=False,
    )
    findings: Mapped[Any] = mapped_column(JSONB, nullable=False)
    audited_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    request_id: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True), nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("report_id", name="pk_review_reports"),
        UniqueConstraint("request_id", name="uq_review_reports_request_id"),
        ForeignKeyConstraint(
            ("request_id", "document_id"), ("review_requests.request_id", "review_requests.document_id"),
            name="fk_review_reports_request_document", ondelete="CASCADE",
        ),
        Index(
            "ix_review_reports_document_id_audited_at", "document_id", audited_at.desc()
        ),
    )

    document: Mapped[DocumentModel] = relationship(
        "DocumentModel", back_populates="review_reports", cascade="save-update, merge"
    )
