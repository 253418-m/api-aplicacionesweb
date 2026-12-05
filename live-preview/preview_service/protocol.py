"""Valida el contrato de mensajes y los límites editoriales de la sesión."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Wire(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Block(Wire):
    block_id: str | None = None
    block_type: Literal["HEADING", "PARAGRAPH", "IMAGE", "CODE", "MARKDOWN_LEGACY"]
    order_index: Annotated[int, Field(ge=1, le=500)]
    content_payload: dict
    style_config: dict | None = None

    @model_validator(mode="after")
    def validate_payload(self):
        if self.block_id is not None:
            UUID(self.block_id)
        fields = {
            "HEADING": ({"text", "level"}, set()),
            "PARAGRAPH": ({"text"}, set()),
            "IMAGE": ({"url", "alt"}, {"caption", "decorative"}),
            "CODE": ({"code"}, {"language"}),
            "MARKDOWN_LEGACY": ({"markdown"}, set()),
        }
        required, optional = fields[self.block_type]
        data = self.content_payload
        if not required <= data.keys() <= required | optional:
            raise ValueError("payload")
        for key, value in data.items():
            if key == "level":
                valid = type(value) is int and 1 <= value <= 6
            elif key == "decorative":
                valid = type(value) is bool
            else:
                valid = isinstance(value, str) or (key in optional and value is None)
            if not valid:
                raise ValueError("payload")
        if self.style_config is not None:
            style = self.style_config
            if (style.keys() - {"alignment", "padding_top"}
                    or style.get("alignment") not in (None, "left", "center", "right")
                    or (style.get("padding_top") is not None and
                        (type(style["padding_top"]) is not int or not 0 <= style["padding_top"] <= 96))):
                raise ValueError("style")
        return self


class Authorize(Wire):
    type: Literal["authorize"]
    ticket: Annotated[str, Field(min_length=1, max_length=4096)]


class Cover(Wire):
    media_id: str
    alt: Annotated[str, Field(min_length=1, max_length=1000)]
    caption: Annotated[str, Field(max_length=1000)] | None = None

    @model_validator(mode="after")
    def canonical_id(self):
        if str(UUID(self.media_id)) != self.media_id:
            raise ValueError("media_id")
        return self


class Change(Wire):
    type: Literal["sync", "delta"]
    session_id: str
    seq: Annotated[int, Field(ge=1, le=1000000)]
    title: Annotated[str, Field(max_length=1000)] | None = None
    delta_canvas_blocks: Annotated[list[Block], Field(max_length=500)] | None = None
    delta_metadata_values: Annotated[dict[str, str | bool | int | None], Field(max_length=128)] | None = None
    layout: Literal["professional-v1", "product-v1"] | None = None
    cover: Cover | None = None

    @model_validator(mode="after")
    def validate_blocks(self):
        blocks = self.delta_canvas_blocks
        if blocks is not None:
            ids = [block.block_id for block in blocks if block.block_id]
            if ([block.order_index for block in blocks] != list(range(1, len(blocks) + 1))
                    or len(ids) != len(set(ids))
                    or (len(blocks) > 1 and any(b.block_type == "MARKDOWN_LEGACY" for b in blocks))):
                raise ValueError("blocks")
        if self.type == "sync" and (blocks is None or self.delta_metadata_values is None or self.title is None):
            raise ValueError("sync")
        return self
