"""Recursos inmutables y vínculos editoriales retenidos para el historial."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Integer, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.infrastructure.database.base import Base


class MediaAsset(Base):
    __tablename__ = "media_assets"
    __table_args__ = (CheckConstraint("width > 0 AND height > 0 AND size > 0", name="media_positive_size"),)

    media_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    site_key: Mapped[str] = mapped_column(String(32), index=True)
    name: Mapped[str] = mapped_column(String(180))
    sha256: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(BigInteger)
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class MediaReference(Base):
    __tablename__ = "media_references"

    media_id: Mapped[UUID] = mapped_column(ForeignKey("media_assets.media_id", ondelete="RESTRICT"), primary_key=True)
    document_id: Mapped[UUID] = mapped_column(ForeignKey("documents.document_id", ondelete="RESTRICT"), primary_key=True)
