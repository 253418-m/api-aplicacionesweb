"""Servidor loopback para artefactos locales promovidos por el Core."""

from http.server import SimpleHTTPRequestHandler
from pathlib import Path
import re
from types import SimpleNamespace
from urllib.parse import urlsplit

from app.infrastructure.delivery_http import DeliveryError
from app.infrastructure.local_promotion import LocalPromotion


IMMUTABLE_MEDIA = re.compile(r"images/media/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\.webp")


class PublicArtifactHandler(SimpleHTTPRequestHandler):
    release_root: Path

    def send_head(self):
        from app.infrastructure.vercel_release import artifact

        promotion = LocalPromotion(self.release_root)
        try:
            release = promotion.current()
            if release is None:
                raise DeliveryError("missing_active_release")
            site, entries = artifact(promotion, release)
        except (DeliveryError, OSError):
            self.send_error(503, "Artefacto pendiente")
            return None
        self.directory = str(site)
        target = Path(self.translate_path(self.path))
        route = urlsplit(self.path)
        self._revision = release.revision
        if target.is_dir():
            if not route.path.endswith("/"):
                return super().send_head()
            target /= "index.html"
        entry = entries.get(target.relative_to(site).as_posix())
        if entry is None:
            self.send_error(404)
            return None
        cache = "public, max-age=31536000, immutable" if IMMUTABLE_MEDIA.fullmatch(entry.path) else "no-cache"
        etag = f'"{entry.sha256}"'
        candidates = (value.strip().removeprefix("W/") for value in self.headers.get("If-None-Match", "").split(","))
        if any(value in {etag, "*"} for value in candidates):
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache)
            self.end_headers()
            return None
        try:
            stream = target.open("rb")
        except OSError:
            self.send_error(404)
            return None
        try:
            self.send_response(200)
            self.send_header("Content-Type", self.guess_type(str(target)))
            self.send_header("Content-Length", str(entry.size))
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", cache)
            self.end_headers()
        except BaseException:
            stream.close()
            raise
        return stream

    def send_error(self, code, message=None, explain=None):
        self._error = True
        super().send_error(code, message, explain)

    def end_headers(self):
        if getattr(self, "_error", False):
            self.send_header("Cache-Control", "no-store")
        if revision := getattr(self, "_revision", None):
            self.send_header("X-CMS-Revision", str(revision))
        super().end_headers()

    def list_directory(self, path):
        self.send_error(404)

    def log_message(self, *_):
        pass
