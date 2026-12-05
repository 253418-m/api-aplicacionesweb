"""Contrato privado del generador. Compatible con la raíz Quarto compartida."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, HttpUrl, JsonValue, StringConstraints, model_validator


SiteKey = Literal["personal-blog", "personal-landing", "cms-product"]
LANDING_ROUTES = {
    "personal-landing": ("inicio", "/", "professional-v1"),
    "cms-product": ("producto", "/cms/", "product-v1"),
}
Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
MediaPath = Annotated[str, StringConstraints(pattern=r"^images/media/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.webp$")]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=120)]
Text = Annotated[str, StringConstraints(min_length=1, max_length=120_000, pattern=r"^[^\x00]*$")]
SingleLine = Annotated[str, StringConstraints(max_length=1000, pattern=r"^[^\x00\r\n]*$")]
State = Literal["QUEUED", "RUNNING", "SUCCEEDED", "FAILED"]


class GeneratorError(Exception):
    def __init__(self, code: str, message: str, *, status: int = 422, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.retryable = retryable


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class MetadataField(Contract):
    field_key: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    expected_type: Literal["STRING", "INTEGER", "BOOLEAN", "DATE"]
    is_required: Annotated[bool, Field(strict=True)]


class FrozenTemplate(Contract):
    layout_structure: dict[str, JsonValue]
    metadata_contract: Annotated[list[MetadataField], Field(max_length=128)]
    allow_published_edit: Annotated[bool, Field(strict=True)]

    @model_validator(mode="after")
    def unique_keys(self):
        if len({field.field_key for field in self.metadata_contract}) != len(self.metadata_contract):
            raise ValueError("Campo de metadatos duplicado.")
        return self


class Heading(Contract):
    text: SingleLine
    level: Annotated[int, Field(strict=True, ge=1, le=6)]


class Paragraph(Contract):
    text: Text


class Code(Contract):
    # El Core ya autorizó versiones históricas con bloques de código vacíos.
    code: Annotated[str, StringConstraints(max_length=120_000, pattern=r"^[^\x00]*$")]
    language: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_+.-]{0,39}$")] | None = None


class Image(Contract):
    url: Annotated[str, StringConstraints(min_length=1, max_length=512)]
    alt: SingleLine
    caption: SingleLine | None = None
    decorative: Annotated[bool, Field(strict=True)] = False

    @model_validator(mode="after")
    def meaningful_alt(self):
        if self.decorative != (not self.alt.strip()) or (self.decorative and self.alt):
            raise ValueError("El texto alternativo no coincide con el uso decorativo.")
        return self


class Markdown(Contract):
    markdown: Text


class BlockStyle(Contract):
    alignment: Literal["left", "center", "right"] | None = None
    padding_top: Annotated[int, Field(strict=True, ge=0, le=96)] | None = None


class Block(Contract):
    block_id: UUID
    order_index: Annotated[int, Field(strict=True, ge=0)]
    style_config: BlockStyle | None = None


class HeadingBlock(Block):
    block_type: Literal["HEADING"]
    content_payload: Heading


class ParagraphBlock(Block):
    block_type: Literal["PARAGRAPH"]
    content_payload: Paragraph


class CodeBlock(Block):
    block_type: Literal["CODE"]
    content_payload: Code


class ImageBlock(Block):
    block_type: Literal["IMAGE"]
    content_payload: Image


class MarkdownBlock(Block):
    block_type: Literal["MARKDOWN_LEGACY"]
    content_payload: Markdown


CanvasBlock = Annotated[HeadingBlock | ParagraphBlock | CodeBlock | ImageBlock | MarkdownBlock,
                        Field(discriminator="block_type")]


class Target(Contract):
    document_id: UUID
    canonical_path: Annotated[str, StringConstraints(pattern=r"^(?:/|/cms/|/(?:posts|proyectos)/[a-z0-9]+(?:-[a-z0-9]+)*/)$",
                                                    max_length=132)]


class Media(Contract):
    path: MediaPath
    sha256: Digest
    size: Annotated[int, Field(strict=True, ge=1, le=10 * 1024 * 1024)]


class Cover(Contract):
    media_id: UUID
    alt: SingleLine
    caption: SingleLine | None = None

    @property
    def path(self) -> str:
        return f"images/media/{self.media_id}.webp"


class ProjectDetails(Contract):
    description: Annotated[str, StringConstraints(min_length=1, max_length=350, pattern=r"^[^\x00\r\n]+$")]
    technologies: Annotated[list[Annotated[str, StringConstraints(min_length=1, max_length=70)]], Field(min_length=1, max_length=20)]
    objective: Annotated[Text, Field(max_length=4000)]
    problem: Annotated[Text, Field(max_length=4000)]
    solution: Annotated[Text, Field(max_length=4000)]
    results: Annotated[Text, Field(max_length=4000)]
    github: HttpUrl | None = None
    demo: HttpUrl | None = None

    @model_validator(mode="after")
    def safe_links(self):
        if any(url and (url.scheme != "https" or url.username or url.password) for url in (self.github, self.demo)):
            raise ValueError("Los enlaces de proyecto deben usar HTTPS.")
        if self.github and self.github.host != "github.com":
            raise ValueError("El repositorio debe pertenecer a GitHub.")
        return self


class Document(Target):
    editorial_version: Digest
    site_key: SiteKey = "personal-blog"
    content_type: Literal["POST", "LANDING"] = "POST"
    title: SingleLine
    slug: Slug
    published_at: AwareDatetime
    frozen_template: FrozenTemplate
    metadata_values: dict[str, JsonValue]
    canvas_blocks: Annotated[list[CanvasBlock], Field(min_length=1, max_length=500)]
    engine: Literal["quarto"] = "quarto"
    media: Annotated[list[Media], Field(max_length=501)] = Field(default_factory=list)
    cover: Cover | None = None
    featured_article_ids: Annotated[list[UUID], Field(max_length=3)] | None = None
    featured_project_ids: Annotated[list[UUID], Field(max_length=3)] | None = None
    project_details: ProjectDetails | None = None

    @model_validator(mode="after")
    def validate_document(self):
        landing = LANDING_ROUTES.get(self.site_key)
        if landing is None:
            section = "proyectos" if self.project_details is not None else "posts"
            valid = self.content_type == "POST" and self.canonical_path == f"/{section}/{self.slug}/"
        else:
            valid = self.project_details is None and self.content_type == "LANDING" and (
                self.slug, self.canonical_path, self.frozen_template.layout_structure.get("public_layout"),
            ) == landing
        if not self.title.strip() or not valid:
            raise ValueError("Título o ruta canónica inválida.")
        for selection in (self.featured_article_ids, self.featured_project_ids):
            if selection is not None and (self.site_key != "personal-landing" or len(set(selection)) != len(selection)):
                raise ValueError("Los destacados requieren referencias únicas en la landing profesional.")
        if self.project_details is not None and (self.cover is None or self.slug in {"puravida", "index"}):
            raise ValueError("El proyecto requiere portada y una ruta disponible.")
        positions = [block.order_index for block in self.canvas_blocks]
        if positions != sorted(set(positions)) or len({block.block_id for block in self.canvas_blocks}) != len(positions):
            raise ValueError("El lienzo exige orden e identificadores únicos.")
        if 0 in positions and not (len(positions) == 1 and isinstance(self.canvas_blocks[0], MarkdownBlock)):
            raise ValueError("La posición cero se conserva solo para Markdown heredado aislado.")
        if len(positions) > 1 and any(isinstance(block, MarkdownBlock) for block in self.canvas_blocks):
            raise ValueError("Markdown heredado representa un lienzo completo.")
        expected = {block.content_payload.url for block in self.canvas_blocks
                    if isinstance(block, ImageBlock) and block.content_payload.url.startswith("images/media/")}
        if self.cover is not None:
            if self.content_type != "POST" or not self.cover.alt.strip():
                raise ValueError("La portada requiere un artículo y texto alternativo.")
            expected.add(self.cover.path)
        if len(self.media) != len(expected) or {asset.path for asset in self.media} != expected:
            raise ValueError("El inventario multimedia no coincide con las referencias del documento.")
        return self


class InputManifest(Contract):
    source_revision: Digest
    documents: Annotated[list[Document], Field(max_length=500)]
    adopted_slugs: Annotated[list[Slug], Field(max_length=500)] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_documents(self):
        if any(len({getattr(doc, key) for doc in self.documents}) != len(self.documents)
               for key in ("document_id", "canonical_path")):
            raise ValueError("El manifiesto contiene documentos o rutas duplicadas.")
        if len(set(self.adopted_slugs)) != len(self.adopted_slugs):
            raise ValueError("El manifiesto contiene slugs adoptados duplicados.")
        return self


class BuildRequest(Contract):
    operation_id: UUID
    site_key: SiteKey
    deployment_key: Literal["shared-quarto"]
    manifest_revision: Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
    action: Literal["publish", "withdraw", "rebuild"]
    target: Target | None = None
    manifest: InputManifest

    @model_validator(mode="after")
    def validate_action(self):
        if self.action == "rebuild":
            if self.target is not None:
                raise ValueError("La reconstrucción usa el manifiesto completo sin objetivo puntual.")
            return self
        if self.target is None:
            raise ValueError("La publicación y el retiro requieren identificar el objetivo.")
        landing = LANDING_ROUTES.get(self.site_key)
        if (landing is None and not self.target.canonical_path.startswith(("/posts/", "/proyectos/"))) or (
            landing is not None and self.target.canonical_path != landing[1]
        ):
            raise ValueError("El objetivo no corresponde al proyecto.")
        matches = [doc for doc in self.manifest.documents if doc.document_id == self.target.document_id
                   or doc.canonical_path == self.target.canonical_path]
        if self.action == "publish" and (len(matches) != 1 or matches[0].site_key != self.site_key or
                (matches[0].document_id, matches[0].canonical_path) !=
                (self.target.document_id, self.target.canonical_path)):
            raise ValueError("La publicación debe estar en el manifiesto completo.")
        if self.action == "withdraw" and matches:
            raise ValueError("El retiro debe excluir tanto el documento como su ruta.")
        return self


class Acceptance(Contract):
    build_id: UUID
    operation_id: UUID
    manifest_revision: int
    status: Literal["QUEUED"] = "QUEUED"


class BuildStatus(Contract):
    build_id: UUID
    operation_id: UUID
    site_key: SiteKey
    deployment_key: str
    manifest_revision: int
    source_revision: Digest
    status: State
    attempts: int
    max_attempts: int
    error_code: str | None
    artifact_sha256: Digest | None
    updated_at: datetime


class FileDigest(Contract):
    path: str
    sha256: Digest
    size: int


class ArtifactManifest(Contract):
    build_id: UUID
    source_revision: Digest
    manifest_revision: int
    archive_sha256: Digest
    files: list[FileDigest]
