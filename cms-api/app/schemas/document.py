"""Requests y respuestas del Document simplificado; sin renderizar contenido."""

from datetime import datetime, timezone
from typing import Annotated, Literal
from uuid import UUID
from urllib.parse import urlsplit

from pydantic import UUID7, AwareDatetime, BaseModel, ConfigDict, Field, JsonValue, StrictBool, StringConstraints, ValidationError, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

from app.domain.enums import DocumentContentType, DocumentStatus
from app.domain.projects import SiteKey
from app.schemas.canvas_block import CanvasBlockInput, CanvasBlockResponse, validate_canvas_order
from app.schemas.review import ReviewReportSchema
from app.schemas.template import MetadataContractItem


class PostCover(BaseModel):
    model_config = ConfigDict(extra="forbid")

    media_id: UUID
    alt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000, pattern=r"^[^\x00\r\n]*$")]
    caption: Annotated[str, StringConstraints(max_length=1000, pattern=r"^[^\x00\r\n]*$")] | None = None


FeaturedArticles = Annotated[list[UUID], Field(max_length=3)]
ProjectText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000, pattern=r"^[^\x00]*$")]


class ProjectDetails(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=350, pattern=r"^[^\x00\r\n]*$")] = ""
    technologies: Annotated[list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=70,
                                                                    pattern=r"^[^\x00\r\n]*$")]], Field(max_length=20)] = Field(default_factory=list)
    objective: ProjectText = ""
    problem: ProjectText = ""
    solution: ProjectText = ""
    results: ProjectText = ""
    github: Annotated[str, Field(max_length=512)] | None = None
    demo: Annotated[str, Field(max_length=512)] | None = None

    @field_validator("github", "demo")
    @classmethod
    def public_url(cls, value, info):
        if value is None:
            return None
        url = urlsplit(value)
        if (url.scheme != "https" or not url.hostname or url.username or url.password
                or any(char.isspace() or char in '<>\\' for char in value)
                or (info.field_name == "github" and (
                    url.hostname != "github.com" or len(url.path.strip("/").split("/")) != 2
                ))):
            raise ValueError("Se requiere una URL pública HTTPS válida.")
        return value


class DocumentUpdateRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False,
        json_schema_extra={"oneOf": [{"required": ["content"]}, {"required": ["canvas_blocks"]}]},
    )

    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    slug: Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]
    template_id: UUID
    metadata_values: dict[str, JsonValue]
    content: Annotated[str, StringConstraints(pattern=r"^[^\x00]*$")] | SkipJsonSchema[None] = None
    canvas_blocks: Annotated[list[CanvasBlockInput], Field(min_length=1)] | SkipJsonSchema[None] = None
    site_key: SiteKey | SkipJsonSchema[None] = None
    cover: PostCover | None = None
    featured_article_ids: FeaturedArticles | None = None
    featured_project_ids: FeaturedArticles | None = None
    project_details: ProjectDetails | None = None

    @field_validator("featured_article_ids", "featured_project_ids")
    @classmethod
    def unique_featured_articles(cls, value):
        if value is not None and len(set(value)) != len(value):
            raise ValueError("Cada documento destacado debe aparecer una sola vez.")
        return value

    @model_validator(mode="after")
    def one_content_representation(self) -> "DocumentUpdateRequest":
        supplied = self.model_fields_set & {"content", "canvas_blocks"}
        if len(supplied) != 1 or (self.content is None and self.canvas_blocks is None):
            raise ValueError("Envía exclusivamente content o canvas_blocks, con un valor no nulo.")
        if self.canvas_blocks is not None:
            validate_canvas_order(self.canvas_blocks)
        return self

    @field_validator("site_key")
    @classmethod
    def explicit_site_key_must_be_known(cls, value: SiteKey | None) -> SiteKey:
        if value is None:
            raise ValueError("site_key puede omitirse, pero no puede ser nulo.")
        return value


class DocumentCreateRequest(DocumentUpdateRequest):
    content_type: DocumentContentType


class DocumentPublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    override_review_warnings: StrictBool = False
    review_report_id: UUID7 | None = None
    pending_review_request_id: UUID7 | None = None


class FrozenTemplate(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)

    layout_structure: dict[str, JsonValue]
    metadata_contract: list[MetadataContractItem]
    allow_published_edit: StrictBool

    @field_validator("metadata_contract")
    @classmethod
    def unique_fields(cls, items: list[MetadataContractItem]) -> list[MetadataContractItem]:
        if len({item.field_key for item in items}) != len(items):
            raise ValueError("El snapshot contiene campos de metadatos duplicados.")
        return items

    @classmethod
    def from_stored(cls, value: object) -> "FrozenTemplate | None":
        if not isinstance(value, dict):
            return None
        try:
            return cls.model_validate(value)
        except ValidationError:
            return None


class DocumentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    document_id: UUID
    title: str
    slug: str
    content_type: DocumentContentType
    status: DocumentStatus
    site_key: SiteKey | None
    template_id: UUID
    metadata_values: dict[str, JsonValue]
    content: str
    created_at: AwareDatetime
    updated_at: AwareDatetime
    published_at: AwareDatetime | None
    project_details: ProjectDetails | None = Field(default=None, exclude_if=lambda value: value is None)

    @field_validator("metadata_values", mode="before")
    @classmethod
    def read_historical_metadata(cls, value: object) -> object:
        return {} if value is None else value

    @field_validator("created_at", "updated_at", "published_at")
    @classmethod
    def utc_timestamp(cls, value: datetime | None) -> datetime | None:
        return value.astimezone(timezone.utc) if value is not None else None


class DocumentListResponse(BaseModel):
    items: list[DocumentResponse]


class FeaturedArticleCandidate(BaseModel):
    document_id: UUID
    title: str
    slug: str


class DocumentSnapshotResponse(DocumentResponse):
    frozen_template: FrozenTemplate | None = None
    latest_review: ReviewReportSchema | None = None

    @field_validator("frozen_template", mode="before")
    @classmethod
    def read_historical_snapshot(cls, value: object) -> FrozenTemplate | None:
        return FrozenTemplate.from_stored(value)


class DocumentDetailResponse(DocumentSnapshotResponse):
    canvas_blocks: list[CanvasBlockResponse]
    pending_review_request_id: UUID7 | None = None
    cover: PostCover | None = Field(default=None, exclude_if=lambda value: value is None)
    historical_source_sha256: str | None = Field(default=None, exclude_if=lambda value: value is None)
    featured_article_ids: FeaturedArticles | None = Field(default=None, exclude_if=lambda value: value is None)
    featured_project_ids: FeaturedArticles | None = Field(default=None, exclude_if=lambda value: value is None)


class DocumentEditResponse(DocumentDetailResponse):
    recompilation_triggered: bool = False


class DocumentPublishResponse(DocumentSnapshotResponse):
    recompilation_triggered: bool = False


class DocumentDeferredEditResponse(DocumentEditResponse):
    operation_id: UUID
    delivery_state: Literal["PENDING"] = "PENDING"


class DocumentDeferredPublishResponse(DocumentPublishResponse):
    operation_id: UUID
    delivery_state: Literal["PENDING"] = "PENDING"


class DocumentArchiveAcceptedResponse(DocumentResponse):
    operation_id: UUID
    delivery_state: Literal["PENDING"] = "PENDING"
