"""Encargos de revisión y recibos HTTP persistentes de sus dos operaciones."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PostgreSQLUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base


class ReviewRequestModel(Base):
    __tablename__ = "review_requests"
    __table_args__ = (
        UniqueConstraint("request_id", "document_id", name="uq_review_requests_request_document"),
        Index("ix_review_requests_document_id", "document_id"),
        Index("uq_review_requests_active_document", "document_id", unique=True,
              postgresql_where=text("invalidated_at IS NULL")),
        Index("ix_review_requests_dispatch_due", text("coalesce(next_attempt_at, requested_at)"), "request_id",
              postgresql_where=text("dispatch_status = 'pending' AND "
                                    "(completed_at IS NULL OR pending_report IS NOT NULL OR analysis_attempts > 0)")),
        CheckConstraint("dispatch_status IN ('pending', 'delivered', 'failed', 'cancelled', 'obsolete')",
                        name="dispatch_status"),
        CheckConstraint("(lease_token IS NULL) = (lease_until IS NULL)", name="dispatch_lease"),
        CheckConstraint("(pending_report IS NULL) = (callback_key IS NULL)", name="dispatch_report"),
        CheckConstraint("analysis_attempts >= 0 AND delivery_attempts >= 0", name="dispatch_attempts"),
    )

    request_id: Mapped[UUID] = mapped_column(PostgreSQLUUID(as_uuid=True), primary_key=True)
    document_id: Mapped[UUID] = mapped_column(
        PostgreSQLUUID(as_uuid=True), ForeignKey("documents.document_id", ondelete="CASCADE"), nullable=False,
    )
    editorial_version: Mapped[str] = mapped_column(String(64), nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dispatch_status: Mapped[str] = mapped_column(String(16), server_default="pending")
    analysis_attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    delivery_attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[UUID | None] = mapped_column(PostgreSQLUUID(as_uuid=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    pending_report: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    callback_key: Mapped[str | None] = mapped_column(String(128))
    dispatch_error: Mapped[str | None] = mapped_column(String(80))


class ReviewIdempotencyModel(Base):
    __tablename__ = "review_idempotency"

    # La huella del ámbito contiene actor, operación, documento y clave.
    scope_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    response: Mapped[dict] = mapped_column(JSONB, nullable=False)
