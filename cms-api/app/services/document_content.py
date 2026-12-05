"""Sincronización del lienzo con la proyección Markdown compatible."""

import re
from uuid import UUID

from pydantic import TypeAdapter
from uuid6 import uuid7

from app.core.exceptions import BusinessRuleViolation, DomainConflict
from app.domain.blocks import BlockType, QUARTO_SHORTCODE, has_active_markdown
from app.domain.enums import DocumentContentType
from app.infrastructure.database.models.canvas_block import CanvasBlockModel
from app.schemas.canvas_block import (
    CanvasBlockInput,
    CodeBlock,
    HeadingBlock,
    ImageBlock,
    MarkdownLegacyBlock,
    ParagraphBlock,
    validate_canvas_order,
)
from app.services.media import MEDIA_PREFIX


_READ_BLOCKS = TypeAdapter(list[CanvasBlockInput])
_BLOCK_MARKUP = re.compile(r"^(?: {4}|\t|\s*(?:[#>]|[-+*]\s|\d+[.)]\s|[-=_*~]{3,}|\x60{3,}|:::+))")
_ESCAPE_LITERAL = re.compile(r"([\\\x60*_{}\[\]()#+.!|<>~&$^])")


def _project_markdown(blocks: list[CanvasBlockInput], content_type: str) -> str | None:
    parts = []
    for block in blocks:
        if block.style_config is not None and block.style_config.model_dump(exclude_none=True):
            return None
        if isinstance(block, MarkdownLegacyBlock):
            return block.content_payload.markdown
        if isinstance(block, HeadingBlock):
            payload = block.content_payload
            parts.append("#" * payload.level + " " + _ESCAPE_LITERAL.sub(r"\\\1", payload.text))
        elif isinstance(block, ParagraphBlock):
            paragraph = block.content_payload.text
            if _BLOCK_MARKUP.match(paragraph):
                return None
            parts.append(paragraph)
        elif isinstance(block, CodeBlock):
            payload = block.content_payload
            if QUARTO_SHORTCODE.search(payload.code):
                return None
            length = max((len(marker) + 1 for marker in re.findall(r"\x60+", payload.code)), default=3)
            fence = chr(96) * max(3, length)
            parts.append(f"{fence}{payload.language or ''}\n{payload.code}\n{fence}")
        elif isinstance(block, ImageBlock):
            payload = block.content_payload
            managed = payload.url.startswith(MEDIA_PREFIX)
            if not managed and (payload.decorative or payload.caption not in (None, payload.alt)):
                return None
            url = payload.url
            if url.startswith("images/") and content_type == DocumentContentType.POST:
                url = "../../" + url
            alt = _ESCAPE_LITERAL.sub(r"\\\1", payload.alt)
            parts.append(f"![{alt}](<{url}>)")
            if managed and payload.caption:
                caption = _ESCAPE_LITERAL.sub(r"\\\1", payload.caption)
                parts.append(f"*{caption}*")
    return "\n\n".join(parts)


def _read_blocks(rows: list[CanvasBlockModel]) -> list[CanvasBlockInput] | None:
    try:
        blocks = _READ_BLOCKS.validate_python(rows, from_attributes=True)
        return validate_canvas_order(blocks)
    except ValueError:
        return None


def prepare_canvas(
    rows: list[CanvasBlockModel], content_type: str, existing_content: str,
    content: str | None, blocks: list[CanvasBlockInput] | None,
) -> tuple[str, list[CanvasBlockModel] | None]:
    if blocks is not None:
        current_ids = {row.block_id for row in rows}
        if any(block.block_id is not None and block.block_id not in current_ids for block in blocks):
            raise BusinessRuleViolation("block_id no pertenece al lienzo de este Document.")
        return _project_markdown(blocks, content_type) or "", [
            CanvasBlockModel(
                block_id=block.block_id or uuid7(),
                block_type=block.block_type.value,
                order_index=block.order_index,
                content_payload=block.content_payload.model_dump(mode="json", exclude_unset=True),
                style_config=block.style_config.model_dump(exclude_none=True) if block.style_config else None,
            )
            for block in blocks
        ]

    stored = _read_blocks(rows)
    legacy = stored[0] if stored and isinstance(stored[0], MarkdownLegacyBlock) else None
    editable_markdown = not rows or (
        legacy is not None and not rows[0].style_config and legacy.content_payload.markdown == existing_content
    )
    if not editable_markdown:
        projection = _project_markdown(stored, content_type) if stored else None
        if projection is not None and projection == content == existing_content:
            return existing_content, None
        raise DomainConflict("El lienzo requiere una edición con canvas_blocks.")

    assert content is not None  # El esquema exige una única representación no nula.
    if not content:
        return content, []
    legacy_id = legacy.block_id if legacy else None
    return content, [CanvasBlockModel(
        block_id=legacy_id or uuid7(), block_type=BlockType.MARKDOWN_LEGACY.value,
        order_index=1, content_payload={"markdown": content}, style_config=None,
    )]


def markdown_for_publication(rows: list[CanvasBlockModel], content_type: str, content: str) -> str:
    if rows:
        blocks = _read_blocks(rows)
        if blocks and any(isinstance(block, CodeBlock) and not block.content_payload.code.strip() for block in blocks):
            raise BusinessRuleViolation("Completa o retira los bloques de código vacíos antes de publicar.")
        projection = _project_markdown(blocks, content_type) if blocks else None
        if projection is None:
            raise BusinessRuleViolation("El lienzo contiene bloques o estilos que Quarto aún no puede publicar.")
        if projection != content:
            raise DomainConflict("El lienzo y el Markdown histórico difieren. Revisa el contenido antes de publicar.")
        if not isinstance(blocks[0], MarkdownLegacyBlock):
            return projection
    if content_type == DocumentContentType.POST and has_active_markdown(content):
        raise BusinessRuleViolation("El Markdown contiene directivas activas o HTML no admitido para publicar.")
    return content
