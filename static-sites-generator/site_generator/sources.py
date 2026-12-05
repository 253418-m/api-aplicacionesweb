"""Registro local de las fuentes públicas autorizadas por el operador."""

import argparse
import json
import os
from pathlib import Path
import re
import stat
from urllib.parse import urlsplit

from .analytics import registration

from .config import Settings
from .contracts import GeneratorError
from .files import bundle, canonical, checked_path, checked_stat, digest, read_file, tree_files
from .store import Store


_ROOT_FILES = ("index.qmd", "about.qmd", "styles.css", "posts/index.qmd", "proyectos/puravida/index.qmd")
_ASSETS = {".png", ".jpeg", ".jpg", ".gif", ".svg", ".webp", ".ico", ".avif"}
_ATTACHMENTS = _ASSETS | {".pdf", ".zip", ".csv", ".txt"}
_ARTICLE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_DRAFT = re.compile(r"(?im)^draft\s*:\s*(?:true|yes|on|\"true\"|'true')\s*(?:#.*)?$")
_NAV = [{"href": route, "text": title} for route, title in (
    ("posts/index.qmd", "Artículos"), ("proyectos/puravida/index.qmd", "Proyectos"),
    ("about.qmd", "Sobre el autor"), ("index.qmd", "Portafolio"),
)]


def _project_config() -> bytes:
    data = {
        "project": {"type": "website", "output-dir": "docs",
                    "render": ["index.qmd", "about.qmd", "posts/**/*.qmd", "proyectos/**/*.qmd"],
                    "resources": ["images/**", "styles.css", ".nojekyll"]},
        "lang": "es", "execute": {"enabled": False},
        "website": {
            "title": "Miguel Dev Blog",
            "description": "Blog personal sobre desarrollo de software, tecnologías de la información y proyectos académicos.",
            "navbar": {"title": "Miguel Molina", "background": "white", "foreground": "#082B4C", "left": _NAV},
            "page-footer": {"background": "#082B4C", "foreground": "white",
                            "left": "**Miguel Dev Blog** · Blog & Portafolio", "right": _NAV},
        },
        "format": {"html": {"theme": "cosmo", "css": "styles.css", "anchor-sections": False,
                            "toc": False, "page-layout": "full"}},
    }
    admin_url = os.environ.get("GENERATOR_PUBLIC_ADMIN_URL")
    if admin_url:
        parsed = urlsplit(admin_url)
        if (parsed.scheme != "https" or not parsed.hostname or any(c.isspace() or c in "@\\\"'<>" for c in admin_url)
                or parsed.query or parsed.fragment or parsed.port == 0):
            raise ValueError("GENERATOR_PUBLIC_ADMIN_URL debe ser una URL HTTPS pública sin credenciales.")
        data["cms-admin-url"] = admin_url
    if analytics := registration():
        data["metrics-navigation"] = analytics
    return canonical(data).encode("utf-8")


def _read_at(root: Path, name: str) -> bytes:
    path = root
    for part in checked_path(name).parts:
        path /= part
        checked_stat(path)
    return read_file(path)


def _public_sources(root: Path, excluded_slugs: frozenset[str]):
    for parent in (*reversed(root.parents), root):
        checked_stat(parent)
    for name in _ROOT_FILES:
        yield name, _read_at(root, name)
    yield "_quarto.yml", _project_config()
    for name in ("posts/_metadata.yml", ".nojekyll"):
        if (root / name).exists() or (root / name).is_symlink():
            yield name, _read_at(root, name)
    for article in sorted((root / "posts").iterdir()):
        info = checked_stat(article)
        if (not stat.S_ISDIR(info.st_mode) or not _ARTICLE.fullmatch(article.name)
                or article.name in excluded_slugs):
            continue
        name = f"posts/{article.name}/index.qmd"
        if not (root / name).exists() and not (root / name).is_symlink():
            continue
        data = _read_at(root, name)
        pieces = re.split(r"(?m)^---[ \t]*\r?$", data.decode("utf-8-sig"), maxsplit=2)
        if len(pieces) != 3 or pieces[0].strip() or not _DRAFT.search(pieces[1]):
            yield name, data
            for relative, path in tree_files(article, ignored_files=(".gitkeep",)):
                if path.suffix.lower() in _ATTACHMENTS:
                    yield f"posts/{article.name}/{relative}", read_file(path)
    for name, path in tree_files(root / "images", ignored_files=(".gitkeep",)):
        if path.suffix.lower() in _ASSETS:
            yield f"images/{name}", read_file(path)


def verify_lock(root: Path) -> None:
    root = root.absolute()
    lock = json.loads(_read_at(root, "public-sources.lock.json"))
    if not isinstance(lock, dict) or lock.get("contract") != "cms-public-sources-v1":
        raise ValueError("Versión de contrato de fuentes incompatible.")
    reported = lock.get("files")
    if not isinstance(reported, dict):
        raise ValueError("Inventario de fuentes inválido.")
    exported = {name: digest(data) for name, data in _public_sources(root, frozenset())
                if name != "_quarto.yml"}
    exported["_quarto.yml"] = digest(_read_at(root, "_quarto.yml"))
    if any(reported.get(name) != sha for name, sha in exported.items()):
        raise ValueError("El frontend difiere del inventario de fuentes registrado.")
    for name, sha in reported.items():
        if digest(_read_at(root, name)) != sha:
            raise ValueError("El frontend difiere del inventario de fuentes registrado.")


def register(store: Store, root: Path, excluded_slugs: frozenset[str] = frozenset()) -> str:
    if any(not _ARTICLE.fullmatch(slug) for slug in excluded_slugs):
        raise ValueError("Slug excluido inválido.")
    archive, records = bundle(_public_sources(root.absolute(), excluded_slugs))
    inventory = canonical([entry.model_dump() for entry in sorted(records, key=lambda entry: entry.path)])
    revision = digest(inventory.encode("utf-8"))
    store.register_source(revision, inventory, archive)
    return revision


def main() -> int:
    parser = argparse.ArgumentParser(description="Registra fuentes públicas locales e inmutables.")
    parser.add_argument("source_root", type=Path)
    parser.add_argument("--exclude-managed-slug", action="append", default=[],
                        help="Excluye de la base histórica un POST clasificado para adopción en el Core.")
    parser.add_argument("--require-lock", action="store_true")
    args = parser.parse_args()
    try:
        if args.require_lock:
            verify_lock(args.source_root)
        print(json.dumps({"source_revision": register(
            Store(Settings.load().data_dir), args.source_root, frozenset(args.exclude_managed_slug))}))
        return 0
    except (GeneratorError, OSError, ValueError):
        print("No fue posible registrar las fuentes autorizadas.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
