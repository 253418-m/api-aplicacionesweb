"""Contrato de informes externos y del panel de audiencia."""

from datetime import date
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, Field

from app.domain.projects import SiteKey


Count = Annotated[int, Field(strict=True, ge=0)]
BasisPoints = Annotated[int, Field(strict=True, ge=0, le=10000)]


class AudienceSummary(BaseModel):
    views_total: Count | None
    unique_visitors: Count | None
    avg_dwell_time_sec: Count | None
    bounce_rate_bp: BasisPoints | None
    conversion_rate_bp: BasisPoints | None


class AudienceDay(BaseModel):
    date: date
    views: Count | None


class AudiencePage(BaseModel):
    site_key: SiteKey
    path: str = Field(max_length=200, pattern=r"^/[a-z0-9./-]*$")
    document_id: UUID | None
    views: Count


class AudienceProject(BaseModel):
    site_key: SiteKey
    views_total: Count | None
    avg_dwell_time_sec: Count | None


class AudienceReport(BaseModel):
    metric_reference_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    summary: AudienceSummary
    daily: list[AudienceDay] = Field(max_length=90)
    top: list[AudiencePage] = Field(max_length=10)
    projects: list[AudienceProject] = Field(default_factory=list, max_length=3)


class DocumentMetrics(BaseModel):
    document_id: UUID
    metric_reference_id: str
    views_total: Count
    unique_visitors: Count
    avg_dwell_time_sec: Count
    bounce_rate_bp: BasisPoints
    conversion_rate_bp: BasisPoints
    ad_impressions: Count
    post_lifecycle_stage: str
