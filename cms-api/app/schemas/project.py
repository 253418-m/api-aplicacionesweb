"""Representación de solo lectura del catálogo de proyectos."""

from pydantic import BaseModel

from app.domain.enums import DocumentContentType
from app.domain.projects import SiteKey


class ProjectResponse(BaseModel):
    site_key: SiteKey
    name: str
    allowed_content_types: tuple[DocumentContentType, ...]
    proposed_public_path: str


class ProjectListResponse(BaseModel):
    items: list[ProjectResponse]
