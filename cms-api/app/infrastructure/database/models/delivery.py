"""Encargos y revisiones del destino público compartido."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base


class DeliveryDestination(Base):
    __tablename__ = "delivery_destinations"
    __table_args__ = (
        CheckConstraint("desired_revision >= public_revision AND public_revision >= 0", name="revisions"),
        CheckConstraint("(public_revision = 0) = (public_operation_id IS NULL)", name="public_pointer"),
        CheckConstraint("(binding IS NULL) = (reserved_routes IS NULL) AND "
                        "(binding IS NULL) = (asset_digests IS NULL)", name="binding"),
    )

    deployment_key: Mapped[str] = mapped_column(String(40), primary_key=True)
    desired_revision: Mapped[int] = mapped_column(BigInteger, server_default="0")
    public_revision: Mapped[int] = mapped_column(BigInteger, server_default="0")
    public_operation_id: Mapped[UUID | None]
    binding: Mapped[str | None] = mapped_column(String(64))
    reserved_routes: Mapped[list | None] = mapped_column(JSONB(none_as_null=True))
    asset_digests: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))


class DeliveryOperation(Base):
    __tablename__ = "delivery_operations"
    __table_args__ = (
        UniqueConstraint("deployment_key", "manifest_revision"),
        CheckConstraint("manifest_revision > 0 AND attempts >= 0", name="revision_attempts"),
        CheckConstraint("action IN ('publish', 'withdraw')", name="action"),
        CheckConstraint("delivery_state IN ('PENDING', 'LIVE', 'WITHDRAWN', 'FAILED', 'SUPERSEDED')", name="state"),
        CheckConstraint("(lease_token IS NULL) = (lease_until IS NULL)", name="lease"),
        CheckConstraint("delivery_state = 'PENDING' OR lease_token IS NULL", name="terminal"),
        CheckConstraint("artifact_sha256 IS NULL OR build_id IS NOT NULL", name="artifact"),
        Index("ix_delivery_operations_document_id", "document_id"),
    )

    operation_id: Mapped[UUID] = mapped_column(primary_key=True)
    document_id: Mapped[UUID] = mapped_column(ForeignKey("documents.document_id", ondelete="RESTRICT"))
    deployment_key: Mapped[str] = mapped_column(ForeignKey("delivery_destinations.deployment_key"))
    manifest_revision: Mapped[int] = mapped_column(BigInteger)
    action: Mapped[str] = mapped_column(String(12))
    payload: Mapped[dict] = mapped_column(JSONB)
    delivery_state: Mapped[str] = mapped_column(String(12))
    build_id: Mapped[UUID | None]
    build_state: Mapped[str | None] = mapped_column(String(12))
    artifact_sha256: Mapped[str | None] = mapped_column(String(64))
    attempts: Mapped[int]
    lease_token: Mapped[UUID | None]
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(80))
