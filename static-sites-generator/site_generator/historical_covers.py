"""Portadas de presentación para fuentes históricas aún fuera del CMS."""

from html import escape
import json
from pathlib import Path
import re

from .contracts import GeneratorError
from .files import digest, read_file


COMMONS = "https://commons.wikimedia.org/wiki/File:"
CC0 = "https://creativecommons.org/publicdomain/zero/1.0/"
COVERS = {
    "cloud": ("Racks de servidores del centro de datos NERSC", "Derrick Coetzee",
              "Front_of_server_racks_at_NERSC.jpg", "CC0 1.0", CC0),
    "web": ("Código CSS en la pantalla de un equipo", "Sai Kiran Anagani",
            "CSS_code_on_a_screen_(Unsplash).jpg", "CC0 1.0", CC0),
    "redes": ("Puertos de un conmutador con cables Ethernet conectados", "Raysonho",
              "EthernetSwitch2.jpg", "CC0 1.0", CC0),
    "ia": ("Diagrama de una red neuronal de una sola capa", "Christoph Burgmer",
           "SingleLayerNeuralNetwork_english.png", "CC BY-SA 3.0", "https://creativecommons.org/licenses/by-sa/3.0/"),
    "sql": ("Terminal psql de PostgreSQL", "PostgreSQL Global Development Group y VulcanSphere",
            "PostgreSQL_psql_screenshot.png", "Licencia de PostgreSQL", "https://www.postgresql.org/about/licence/"),
}
ARTICLES = {
    "aws": "cloud", "computacion-nube": "cloud",
    "aplicacion-web-moderna": "web", "introduccion-desarrollo-web": "web",
    "programacion-arquitectura-limpia": "web", "fundamentos-bases-datos": "sql",
    "introduccion-redes": "redes", "inteligencia-artificial": "ia",
}
FRONT = re.compile(r"\A---\r?\n(.*?)\r?\n---(?=\r?\n)", re.S)
HEADER = re.compile(r'<header\b[^>]*\bid="title-block-header"[^>]*>.*?</header>', re.S)
ASSETS = Path(__file__).with_name("editorial_assets")


def install_covers(root, source_paths):
    installed = {}
    for slug, key in ARTICLES.items():
        article = f"posts/{slug}/index.qmd"
        if article not in source_paths:
            continue
        qmd = root / article
        original = qmd.read_text(encoding="utf-8")
        header = FRONT.match(original)
        if header is None or re.search(r"^image\s*:", header[1], re.M):
            continue
        path = f"images/portadas-editoriales/{key}.webp"
        target = root / path
        if target.exists() and not any(existing == path for existing, _ in installed.values()):
            raise GeneratorError("editorial_cover_collision", "La portada coincide con una fuente registrada.")
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(read_file(ASSETS / f"{key}.webp"))
        installed[slug] = (path, digest(read_file(target)))
        alt = COVERS[key][0]
        extra = f'image: "../../{path}"\nimage-alt: {json.dumps(alt, ensure_ascii=False)}\n'
        qmd.write_text(original[:header.end()-3] + extra + original[header.end()-3:], encoding="utf-8")
    return installed


def render_covers(files, installed):
    for path, sha in set(installed.values()):
        if path not in files or digest(read_file(files[path])) != sha:
            raise GeneratorError("invalid_editorial_cover", "No se conservó una portada editorial en la salida.")
    for slug, (path, _) in installed.items():
        page = files.get(f"posts/{slug}/index.html")
        if page is None:
            continue
        html = page.read_text(encoding="utf-8")
        alt, author, source, name, licence = COVERS[ARTICLES[slug]]
        figure = (f'<figure class="historical-cover"><img src="../../{path}" alt="{escape(alt, quote=True)}">'
                  f'<figcaption><a href="{COMMONS}{source}">{escape(author)}</a> · '
                  f'<a href="{licence}">{escape(name)}</a> · Adaptada a WebP</figcaption></figure>')
        updated, inserted = HEADER.subn(lambda match: match[0] + figure, html, count=1)
        if inserted:
            page.write_text(updated, encoding="utf-8")
