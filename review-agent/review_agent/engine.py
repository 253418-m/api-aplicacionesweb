"""Reglas editoriales deterministas sobre texto y bloques, sin renderizado."""

import re
import unicodedata

from .contract import Finding, Snapshot


WORD = re.compile(r"[^\W\d_]+", re.UNICODE)
REPEATED_WORD = re.compile(r"\b([^\W\d_]+)(?:[ \t]+\1\b)+", re.IGNORECASE)
ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*)|$)")
SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)$")
IMAGE = re.compile(r"(?<!\\)!\[([^\]\n]{0,500})\](?:\([^)\n]{0,2048}\)|\[[^\]\n]{0,500}\])")
MARKUP = re.compile(
    r"(?<!\x60)(\x60+)(?!\x60).*?(?<!\x60)\1(?!\x60)"
    r"|!?(\[[^\]\n]{0,500}\])(?:\([^)\n]{0,2048}\)|\[[^\]\n]{0,500}\])"
    r"|(?:https?://|ftp://|www\.)[^\s<>\]]+"
    r"|\b[\w.+-]{1,64}@[\w.-]{1,253}\.[a-zA-Z]{2,63}\b"
    r"|<[^>\n]{0,2048}>|\{\{[<%][^{}\n]{0,2048}[%>]\}\}"
    r"|\b\d+(?:[.,:]\d+)+\b"
    r"|\b[A-Za-z][\w-]*(?:[._/][A-Za-z0-9][\w-]*)+\b",
)
NON_PROSE = re.compile(r"^[ \t]*(?:>|\[[^\]]+\]:|:{3,}|\|)|^(?:    |\t)")
HTML_BLOCK = re.compile(r"^ {0,3}<(pre|code|script|style|textarea)(?=[\s>])", re.I)
LIST_PREFIX = re.compile(r"^ {0,3}(?:[-+*]|\d{1,9}[.)])[ \t]+")
RULE = re.compile(r"^ {0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$")
SPACING = re.compile(r"[ \t]+[,;:!?]|(?<=[^\s\x00])[ \t]{2,}(?=[^\s\x00])|(?<=[,;:])(?=[^\W\d_])")
PUNCTUATION = re.compile(r"[,;:]{2,}")
SENTENCE = re.compile(r"[^.!?…\x00]+")


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _language_findings(text: str, emit) -> None:
    # Un separador evita unir palabras a través de tramos técnicos omitidos.
    prose = MARKUP.sub("\0", _normalize(text))
    repeated = REPEATED_WORD.search(prose)
    if repeated:
        emit("repeated_word", "error", f"Palabra consecutiva repetida: «{repeated[1][:80]}».")
    if SPACING.search(prose):
        emit("spacing", "error", "Revisa los espacios consecutivos o el espaciado junto a la puntuación.")
    if PUNCTUATION.search(prose):
        emit("punctuation", "error", "Hay signos consecutivos de coma, punto y coma o dos puntos.")
    for part in SENTENCE.finditer(prose):
        words = sum(1 for _ in WORD.finditer(part[0]))
        if words > 35:
            emit("long_sentence", "suggestion", f"Tramo de {words} palabras sin pausa final. Considera dividirlo.")
            break


def _markdown_lines(text: str):
    """Conserva líneas físicas y omite contextos técnicos reconocibles."""
    lines = re.split(r"\r\n?|\n", text)
    start = 0
    if lines and lines[0].lstrip("\ufeff").strip() == "---":
        closing = next((i for i, line in enumerate(lines[1:], 1) if line.strip() in {"---", "..."}), None)
        if closing is not None:
            start = closing + 1
    fence = None
    html_end = None
    index = start
    while index < len(lines):
        line = lines[index]
        index += 1
        fenced = FENCE.match(line)
        if fence:
            if fenced and fenced[1][0] == fence[0] and len(fenced[1]) >= len(fence) and not fenced[2].strip():
                fence = None
            continue
        if html_end is None:
            html = HTML_BLOCK.match(line)
            if html:
                html_end = f"</{html[1].lower()}>"
            elif line.lstrip().startswith("<!--"):
                html_end = "-->"
        if html_end:
            if html_end in line.lower():
                html_end = None
            continue
        if fenced:
            fence = fenced[1]
            continue
        if not line.strip() or NON_PROSE.match(line):
            continue
        heading = ATX.match(line)
        if heading:
            title = re.sub(r"(?:^|[ \t]+)#+[ \t]*$", "", heading[2] or "")
            yield index, title, len(heading[1])
            continue
        if RULE.match(line) or LIST_PREFIX.match(line) or len(line) != len(line.lstrip()):
            if LIST_PREFIX.match(line):
                yield index, LIST_PREFIX.sub("", line, count=1), None
            continue
        underline = SETEXT.match(lines[index]) if index < len(lines) else None
        if underline:
            yield index, line, 1 if underline[1][0] == "=" else 2
            index += 1
        else:
            yield index, line, None


def analyze(snapshot: Snapshot) -> list[Finding]:
    findings = []
    last_level = None
    last_title = None

    def heading(title: str, level: int | None, emit) -> None:
        nonlocal last_level, last_title
        normalized = " ".join(_normalize(title).casefold().split())
        if not normalized:
            emit("empty_heading", "error", "El encabezado no contiene texto.")
        elif normalized == last_title:
            emit("duplicate_heading", "suggestion", "El encabezado repite el título de la sección anterior.")
        if last_level is not None and level is not None and level > last_level + 1:
            emit("heading_jump", "error", f"El nivel de encabezado salta de {last_level} a {level}.")
        last_level, last_title = level, normalized

    for fragment in sorted(snapshot.fragments, key=lambda item: item.order_index):
        def emit(code: str, severity: str, message: str, *, line: int | None = None) -> None:
            if len(findings) < 500:
                findings.append(Finding(code=code, severity=severity, message=message,
                                        block_id=fragment.block_id, line=line))

        if fragment.block_type == "CODE":
            continue
        if fragment.block_type == "IMAGE":
            if fragment.decorative is True and fragment.alt and fragment.alt.strip():
                emit("decorative_image_alt", "error", "La imagen marcada como decorativa tiene texto alternativo.")
            elif fragment.decorative is False and not (fragment.alt or "").strip():
                emit("missing_image_alt", "error", "La imagen no decorativa requiere texto alternativo.")
            continue
        text = fragment.text or ""
        if fragment.block_type == "HEADING":
            heading(text, fragment.level, emit)
        if fragment.block_type != "MARKDOWN_LEGACY":
            for line in text.splitlines():
                _language_findings(line, emit)
            continue
        for number, line, level in _markdown_lines(text):
            if len(findings) >= 500:
                return findings

            def emit_line(code: str, severity: str, message: str) -> None:
                emit(code, severity, message, line=number)

            if level is not None:
                heading(line, level, emit_line)
            # El contenido dentro de código en línea no es una imagen editorial.
            without_code = MARKUP.sub(lambda match: "\0" if match[1] else match[0], line)
            if any(not image[1].strip() for image in IMAGE.finditer(without_code)):
                emit_line("empty_markdown_alt", "suggestion",
                          "La imagen tiene alt vacío. Confirma que sea decorativa o añade una descripción.")
            _language_findings(line, emit_line)
    return findings
