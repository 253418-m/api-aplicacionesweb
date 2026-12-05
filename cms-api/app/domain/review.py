"""Huella del contenido editorial y extracción de texto sin renderizar Markdown."""

import hashlib
import json
import re
from uuid import NAMESPACE_URL, uuid5

from app.domain.blocks import BlockType


_TEXT_KEYS = {
    BlockType.HEADING: "text",
    BlockType.PARAGRAPH: "text",
    BlockType.CODE: "code",
    BlockType.MARKDOWN_LEGACY: "markdown",
}
_MARKDOWN_VISUAL = re.compile(
    r"!\[[^\]\r\n]*\](?:\([^\r\n)]*\)|\[[^\]\r\n]*\])?"
    r"|^\s*\[[^\]\r\n]+\]:[^\r\n]*"
    r"|^[ \t]*(?:`{3,}|~{3,}|:{3,})[^\r\n]*"
    r"|^\s*\d+[.)][ \t]+"
    r"|^\s*<[^>\r\n]*>\s*$",
    re.MULTILINE,
)
_FRONT_MATTER = re.compile(r"\A[ \t\r\n]*---[ \t]*\r?\n[\s\S]*?^---[ \t]*(?:\r?\n|\Z)", re.MULTILINE)


def review_hash(value: object) -> str:
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def editorial_data(document) -> dict:
    """Datos de la versión, sin timestamps ni atributos del flujo de trabajo."""
    result = {
        "title": document.title, "slug": document.slug, "content_type": document.content_type,
        "site_key": document.site_key, "template_id": str(document.template_id),
        "metadata_values": document.metadata_values,
        "blocks": [
            {"block_id": str(block.block_id), "block_type": block.block_type, "order_index": block.order_index,
             "content_payload": block.content_payload, "style_config": block.style_config}
            for block in document.canvas_blocks
        ],
        "legacy_content": document.content if not document.canvas_blocks else None,
    }
    if getattr(document, "cover", None) is not None:
        result["cover"] = document.cover
    for field in ("featured_article_ids", "featured_project_ids", "project_details"):
        if (value := getattr(document, field, None)) is not None:
            result[field] = value
    return result


def review_snapshot(editorial: dict) -> dict:
    fragments = []
    for block in editorial["blocks"]:
        payload = block["content_payload"]
        if not isinstance(payload, dict):
            continue
        kind = block["block_type"]
        fragment = {key: block[key] for key in ("block_id", "block_type", "order_index")}
        value = payload.get(_TEXT_KEYS.get(kind))
        if kind == BlockType.IMAGE:
            if isinstance(payload.get("alt"), str):
                fragment["alt"] = payload["alt"]
            if type(payload.get("decorative")) is bool:
                fragment["decorative"] = payload["decorative"]
        elif kind == BlockType.HEADING and isinstance(value, str):
            fragment["text"] = value
            level = payload.get("level")
            if type(level) is int and 1 <= level <= 6:
                fragment["level"] = level
        elif _revisable(value, markdown=kind in {BlockType.MARKDOWN_LEGACY, BlockType.PARAGRAPH}):
            fragment["text"] = value
        else:
            continue
        fragments.append(fragment)
    legacy = editorial["legacy_content"]
    if _revisable(legacy, markdown=True):
        fragments.append({"block_id": None, "block_type": BlockType.MARKDOWN_LEGACY.value,
                          "order_index": 1, "text": legacy})
    if details := editorial.get("project_details"):
        text = "\n\n".join(details[key] for key in ("description", "objective", "problem", "solution", "results")
                           if details[key])
        if text:
            if fragments and fragments[0]["block_id"] is None:
                fragments[0]["text"] = text + "\n\n" + fragments[0]["text"]
            else:
                fragments.append({
                    "block_id": str(uuid5(NAMESPACE_URL, f"project-review:{editorial['slug']}")),
                    "block_type": BlockType.PARAGRAPH.value,
                    "order_index": max((fragment["order_index"] for fragment in fragments), default=0) + 1,
                    "text": text,
                })
    return {**{key: editorial[key] for key in ("title", "slug", "content_type", "site_key", "template_id",
                                              "metadata_values")}, "fragments": fragments}


def has_revisable_text(snapshot: dict) -> bool:
    return any(_revisable(fragment.get("text"), markdown=fragment["block_type"] in {
        BlockType.MARKDOWN_LEGACY, BlockType.PARAGRAPH,
    }) for fragment in snapshot["fragments"])


def _revisable(value: object, *, markdown: bool) -> bool:
    if not isinstance(value, str):
        return False
    if markdown:
        value = _MARKDOWN_VISUAL.sub("", _FRONT_MATTER.sub("", value))
    return any(char.isalnum() for char in value)
