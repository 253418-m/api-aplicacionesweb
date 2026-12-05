"""Proyección editorial segura y compilación Quarto sin estado compartido."""

from datetime import date, timezone
from html import escape, unescape
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import posixpath
import re
import shutil
import signal
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import unquote, urlsplit

from .analytics import instrument
from .config import Settings
from .contracts import (
    ArtifactManifest, CodeBlock, Document, GeneratorError, HeadingBlock, ImageBlock, MarkdownBlock, ParagraphBlock,
)
from .files import bundle, canonical, checked_path, digest, read_file, tree_files, validate_bundle
from .product_design import PRODUCT_STYLE
from .professional_design import BLOG_STYLE, PROFESSIONAL_STYLE
from .publication_navigation import add_publication_navigation
from .historical_covers import install_covers, render_covers
from .store import Claim, Store


_ESCAPE = re.compile(r"([\\\x60*_{}\[\]()#+.!|<>~&$^])")
_DIRECTIVES = re.compile(
    r"\{\{\s*[<%]|^[ \t]*(?:\x60{3,}|~{3,})[ \t]*\{|"
    r"^---[ \t]*\r?\n[ \t]*[\w-]+[ \t]*:", re.M,
)
_FENCED_DIV = re.compile(r"^[ \t]*:{3,}", re.M)
_ARTICLE_CLASS = re.compile(r"article-[a-z]+(?:-[a-z]+)*")
_PLAIN_METADATA = re.compile(r"^[^\x00-\x1f<>\[\]{}\x60\\]*$")
_HTML_START = re.compile(rb"\s*<!DOCTYPE html>\s*<html(?:\s|>)", re.I)
_HTML_END = re.compile(rb"</body>\s*</html>\s*$", re.I)
_LANDING_SECTIONS = {
    "personal-landing": ("perfil", "proyectos", "credenciales", "herramientas"),
    "cms-product": ("funciones", "flujo", "arquitectura", "acceso"),
}


def _unsafe_markdown() -> GeneratorError:
    return GeneratorError("unsafe_markdown", "El contenido contiene directivas, atributos o recursos no permitidos.")


def _escape(value: str) -> str:
    return _ESCAPE.sub(r"\\\1", value)


def _asset_url(value: str, asset_paths: set[str]) -> str:
    path = checked_path(value).as_posix()
    if not path.startswith("images/") or path not in asset_paths:
        raise GeneratorError("unknown_image", "La imagen debe pertenecer al inventario local autorizado.")
    return f"../../{path}"


def markdown_for(doc: Document, asset_paths: set[str]) -> str:
    parts = []
    for block in doc.canvas_blocks:
        payload = block.content_payload
        if isinstance(block, MarkdownBlock):
            return block.content_payload.markdown
        if isinstance(block, HeadingBlock):
            if not payload.text.strip():
                raise GeneratorError("empty_heading", "Un encabezado requiere texto.")
            parts.append(f"{'#' * payload.level} {_escape(payload.text)}")
        elif isinstance(block, ParagraphBlock):
            parts.append(payload.text)
        elif isinstance(block, CodeBlock):
            longest = max(map(len, re.findall(r"\x60+", payload.code)), default=0)
            fence = chr(96) * max(3, longest + 1)
            parts.append(f"{fence}{payload.language or ''}\n{payload.code}\n{fence}")
        elif isinstance(block, ImageBlock):
            url = _asset_url(payload.url, asset_paths)
            if doc.content_type == "LANDING":
                url = url.removeprefix("../" if doc.canonical_path == "/cms/" else "../../")
            caption = f"\n\n*{_escape(payload.caption)}*" if payload.caption else ""
            parts.append(f"![{_escape(payload.alt)}](<{url}>){caption}")
    return "\n\n".join(parts)


def _metadata_ok(kind: str, value: object) -> bool:
    if kind == "STRING":
        return isinstance(value, str)
    if kind == "INTEGER":
        return type(value) is int
    if kind == "BOOLEAN":
        return type(value) is bool
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            date.fromisoformat(value)
            return True
        except ValueError:
            pass
    return False


