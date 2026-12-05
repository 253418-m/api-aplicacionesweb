"""Encargo basado en la instantánea del Core y dictamen compatible con su callback."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue, UUID7, model_validator


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Fragment(ContractModel):
    block_id: UUID | None
    block_type: Literal["HEADING", "PARAGRAPH", "CODE", "IMAGE", "MARKDOWN_LEGACY"]
    # Las filas históricas pueden conservar la posición cero.
    order_index: Annotated[int, Field(strict=True, ge=0)]
    text: Annotated[str, Field(max_length=120_000)] | None = None
    level: Annotated[int, Field(strict=True, ge=1, le=6)] | None = None
    alt: Annotated[str, Field(max_length=2000)] | None = None
    decorative: Annotated[bool, Field(strict=True)] | None = None

    @model_validator(mode="after")
    def validate_block(self):
        if self.block_id is None and self.block_type != "MARKDOWN_LEGACY":
            raise ValueError("Los bloques estructurados requieren block_id.")
        if self.block_type != "IMAGE" and self.text is None:
            raise ValueError("El fragmento requiere text.")
        if self.block_type != "HEADING" and self.level is not None:
            raise ValueError("level corresponde a HEADING.")
        if self.block_type != "IMAGE" and (self.alt is not None or self.decorative is not None):
            raise ValueError("alt y decorative corresponden a IMAGE.")
        return self


SiteKey = Literal["personal-landing", "personal-blog", "cms-product"]


class Snapshot(ContractModel):
    title: Annotated[str, Field(max_length=1000)]
    slug: Annotated[str, Field(max_length=500)]
    content_type: Literal["POST", "LANDING"]
    site_key: SiteKey | None
    template_id: UUID
    metadata_values: dict[str, JsonValue] | None
    fragments: Annotated[list[Fragment], Field(min_length=1, max_length=500)]

    @model_validator(mode="after")
    def validate_fragments(self):
        ids = [fragment.block_id for fragment in self.fragments]
        positions = {fragment.order_index for fragment in self.fragments}
        if len(set(ids)) != len(ids) or len(positions) != len(ids) or (None in ids and len(ids) != 1):
            raise ValueError("Los fragmentos requieren identidad y orden únicos.")
        if sum(len(f.text or "") + len(f.alt or "") for f in self.fragments) > 120_000:
            raise ValueError("La instantánea supera 120000 caracteres de contenido.")
        return self


class Correlation(ContractModel):
    review_request_id: UUID7
    document_id: UUID
    editorial_version: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class ReviewJob(Correlation):
    language: Literal["es"] = "es"
    snapshot: Snapshot


class Finding(ContractModel):
    code: Annotated[str, Field(min_length=1, max_length=80)]
    severity: Literal["error", "suggestion"]
    message: Annotated[str, Field(min_length=1, max_length=4000)]
    block_id: UUID | None = None
    line: Annotated[int, Field(ge=1)] | None = None


class Report(ContractModel):
    report_id: UUID7
    findings: Annotated[list[Finding], Field(max_length=500)]
    audited_at: AwareDatetime


class AnalysisResponse(Correlation):
    report: Report
