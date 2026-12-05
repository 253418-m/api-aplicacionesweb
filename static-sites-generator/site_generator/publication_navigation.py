"""Navegación entre páginas presentes en los catálogos de una entrega Quarto."""

from dataclasses import dataclass, field
from html import escape
from html.parser import HTMLParser
import json
import posixpath
import re
from urllib.parse import quote, unquote, urlsplit

from .contracts import GeneratorError


@dataclass
class Card:
    path: str
    title: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    image: str | None = None


def local_file(url: str, directory: str) -> str | None:
    parts = urlsplit(url)
    if parts.scheme or parts.netloc or not parts.path:
        return None
    path = unquote(parts.path)
    return posixpath.normpath(path if path.startswith("/") else f"/{directory}/{path}").lstrip("/")


class CatalogCards(HTMLParser):
    def __init__(self, section):
        super().__init__()
        self.section = section
        self.cards = {}
        self.card = None
        self.text = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = (attrs.get("class") or "").split()
        if tag == "a" and "quarto-grid-link" in classes:
            path = local_file(attrs.get("href") or "", self.section)
            if path:
                self.card = self.cards[path] = Card(path)
        if self.card is None:
            return
        if "listing-title" in classes:
            self.text = tag, self.card.title
        elif "listing-category" in classes:
            self.text = tag, self.card.categories
        elif tag == "img" and "card-img" in classes:
            self.card.image = local_file(attrs.get("src") or "", self.section)

    def handle_data(self, data):
        if self.text:
            self.text[1].append(data)

    def handle_endtag(self, tag):
        if self.text and self.text[0] == tag:
            self.text = None
        if tag == "a":
            self.card = self.text = None


class LegacyNavigation(HTMLParser):
    """Encuentra solo los controles de navegación anteriores en el HTML."""

    def __init__(self, html):
        super().__init__()
        self.lines = [0, *(match.end() for match in re.finditer("\n", html))]
        self.spans = []
        self.pending = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if self.pending:
            kind, start, depth = self.pending
            if tag == kind:
                self.pending = kind, start, depth + 1
            return
        classes = (dict(attrs).get("class") or "").split()
        if (tag == "a" and "article-back" in classes) or (tag == "div" and "article-navigation" in classes):
            line, column = self.getpos()
            self.pending = tag, self.lines[line - 1] + column, 1

    def handle_endtag(self, tag):
        if not self.pending or self.pending[0] != tag:
            return
        kind, start, depth = self.pending
        if depth > 1:
            self.pending = kind, start, depth - 1
        else:
            line, column = self.getpos()
            self.spans.append((start, self.lines[line - 1] + column + len(tag) + 3))
            self.pending = None


def _link(destination, origin):
    return quote(posixpath.relpath(destination, posixpath.dirname(origin)), safe="/") + (
        "/" if destination.endswith("/") else ""
    )


def _card(card, origin, direction, noun, files):
    previous = direction == "previous"
    label = f"{noun} anterior" if previous else f"Siguiente {noun.lower()}"
    arrow = "←" if previous else "→"
    title = escape("".join(card.title).strip())
    image = card.image
    if not image and card.path == "proyectos/puravida/index.html":
        image = "images/proyectos/puravida.png"
    thumb = (f'<img src="{_link(image, origin)}" alt="" loading="lazy" decoding="async">'
             if image in files else '<div class="publication-thumb-placeholder"></div>')
    categories = escape(" · ".join(item.strip() for item in card.categories if item.strip()))
    category = f'<span class="publication-category">{categories}</span>' if categories else ""
    href = _link(card.path.removesuffix("index.html"), origin)
    return (f'<a class="publication-card" rel="{"prev" if previous else "next"}" href="{href}">'
            f'<span class="publication-thumb" aria-hidden="true">{thumb}</span>'
            '<span class="publication-card-body">'
            f'<span class="publication-direction"><span aria-hidden="true">{arrow}</span> {label}</span>'
            f'<span class="publication-title">{title}</span>{category}</span></a>')


def add_publication_navigation(files):
    listings = json.loads(files["listings.json"].read_bytes())
    for section, name, noun, heading in (
        ("posts", "artículos", "Artículo", "Continúa leyendo"),
        ("proyectos", "proyectos", "Proyecto", "Explora más proyectos"),
    ):
        catalog = f"{section}/index.html"
        cards = CatalogCards(section)
        cards.feed(files[catalog].read_text(encoding="utf-8"))
        paths = list(dict.fromkeys(path for listing in listings if listing["listing"] == f"/{catalog}"
                                   for url in listing["items"] if (path := local_file(url, section)) in files
                                   and re.fullmatch(rf"{section}/[a-z0-9]+(?:-[a-z0-9]+)*/index\.html", path)))
        for index, path in enumerate(paths):
            source = files[path]
            html = source.read_text(encoding="utf-8")
            for start, end in reversed(LegacyNavigation(html).spans):
                html = html[:start] + html[end:]
            catalog_link = _link(f"{section}/", path)
            nav_top = ('<nav class="publication-top" aria-label="Regreso al catálogo">'
                       f'<a href="{catalog_link}"><span aria-hidden="true">←</span> Volver a los {name}</a></nav>')
            links = "".join(_card(cards.cards[paths[i]], path, direction, noun, files)
                            for i, direction in ((index - 1, "previous"), (index + 1, "next"))
                            if 0 <= i < len(paths) and paths[i] in cards.cards)
            related = f'<div class="publication-grid">{links}</div>' if links else ""
            nav_bottom = ('<nav class="publication-bottom" aria-labelledby="publication-related">'
                          f'<h2 id="publication-related">{heading}</h2>{related}'
                          f'<a class="publication-catalog-link" href="{catalog_link}">Ver todos los {name} '
                          '<span aria-hidden="true">→</span></a></nav>')
            html, opened = re.subn(r"<main\b[^>]*>", lambda match: match[0] + "\n" + nav_top, html, count=1)
            html, closed = re.subn(r"</main>", lambda match: nav_bottom + "\n" + match[0], html, count=1)
            if opened != 1 or closed != 1:
                raise GeneratorError("invalid_output", "Una publicación no tiene un contenido principal navegable.")
            source.write_text(html, encoding="utf-8")