def front_matter(doc: Document, asset_paths: set[str], *, historical: bool = False,
                 featured: list[str] | None = None, featured_projects: list[str] | None = None) -> str:
    values = doc.metadata_values
    fields = {field.field_key: field for field in doc.frozen_template.metadata_contract}
    if values.keys() - fields.keys() or any(
        (field.is_required and key not in values)
        or (key in values and not _metadata_ok(field.expected_type, values[key]))
        for key, field in fields.items()
    ):
        raise GeneratorError("invalid_metadata", "Los metadatos incumplen el contrato congelado.")
    landing = doc.content_type == "LANDING"
    metadata = {
        "title": doc.title, "date": doc.published_at.astimezone(timezone.utc).date().isoformat(),
        "body-classes": f"public-landing {doc.site_key}" if landing else "article-page",
        "title-block-style": "none", "toc": False,
    }
    if doc.site_key == "personal-landing":
        listings = []
        if featured != []:
            listings.append({"id": "recent-articles", "contents": "posts/*/index.qmd" if featured is None else featured,
                             "type": "grid", "grid-columns": 3, "max-items": 3,
                             "sort": "date desc" if featured is None else False,
                             "fields": ["image", "title", "date", "description"]})
        if featured_projects:
            listings.append({"id": "featured-projects", "contents": featured_projects, "type": "grid", "grid-columns": 3,
                             "sort": False, "fields": ["image", "title", "categories", "description"]})
        if listings:
            metadata["listing"] = listings
    display = {"title": doc.title, "description": values.get("description"), "category": values.get("category")}
    if any(value is not None and (not isinstance(value, str) or not _PLAIN_METADATA.fullmatch(unescape(value)))
           for value in display.values()):
        raise GeneratorError("invalid_metadata", "Título, descripción y categoría requieren texto simple.")
    if display["description"]:
        metadata["description"] = display["description"]
    if display["category"]:
        metadata["categories"] = [display["category"]]
    if "author" in values:
        if not isinstance(values["author"], str) or not _PLAIN_METADATA.fullmatch(unescape(values["author"])):
            raise GeneratorError("invalid_metadata", "El autor requiere texto simple.")
        metadata["author"] = values["author"]
    if historical:
        if "categories" in values:
            try:
                categories = json.loads(values["categories"])
            except (ValueError, TypeError):
                raise GeneratorError("invalid_metadata", "Categorías históricas inválidas.") from None
            if not isinstance(categories, list) or any(
                not isinstance(item, str) or not _PLAIN_METADATA.fullmatch(unescape(item)) for item in categories
            ):
                raise GeneratorError("invalid_metadata", "Categorías históricas inválidas.")
            metadata["categories"] = categories
    if "image" in values:
        if not isinstance(values["image"], str):
            raise GeneratorError("invalid_metadata", "La imagen de catálogo debe ser una ruta local.")
        if historical and values["image"].startswith(f"posts/{doc.slug}/") and values["image"] in asset_paths:
            metadata["image"] = posixpath.relpath(values["image"], f"posts/{doc.slug}")
        else:
            metadata["image"] = _asset_url(values["image"], asset_paths)
    if historical and "image-alt" in values:
        metadata["image-alt"] = values["image-alt"]
    if doc.cover:
        metadata["image"] = _asset_url(doc.cover.path, asset_paths)
        metadata["image-alt"] = doc.cover.alt
    if details := doc.project_details:
        if not all(_PLAIN_METADATA.fullmatch(unescape(item)) for item in (details.description, *details.technologies)):
            raise GeneratorError("invalid_metadata", "La descripción y tecnologías requieren texto simple.")
        metadata["description"] = details.description
        metadata["categories"] = details.technologies
    return "---\n" + "".join(f"{key}: {canonical(value)}\n" for key, value in metadata.items()) + "---\n\n"


def landing_navigation(site: str, admin_url: str) -> str:
    if site == "cms-product":
        brand = "CMS editorial"
        links = (("#funciones", "Funciones"), ("#demostracion", "Demostración"), ("#flujo", "Cómo funciona"),
                 (admin_url or "#acceso", "Acceder al CMS"))
    else:
        brand = "Miguel Molina"
        links = (("./", "Inicio"), ("#perfil", "Perfil"), ("#proyectos", "Proyectos"),
                 ("#herramientas", "Tecnologías"), ("#blog", "Blog"))
    items = "".join(f'<a href="{escape(url, quote=True)}">{label}</a>' for url, label in links)
    styles = f"<style>{PRODUCT_STYLE if site == 'cms-product' else PROFESSIONAL_STYLE}</style>"
    return ('\x60\x60\x60{=html}\n' + styles + '<nav class="landing-navigation" aria-label="Navegación principal">'
            f'<a class="landing-brand" href="./">{brand}</a><div>{items}</div></nav>\n\x60\x60\x60')


