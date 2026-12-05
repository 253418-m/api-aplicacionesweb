"""Documento persistente, sin ejecutar las reglas editoriales del dominio."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.domain.enums import DocumentStatus
from app.domain.projects import PROJECTS
from app.infrastructure.database.base import Base

if TYPE_CHECKING:
    from app.infrastructure.database.models.canvas_block import CanvasBlockModel
    from app.infrastructure.database.models.review_report import ReviewReportModel
    from app.infrastructure.database.models.template import TemplateModel


class DocumentModel(Base):
    """Texto editorial simplificado; las relaciones históricas se conservan."""

    __tablename__ = "documents"
    __table_args__ = (
        PrimaryKeyConstraint("document_id", name="pk_documents"),
        UniqueConstraint("slug", name="uq_documents_slug"),
        CheckConstraint(
            "site_key IS NULL OR " + " OR ".join(
                f"(site_key = '{site_key.value}' AND content_type IN ("
                + ", ".join(f"'{kind.value}'" for kind in project.allowed_content_types)
                + "))"
                for site_key, project in PROJECTS.items()
            ),
            name="site_key_content_type",
        ),
        Index("ix_documents_template_id", "template_id"),
        Index("ix_documents_status", "status"),
        Index("ix_documents_site_key", "site_key"),
    )

    document_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True), primary_key=True
    )
    slug: Mapped[str] = mapped_column(String, nullable=False)
    title: Mapped[str] = mapped_column(String, nullable=False)
    # POST/LANDING se validan en la aplicación, sin alterar la columna histórica.
    content_type: Mapped[str] = mapped_column(String, nullable=False)
    site_key: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(
        Enum(
            *(status.value for status in DocumentStatus),
            name="document_status",
            native_enum=False,
            create_constraint=True,
            validate_strings=True,
        ),
        nullable=False,
    )
    template_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True),
        ForeignKey(
            "templates.template_id",
            name="fk_documents_template_id_templates",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )
    frozen_template: Mapped[Any | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    metadata_values: Mapped[Any | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    cover: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    historical_source_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    featured_article_ids: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    project_details: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    featured_project_ids: Mapped[list[str] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    template: Mapped[TemplateModel] = relationship(
        "TemplateModel", back_populates="documents", cascade="save-update, merge"
    )
    canvas_blocks: Mapped[list[CanvasBlockModel]] = relationship(
        "CanvasBlockModel",
        back_populates="document",
        order_by="CanvasBlockModel.order_index",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    review_reports: Mapped[list[ReviewReportModel]] = relationship(
        "ReviewReportModel",
        back_populates="document",
        order_by="ReviewReportModel.audited_at.desc()",
        cascade="save-update, merge",
        passive_deletes="all",
    )
