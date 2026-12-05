"""Tipos operativos de bloques y límites de Markdown publicable."""

from enum import StrEnum
from html import unescape
import re


class BlockType(StrEnum):
    HEADING = "HEADING"
    PARAGRAPH = "PARAGRAPH"
    CODE = "CODE"
    IMAGE = "IMAGE"
    MARKDOWN_LEGACY = "MARKDOWN_LEGACY"


QUARTO_SHORTCODE = re.compile(r"\{\{\s*[<%]")
_ACTIVE_MARKDOWN = re.compile(
    r"(?:\x60+|~{3,})[^\S\r\n]*\{"
    r"|<(?:[!?]|/?[a-z][\w-]*(?=[\s/>]))[^>\r\n]*>"
    r"|(?:\]\(\s*<?|<|^\s*\[[^\]\r\n]+\]:\s*<?)"
    r"\s*(?:javascript|vbscript|file|data)\s*:"
    r"|\{[^{}\r\n]*\b(?:on[a-z]+|style|srcdoc|href|src)\s*="
    r"|^[ \t]*(?:---|\.\.\.)[ \t]*\r?\n[ \t]*[\w-]+[ \t]*:",
    re.IGNORECASE | re.MULTILINE,
)


def has_active_markdown(value: str) -> bool:
    """Excluye directivas, HTML y esquemas no admitidos en la exportación."""
    return bool(QUARTO_SHORTCODE.search(value) or _ACTIVE_MARKDOWN.search(unescape(value)))