def landing_body(doc: Document, assets: set[str], admin_url: str = "", *, product_present: bool = False) -> str:
    sections = _LANDING_SECTIONS[doc.site_key]
    groups = [[]]
    headings = []
    for block in doc.canvas_blocks:
        if isinstance(block, HeadingBlock):
            level = block.content_payload.level
            headings.append(level)
            if level == 2:
                groups.append([])
        if not isinstance(block, (HeadingBlock, ParagraphBlock, ImageBlock)):
            raise GeneratorError("invalid_landing", "La landing solo admite encabezados, texto e imágenes locales.")
        groups[-1].append(block)
    if (not groups[0] or not isinstance(groups[0][0], HeadingBlock) or headings[0] != 1
            or headings.count(1) != 1 or len(groups) != len(sections) + 1
            or any(level not in {1, 2, 3} for level in headings)):
        raise GeneratorError("invalid_landing", "La estructura no coincide con la plantilla LANDING congelada.")

    def render(blocks):
        return markdown_for(doc.model_copy(update={"canvas_blocks": blocks}), assets)

    def render_images(blocks):
        figures = []
        for block in blocks:
            payload = block.content_payload
            path = _asset_url(payload.url, assets).removeprefix("../" if doc.canonical_path == "/cms/" else "../../")
            alt = escape(payload.alt, quote=True)
            caption = f"<figcaption>{escape(payload.caption)}</figcaption>" if payload.caption else ""
            figures.append(f'<figure><img src="{escape(path, quote=True)}" alt="{alt}">{caption}</figure>')
        return '\x60\x60\x60{=html}\n' + "\n".join(figures) + '\n\x60\x60\x60'

    def container(classes, body, fence="::::"):
        return f"{fence} {{{classes}}}\n\n{body}\n\n{fence}"

    hero = groups[0]
    copy = render([block for block in hero if not isinstance(block, ImageBlock)])
    images = [block for block in hero if isinstance(block, ImageBlock)]
    hero_parts = [container(".landing-hero-copy", copy, ":::")]
    if images:
        hero_parts.append(container(".landing-hero-media", render_images(images), ":::"))
    result = [landing_navigation(doc.site_key, admin_url), container(".landing-hero", "\n\n".join(hero_parts))]
    demo = []
    for key, blocks in zip(sections, groups[1:]):
        if key == "herramientas":
            if blocks[0].content_payload.text.casefold() == "contacto":
                result[0] = result[0].replace('<a href="#herramientas">Tecnologías</a>', "")
                continue
        subgroups = [[]]
        for block in blocks:
            if isinstance(block, HeadingBlock) and block.content_payload.level == 3:
                subgroups.append([])
            subgroups[-1].append(block)
        body = render(subgroups[0])
        cards = []
        for group in subgroups[1:]:
            classes = ".landing-card"
            has_media = any(isinstance(block, ImageBlock) for block in group)
            if doc.site_key == "cms-product" and key == "arquitectura" and has_media:
                demo.append(container(classes, render(group), ":::"))
                continue
            if doc.site_key == "cms-product" and key == "funciones":
                if has_media:
                    copy_blocks = [block for block in group if not isinstance(block, ImageBlock)]
                    if (len(copy_blocks) == 6 and all(isinstance(block, ParagraphBlock) for block in copy_blocks[1:])
                            and [block.content_payload.text.split(":", 1)[0] for block in copy_blocks[2:]] ==
                            ["Portadas personalizadas", "Recursos reutilizables", "Organización por proyecto", "Optimización automática"]):
                        copy = render(copy_blocks[:2]) + "\n\n" + "\n".join(
                            "- " + block.content_payload.text for block in copy_blocks[2:]
                        )
                    else:
                        copy = render(copy_blocks)
                    visual = render_images([block for block in group if isinstance(block, ImageBlock)])
                    visual += '\n\n[Créditos y licencias de esta captura](creditos.html)'
                    cards.append(container(".landing-card .product-media-card",
                                           container(".feature-copy", copy, ":::") + "\n\n" +
                                           container(".feature-visual", visual, ":::"), "::::"))
                    continue
                classes += " .product-feature"
            if doc.site_key == "personal-landing" and key == "proyectos":
                copy = render([block for block in group if not isinstance(block, ImageBlock)])
                visual = render_images([block for block in group if isinstance(block, ImageBlock)]) if has_media else ""
                cards.append(container(".landing-card .project-card",
                                       (container(".project-visual", visual, ":::") + "\n\n" if visual else "") +
                                       container(".project-copy", copy, ":::"), "::::"))
                continue
            cards.append(container(classes, render(group), ":::"))
        if cards:
            body += "\n\n" + container(".landing-card-grid", "\n\n".join(cards), ":::::" if key in {"proyectos", "funciones"} else "::::")
        if doc.site_key == "personal-landing" and key == "proyectos":
            body += "\n\n[Ver catálogo de proyectos →](proyectos/)"
            if doc.featured_project_ids is not None:
                body += "\n\n::: {#featured-projects}\n:::"
        if doc.site_key == "cms-product" and key == "acceso" and admin_url:
            body += ('\n\n\x60\x60\x60{=html}\n<a class="product-cta" href="'
                     + escape(admin_url, quote=True) + '">Abrir CMS Admin</a>\n\x60\x60\x60')
        result.append(container(f"#{key} .landing-section", body, "::::::"))
    if doc.site_key == "personal-landing":
        articles_heading = "Artículos recientes" if doc.featured_article_ids is None else "Artículos destacados"
        result.append(container("#blog .landing-section .landing-recent",
                                "## Blog técnico\n\nNotas sobre desarrollo de software, infraestructura y tecnología aplicada.\n\n"
                                f"[Acceder al blog](posts/)\n\n### {articles_heading}\n\n::: {{#recent-articles}}\n:::"))
        result.append('\x60\x60\x60{=html}\n<footer class="portfolio-footer">Miguel Molina · Portafolio académico</footer>\n\x60\x60\x60')
    if doc.site_key == "cms-product":
        if demo:
            result.insert(3, container("#demostracion .landing-section .product-demo",
                                      "## Demostración\n\n" + container(".landing-card-grid", "\n\n".join(demo)), ":::::"))
        else:
            result[0] = result[0].replace('<a href="#demostracion">Demostración</a>', "")
        result.append('\x60\x60\x60{=html}\n<footer class="product-footer">Proyecto académico · Aplicaciones Web</footer>\n\x60\x60\x60')
    body = "\n\n".join(result)
    if doc.site_key == "personal-landing" and not product_present:
        body = re.sub(r"\[([^\]\n]+)\]\(cms/(?:index\.html)?\)", r"\1", body)
    return body


