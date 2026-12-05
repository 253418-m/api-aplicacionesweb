"""Contratos del dictamen y recibos de revisión."""

from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID

from pydantic import UUID7, AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.domain.enums import DocumentStatus


VersionHash = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
FindingText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000,
                                               pattern=r"^[^\x00]*$")]
FindingLabel = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80,
                                                pattern=r"^[^\x00]*$")]
LineNumber = Annotated[int, Field(strict=True, ge=1)]


class LineFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    line: LineNumber
    issue: FindingText


class StructuredFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: FindingLabel
    severity: FindingLabel
    message: FindingText
    block_id: UUID | None = None
    line: LineNumber | None = None


class ReviewReportSchema(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    report_id: UUID7
    findings: Annotated[list[LineFinding | StructuredFinding], Field(max_length=500)]
    audited_at: AwareDatetime

    @field_validator("audited_at", mode="before")
    @classmethod
    def audited_as_timestamp(cls, value: object) -> object:
        if isinstance(value, datetime) or (isinstance(value, str) and "T" in value):
            return value
        raise ValueError("audited_at debe ser un timestamp ISO 8601 con zona horaria.")

    @field_validator("audited_at")
    @classmethod
    def audited_in_utc(cls, value: datetime) -> datetime:
        return value.astimezone(timezone.utc)


class SubmitReviewResponse(BaseModel):
    document_id: UUID
    status: Literal[DocumentStatus.EN_REVISION]
    request_id: UUID7
    editorial_version: VersionHash
    latest_review: ReviewReportSchema | None = None


class ReviewReportResponse(BaseModel):
    document_id: UUID
    status: Literal[DocumentStatus.EN_REVISION]
    report_id: UUID7
    updated_at: AwareDatetime

    @field_validator("updated_at")
    @classmethod
    def updated_in_utc(cls, value: datetime) -> datetime:
        return value.astimezone(timezone.utc)
