"""Entrada tipada por bloque y lectura tolerante de filas históricas."""

from typing import Annotated, Literal
from urllib.parse import unquote, urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints, field_validator, model_validator

from app.domain.blocks import BlockType, has_active_markdown


SingleLine = Annotated[str, StringConstraints(pattern=r"^[^\r\n\x00]*$")]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class HeadingPayload(_StrictModel):
    text: SingleLine
    level: Annotated[int, Field(strict=True, ge=1, le=6)]

    @field_validator("text")
    @classmethod
    def nonblank_heading(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Un encabezado requiere texto.")
        return value


class ParagraphPayload(_StrictModel):
    text: SingleLine

    @field_validator("text")
    @classmethod
    def inline_markdown(cls, value: str) -> str:
        if not value.strip() or has_active_markdown(value):
            raise ValueError("El párrafo solo admite texto y Markdown en línea seguro.")
        return value


class CodePayload(_StrictModel):
    code: Annotated[str, StringConstraints(pattern=r"^[^\x00]*$")]
    language: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_+.-]{0,39}$")] | None = None


class ImagePayload(_StrictModel):
    url: Annotated[str, StringConstraints(min_length=1, max_length=2048)]
    alt: SingleLine
    caption: SingleLine | None = None
    decorative: Annotated[bool, Field(strict=True)] = False

    @field_validator("url")
    @classmethod
    def allowed_image_url(cls, value: str) -> str:
        if any(char.isspace() or char in '\\<>"\x00' for char in value):
            raise ValueError("URL de imagen inválida.")
        parts = urlsplit(value)
        if parts.scheme in {"http", "https"} and parts.hostname and not (parts.username or parts.password):
            return value
        if not (parts.scheme or parts.netloc or parts.query or parts.fragment) and value.startswith("images/"):
            segments = unquote(value).split("/")
            if all(segment not in {"", ".", ".."} and "\\" not in segment and "\x00" not in segment for segment in segments):
                return value
        raise ValueError("Usa una URL HTTP(S) o un recurso permitido bajo images/.")

    @model_validator(mode="after")
    def validate_alt(self) -> "ImagePayload":
        if self.decorative != (self.alt == "") or (self.alt and not self.alt.strip()):
            raise ValueError("alt debe estar vacío solo para imágenes decorativas.")
        return self


class MarkdownLegacyPayload(_StrictModel):
    markdown: Annotated[str, StringConstraints(pattern=r"^[^\x00]*$")]


class BlockStyle(_StrictModel):
    alignment: Literal["left", "center", "right"] | None = None
    padding_top: Annotated[int, Field(strict=True, ge=0, le=96)] | None = None


class _CanvasBlockWrite(_StrictModel):
    block_id: UUID | None = None
    order_index: Annotated[int, Field(strict=True, ge=1, le=2147483647)]
    style_config: BlockStyle | None = None


class HeadingBlock(_CanvasBlockWrite):
    block_type: Literal[BlockType.HEADING]
    content_payload: HeadingPayload


class ParagraphBlock(_CanvasBlockWrite):
    block_type: Literal[BlockType.PARAGRAPH]
    content_payload: ParagraphPayload


class CodeBlock(_CanvasBlockWrite):
    block_type: Literal[BlockType.CODE]
    content_payload: CodePayload


class ImageBlock(_CanvasBlockWrite):
    block_type: Literal[BlockType.IMAGE]
    content_payload: ImagePayload


class MarkdownLegacyBlock(_CanvasBlockWrite):
    block_type: Literal[BlockType.MARKDOWN_LEGACY]
    content_payload: MarkdownLegacyPayload


CanvasBlockInput = Annotated[
    HeadingBlock | ParagraphBlock | CodeBlock | ImageBlock | MarkdownLegacyBlock,
    Field(discriminator="block_type"),
]


def validate_canvas_order(blocks: list[CanvasBlockInput]) -> list[CanvasBlockInput]:
    if [block.order_index for block in blocks] != list(range(1, len(blocks) + 1)):
        raise ValueError("order_index debe coincidir con las posiciones consecutivas del lienzo desde 1.")
    ids = [block.block_id for block in blocks if block.block_id is not None]
    if len(ids) != len(set(ids)):
        raise ValueError("block_id no puede repetirse en el mismo lienzo.")
    if len(blocks) > 1 and any(isinstance(block, MarkdownLegacyBlock) for block in blocks):
        raise ValueError("MARKDOWN_LEGACY representa el documento completo y requiere un lienzo de un solo bloque.")
    return blocks


class CanvasBlockResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    block_id: UUID
    block_type: str
    order_index: int
    content_payload: JsonValue
    style_config: JsonValue = None