def _local_path(path: str, origin: str) -> str:
    parts = origin.strip("/").split("/") if origin != "/" and not path.startswith("/") else []
    for part in path.strip("/").split("/"):
        if part == "..":
            if not parts:
                raise _unsafe_markdown()
            parts.pop()
        elif part not in {"", "."}:
            checked_path(part)
            parts.append(part)
    return "/".join(parts)


def validate_markdown_ast(ast: dict, doc: Document, asset_paths: set[str], *, historical: bool = False) -> None:
    if ast.get("meta"):
        raise _unsafe_markdown()
    nodes = [ast.get("blocks", [])]
    while nodes:
        node = nodes.pop()
        if isinstance(node, list):
            nodes.extend(node)
        elif isinstance(node, dict):
            node_type = node.get("t")
            values = node.get("c")
            if node_type in {"RawInline", "RawBlock", "Span", "Figure"} or (node_type == "Div" and not historical):
                raise _unsafe_markdown()
            if node_type in {"Link", "Image", "CodeBlock", "Code", "Header", "Table", "Div"}:
                attr = values[1] if node_type == "Header" else values[0]
                historic_classes = historical and node_type in {"Div", "Link", "Image", "Header"} and all(
                    _ARTICLE_CLASS.fullmatch(item) for item in attr[1]
                )
                if attr[0] or attr[2] or (attr[1] and node_type != "CodeBlock" and not historic_classes):
                    raise _unsafe_markdown()
            if node_type in {"Link", "Image"}:
                url = unescape(unquote(values[-1][0])).strip()
                if "\\" in url or any(ord(char) < 32 for char in url):
                    raise _unsafe_markdown()
                parts = urlsplit(url)
                if parts.scheme or parts.netloc:
                    if node_type == "Image" or parts.scheme.lower() not in {"http", "https", "mailto"}:
                        raise _unsafe_markdown()
                else:
                    if doc.content_type == "LANDING" and parts.path.startswith("/"):
                        raise _unsafe_markdown()
                    path = _local_path(parts.path, doc.canonical_path)
                    if node_type == "Image" and (path not in asset_paths or parts.query or parts.fragment):
                        raise _unsafe_markdown()
            if values is not None:
                nodes.append(values)


