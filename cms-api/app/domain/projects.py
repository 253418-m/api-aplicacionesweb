"""Catálogo de proyectos administrados por el CMS."""

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType

from app.domain.enums import DocumentContentType


class SiteKey(str, Enum):
    PERSONAL_LANDING = "personal-landing"
    PERSONAL_BLOG = "personal-blog"
    CMS_PRODUCT = "cms-product"


@dataclass(frozen=True)
class Project:
    name: str
    allowed_content_types: tuple[DocumentContentType, ...]
    proposed_public_path: str


PROJECTS = MappingProxyType({
    SiteKey.PERSONAL_LANDING: Project("Landing profesional", (DocumentContentType.LANDING,), "/"),
    SiteKey.PERSONAL_BLOG: Project("Blog personal", (DocumentContentType.POST,), "/posts/"),
    SiteKey.CMS_PRODUCT: Project("Landing del producto CMS", (DocumentContentType.LANDING,), "/cms/"),
})
