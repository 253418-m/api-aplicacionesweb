"""Incorpora contexto firmado a las páginas de un artefacto público."""

from base64 import urlsafe_b64encode
from hashlib import sha256
from hmac import digest
from html import escape
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from .contracts import GeneratorError


ARTICLE = re.compile(r"posts/[a-z0-9]+(?:-[a-z0-9]+)*/index\.html")
CONSENT = Path(__file__).with_name("consent.js").read_bytes()
STATIC_PAGES = {
    "index.html": ("personal-landing", "/"),
    "posts/index.html": ("personal-blog", "/posts/"),
    "about.html": ("personal-blog", "/about.html"),
    "proyectos/index.html": ("personal-blog", "/proyectos/"),
    "proyectos/puravida/index.html": ("personal-blog", "/proyectos/puravida/"),
}


def registration():
    origin = os.environ.get("GENERATOR_METRICS_ORIGIN", "")
    if not origin:
        return None
    parsed = urlsplit(origin)
    secret = os.environ.get("METRICS_ROUTE_SECRET", "").encode()
    loopback = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    if (not parsed.hostname or parsed.scheme not in ({"http", "https"} if loopback else {"https"})
            or parsed.path not in {"", "/"} or any(c.isspace() or c in "@\\?#\"'<>" for c in origin)
            or parsed.port == 0 or len(secret) < 32):
        raise ValueError("Configuración analítica inválida.")
    return {"origin": origin.rstrip("/"), "key_digest": sha256(secret).hexdigest()}


def instrument(files, documents, config, admin_url):
    secret = os.environ.get("METRICS_ROUTE_SECRET", "").encode()
    if len(secret) < 32 or sha256(secret).hexdigest() != config["key_digest"]:
        raise GeneratorError("metrics_configuration", "La clave analítica no coincide con la revisión registrada.")
    manifest = {doc.canonical_path.lstrip("/") + "index.html": doc for doc in documents}
    for name, file in files:
        doc = manifest.get(name)
        if doc:
            project, route, document = doc.site_key, doc.canonical_path, str(doc.document_id)
        elif name in STATIC_PAGES:
            project, route = STATIC_PAGES[name]
            document = None
        elif ARTICLE.fullmatch(name):
            project, route, document = "personal-blog", "/" + name.removesuffix("index.html"), None
        else:
            continue
        goal = admin_url if project == "cms-product" else ""
        body = json.dumps({"project": project, "path": route, "document": document, "goal": bool(goal)},
                          separators=(",", ":")).encode()
        encoded = urlsafe_b64encode(body).rstrip(b"=")
        token = encoded.decode() + "." + digest(secret, encoded, sha256).hex()
        script = (f'<script data-beacon="{escape(config["origin"], quote=True)}/v1/beacon.js?v=consent-1" '
                  f'data-project="{project}" data-context="{token}" data-goal="{escape(goal, quote=True)}">')
        html = file.read_bytes()
        body_end = html.lower().rfind(b"</body>")
        if body_end < 0:
            raise GeneratorError("invalid_output", "Falta el cierre del cuerpo HTML para el consentimiento.")
        file.write_bytes(html[:body_end] + script.encode() + CONSENT + b"</script>\n" + html[body_end:])