class _Links(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.routes: set[str] = set()

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.routes.update(value for key, value in attrs if key == "href" and value)


def _resolved_route(url: str, origin: str) -> str | None:
    parts = urlsplit(url)
    if parts.scheme or parts.netloc or not parts.path:
        return None
    path = unquote(parts.path)
    resolved = posixpath.normpath(path if path.startswith("/") else posixpath.join(origin, path))
    return resolved.removesuffix("/index.html").rstrip("/") + "/"


def _project_catalog(projects: list[Document]) -> str:
    listing = {"id": "project-catalog", "contents": ["puravida/index.qmd", *(
        f"{doc.slug}/index.qmd" for doc in sorted(projects, key=lambda doc: (doc.title.casefold(), doc.slug))
    )], "type": "grid", "sort": False, "filter-ui": True, "grid-columns": 3,
               "fields": ["image", "title", "categories", "description"]}
    return ('---\ntitle: ""\npagetitle: Proyectos\nbody-classes: content-catalog\n'
            "title-block-style: none\ntoc: false\nlisting: " + canonical(listing) +
            "\n---\n\n::: {.catalog-intro}\n\n[MIGUELBLOG · ITIID]{.eyebrow}\n\n# Proyectos\n\n"
            "Proyectos académicos y de software. Explora el problema, la solución y los resultados de cada proyecto.\n\n"
            ":::\n\n::: {#project-catalog}\n:::\n")


def _project_body(doc: Document, markdown: str) -> str:
    details = doc.project_details
    def plain(value):
        return escape(value).replace(chr(96), "&#96;").replace("\n", "<br>")
    sections = [f"<h1>{plain(doc.title)}</h1><p>{plain(details.description)}</p>",
                f"<p><strong>Tecnologías</strong> · {plain(', '.join(details.technologies))}</p>"]
    for label, value in (("Objetivo", details.objective), ("Problemática", details.problem),
                         ("Solución desarrollada", details.solution), ("Resultados", details.results)):
        sections.append(f"<h2>{label}</h2><p>{plain(value)}</p>")
    links = [f'<a href="{escape(str(url), quote=True)}">{label}</a>' for label, url in
             (("Ver repositorio", details.github), ("Ver demostración", details.demo)) if url]
    if links:
        sections.append("<p>" + " · ".join(links) + "</p>")
    return ('[← Volver a proyectos](../index.qmd){.article-back}\n\n' +
            "\x60\x60\x60{=html}\n" + "\n".join(sections) + "\n\x60\x60\x60\n\n" + markdown)


def validate_output(root: Path, source_records, request) -> list[tuple[str, Path]]:
    files = dict(tree_files(root))
    required = {"index.html", "about.html", "posts/index.html", "proyectos/index.html", "proyectos/puravida/index.html", "styles.css"}
    required.update(entry.path.removesuffix(".qmd") + ".html" for entry in source_records
                    if entry.path.startswith("posts/") and entry.path.endswith("/index.qmd"))
    required.update(doc.canonical_path.removeprefix("/") + "index.html" for doc in request.manifest.documents)
    if required - files.keys() or any(name.lower().endswith((".qmd", ".ipynb", ".py", ".r", ".yml", ".yaml"))
                                     for name in files):
        raise GeneratorError("invalid_output", "Faltan páginas o la salida contiene fuentes no publicables.")
    for entry in source_records:
        if (entry.path == "styles.css" or entry.path.startswith("images/")
                or (entry.path.startswith("posts/") and not entry.path.endswith((".qmd", ".yml")))):
            if entry.path not in files or digest(read_file(files[entry.path])) != entry.sha256:
                raise GeneratorError("invalid_output", "Falta un recurso autorizado o sus bytes cambiaron.")
    media = {entry.path: entry for doc in request.manifest.documents for entry in doc.media}
    if {name for name in files if name.startswith("images/media/")} != media.keys():
        raise GeneratorError("invalid_output", "El artefacto no coincide con el inventario multimedia autorizado.")
    for name, entry in media.items():
        if files[name].stat().st_size != entry.size or digest(read_file(files[name])) != entry.sha256:
            raise GeneratorError("invalid_output", "La huella multimedia cambió durante el render.")
    for name in sorted(required):
        if name.endswith(".html"):
            page = read_file(files[name])
            if not _HTML_START.match(page) or not _HTML_END.search(page):
                raise GeneratorError("invalid_output", "La salida contiene una página HTML incompleta.")
    links = _Links()
    links.feed(read_file(files["posts/index.html"]).decode("utf-8"))
    listed = {_resolved_route(url, "/posts/") for url in links.routes}
    if any(doc.content_type == "POST" and doc.project_details is None and doc.canonical_path not in listed
           for doc in request.manifest.documents):
        raise GeneratorError("invalid_catalog", "El catálogo no incluye un documento del manifiesto.")
    projects = _Links()
    projects.feed(read_file(files["proyectos/index.html"]).decode("utf-8"))
    project_routes = {_resolved_route(url, "/proyectos/") for url in projects.routes}
    if "/proyectos/puravida/" not in project_routes or any(
        doc.project_details is not None and doc.canonical_path not in project_routes for doc in request.manifest.documents
    ):
        raise GeneratorError("invalid_catalog", "El catálogo de proyectos está incompleto.")
    if request.action == "withdraw" and request.target.canonical_path != "/":
        route = request.target.canonical_path
        indexed = []
        if "search.json" in files:
            indexed = [_resolved_route(row.get("href", ""), "/") for row in json.loads(read_file(files["search.json"]))]
        if route in listed or route in project_routes or route in indexed or route.removeprefix("/") + "index.html" in files:
            raise GeneratorError("invalid_withdrawal", "La ruta retirada sigue presente en el artefacto.")
    return sorted(files.items())


class QuartoBuilder:
    def __init__(self, settings: Settings, store: Store) -> None:
        self.settings = settings
        self.store = store

    def _run(self, args: list[str], root: Path, scratch: Path, deadline: float, body: bytes | None = None) -> bytes:
        executable = shutil.which(self.settings.quarto)
        if executable is None:
            raise GeneratorError("quarto_missing", "Quarto no está disponible.")
        env = {key: value for key, value in os.environ.items()
               if key.upper() in {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "LANG", "LC_ALL"}}
        env.update({key: str(scratch) for key in (
            "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TMP", "TEMP", "TMPDIR",
            "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "DENO_DIR",
        )})
        env.update(HTTP_PROXY="http://127.0.0.1:9", HTTPS_PROXY="http://127.0.0.1:9",
                   ALL_PROXY="http://127.0.0.1:9", NO_PROXY="")
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise GeneratorError("quarto_timeout", "La compilación agotó su plazo.", retryable=True)
        with subprocess.Popen([executable, *args], cwd=root, env=env, stdin=subprocess.PIPE if body else subprocess.DEVNULL,
                              stdout=subprocess.PIPE if body else subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              start_new_session=os.name != "nt") as process:
            try:
                output, _ = process.communicate(body, timeout=remaining)
            except subprocess.TimeoutExpired:
                if os.name == "nt":
                    taskkill = Path(os.environ["SystemRoot"]) / "System32" / "taskkill.exe"
                    subprocess.run([str(taskkill), "/PID", str(process.pid), "/T", "/F"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
                    if process.poll() is None:
                        process.kill()
                else:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                process.communicate()
                raise GeneratorError("quarto_timeout", "La compilación agotó su plazo.", retryable=True) from None
            if process.returncode != 0:
                raise GeneratorError("quarto_failed", "Quarto no pudo compilar las fuentes autorizadas.")
            return output or b""

    def build(self, claim: Claim) -> tuple[ArtifactManifest, bytes]:
        deadline = monotonic() + self.settings.timeout
        request = claim.request
        source_revision = request.manifest.source_revision
        archive, records = self.store.source(source_revision)
        adopted = set(request.manifest.adopted_slugs)
        articles = {doc.document_id: doc for doc in request.manifest.documents
                    if doc.content_type == "POST" and doc.project_details is None}
        projects = {doc.document_id: doc for doc in request.manifest.documents if doc.project_details is not None}
        paths_to_replace = {f"posts/{slug}/index.qmd" for slug in adopted}
        live_slugs = {doc.slug for doc in articles.values()}
        withdrawn = adopted - live_slugs
        withdrawn_dirs = {f"posts/{slug}" for slug in withdrawn}
        records_to_render = [entry for entry in records if entry.path not in paths_to_replace
                             and "/".join(entry.path.split("/")[:2]) not in withdrawn_dirs]
        asset_paths = {entry.path for entry in records_to_render if entry.path.startswith("images/")
                       or (entry.path.startswith("posts/") and "/" in entry.path[6:] and not entry.path.endswith(".qmd"))}
        if any(path.startswith("images/media/") for path in asset_paths):
            raise GeneratorError("reserved_media_path", "Las fuentes no pueden incluir el espacio multimedia privado.")
        with TemporaryDirectory(prefix="site-build-", dir=self.settings.data_dir) as workspace:
            root = Path(workspace) / "project"
            scratch = Path(workspace) / "scratch"
            root.mkdir()
            scratch.mkdir()
            validate_bundle(archive, records, root)
            retained = {entry.path for entry in records_to_render}
            for record in records:
                if record.path not in retained:
                    (root / record.path).unlink()
            config = root / "_quarto.yml"
            project = json.loads(config.read_bytes())
            project["project"]["resources"].extend(sorted(path for path in asset_paths if path.startswith("posts/")))
            admin_url = project.pop("cms-admin-url", "") or self.settings.demo_admin_origin
            analytics = project.pop("metrics-navigation", None)
            if website := project.get("website"):
                navbar = website["navbar"]
                navbar.update(title="MIGUELBLOG", href="posts/index.qmd", left=[
                    {"href": "posts/index.qmd", "text": "Artículos"},
                    {"href": "proyectos/index.qmd", "text": "Proyectos"},
                    {"href": "about.qmd", "text": "Sobre mí"},
                ], right=[{"href": "index.qmd", "text": "Volver al portafolio"}])
                website["page-footer"]["left"] = "**MIGUELBLOG · ITIID**"
                website["page-footer"]["right"] = navbar["left"]
                (root / "editorial-theme.css").write_text(BLOG_STYLE, encoding="utf-8")
                project["format"]["html"]["css"] = ["styles.css", "editorial-theme.css"]
            (root / "proyectos/index.qmd").write_text(_project_catalog(list(projects.values())), encoding="utf-8")
            product_present = any(doc.site_key == "cms-product" for doc in request.manifest.documents)
            if product_present:
                project["project"]["render"].append("cms/index.qmd")
                project["project"]["render"].append("cms/creditos.qmd")
                (root / "cms").mkdir(exist_ok=True)
                (root / "cms/creditos.qmd").write_text(
                    '---\ntitle: Créditos y licencias\n---\n\n'
                    'La captura de la biblioteca contiene imágenes adaptadas a WebP y redimensionadas.\n\n'
                    '- [Racks de servidores NERSC](https://commons.wikimedia.org/wiki/File:Front_of_server_racks_at_NERSC.jpg), Derrick Coetzee, [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/).\n'
                    '- [Código CSS en pantalla](https://commons.wikimedia.org/wiki/File:CSS_code_on_a_screen_(Unsplash).jpg), Sai Kiran Anagani, [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/).\n'
                    '- [Conmutador Ethernet](https://commons.wikimedia.org/wiki/File:EthernetSwitch2.jpg), Raysonho, [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/).\n'
                    '- [Diagrama de red neuronal](https://commons.wikimedia.org/wiki/File:SingleLayerNeuralNetwork_english.png), Christoph Burgmer, [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/).\n'
                    '- [Captura de psql](https://commons.wikimedia.org/wiki/File:PostgreSQL_psql_screenshot.png), PostgreSQL Global Development Group y VulcanSphere, [licencia PostgreSQL](https://www.postgresql.org/about/licence/).\n',
                    encoding="utf-8",
                )
            config.write_bytes(canonical(project).encode("utf-8"))
            copied = {}
            for doc in request.manifest.documents:
                for asset in doc.media:
                    if asset.path in copied:
                        if copied[asset.path] != asset:
                            raise GeneratorError("invalid_media", "Una imagen tiene descriptores incompatibles.")
                        continue
                    self._copy_media(asset, root)
                    copied[asset.path] = asset
                authorized = asset_paths | {asset.path for asset in doc.media}
                markdown = markdown_for(doc, authorized)
                historical = doc.content_type == "POST" and doc.slug in adopted
                decoded = unescape(markdown)
                if not markdown.strip() or _DIRECTIVES.search(decoded) or (not historical and _FENCED_DIV.search(decoded)):
                    raise _unsafe_markdown()
                parsed = self._run(["pandoc", "--from=markdown-auto_identifiers-implicit_figures",
                                    "--to=json", "--sandbox"], root, scratch,
                                   deadline, markdown.encode("utf-8"))
                validate_markdown_ast(json.loads(parsed), doc, authorized, historical=historical)
                target = root / doc.canonical_path.strip("/") / "index.qmd"
                if doc.canonical_path != "/":
                    target.parent.mkdir(exist_ok=doc.canonical_path == "/cms/" or historical
                                        or any(path.startswith(f"posts/{doc.slug}/") for path in asset_paths))
                if doc.content_type == "LANDING":
                    markdown = landing_body(doc, authorized, admin_url, product_present=product_present)
                if doc.project_details:
                    markdown = _project_body(doc, markdown)
                if doc.cover:
                    cover = doc.cover
                    url = _asset_url(cover.path, authorized)
                    image = f"![{_escape(cover.alt)}](<{url}>)"
                    caption = f"\n\n*{_escape(cover.caption)}*" if cover.caption else ""
                    markdown = f"::: {{.managed-cover}}\n\n{image}{caption}\n\n:::\n\n{markdown}"
                featured = None if doc.featured_article_ids is None else [
                    f"posts/{articles[key].slug}/index.qmd" for key in doc.featured_article_ids if key in articles
                ]
                featured_projects = [f"proyectos/{projects[key].slug}/index.qmd" for key in (doc.featured_project_ids or [])
                                     if key in projects]
                target.write_bytes((front_matter(doc, authorized, historical=historical, featured=featured,
                                                 featured_projects=featured_projects)
                                    + markdown).encode("utf-8"))
            cover_sources = {entry.path for entry in records_to_render}
            cover_sources.update(f"posts/{slug}/index.qmd" for slug in adopted & live_slugs)
            historical_covers = install_covers(root, cover_sources)
            catalog = root / "posts/index.qmd"
            catalog_text = catalog.read_text(encoding="utf-8")
            ordered_posts = sorted(path.relative_to(catalog.parent).as_posix() for path in catalog.parent.glob("*/index.qmd"))
            if ordered_posts:
                catalog.write_text(re.sub(r"""(?m)^([ \t]+contents:)[ \t]+["']?\*/index\.qmd["']?[ \t]*$""",
                                          lambda match: f"{match[1]} {canonical(ordered_posts)}", catalog_text, count=1),
                                   encoding="utf-8")
            self._run(["render", "--no-execute"], root, scratch, deadline)
            output = root / "docs"
            files = validate_output(output, records_to_render, request)
            render_covers(dict(files), historical_covers)
            add_publication_navigation(dict(files))
            if analytics:
                instrument(files, request.manifest.documents, analytics, admin_url)
            result, inventory = bundle((name, read_file(file)) for name, file in files)
            manifest = ArtifactManifest(build_id=claim.build_id, manifest_revision=request.manifest_revision,
                                        source_revision=source_revision, archive_sha256=digest(result), files=inventory)
            return manifest, result

    def _copy_media(self, asset, root: Path) -> None:
        directory = self.settings.media_dir
        if directory is None:
            raise GeneratorError("media_unavailable", "Falta configurar el almacenamiento multimedia.")
        try:
            media_root = directory.resolve(strict=True)
            source = media_root / Path(asset.path).name
            if not source.is_file() or source.resolve() != source:
                raise OSError
            with source.open("rb") as stream:
                data = stream.read(asset.size + 1)
        except OSError:
            raise GeneratorError("media_unavailable", "El recurso autorizado no está disponible.") from None
        if len(data) != asset.size or digest(data) != asset.sha256:
            raise GeneratorError("invalid_media", "El recurso no coincide con su huella autorizada.")
        target = root / asset.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
