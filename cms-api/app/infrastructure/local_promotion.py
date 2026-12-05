"""Entrega de un ZIP verificado a una versión local y activación por puntero."""

from hashlib import sha256
from html.parser import HTMLParser
from io import BytesIO
import json
import os
from pathlib import Path
import posixpath
import re
import stat
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.parse import unquote, urlsplit
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile

from pydantic import ValidationError

from app.core.delivery_config import PUBLICATION_HOLD
from app.infrastructure.delivery_http import MAX_ARCHIVE_BYTES, DeliveryError
from app.schemas.delivery import ActiveRelease, ArtifactFile, RemoteArtifact, SourcePolicy


MAX_UNPACKED = 80 * 1024 * 1024
_SEGMENT = re.compile(r"[\w.-]{1,150}")
_DEVICES = {"con", "prn", "aux", "nul", *(f"{kind}{n}" for kind in ("com", "lpt") for n in "123456789¹²³")}
_PRIVATE = {"cms-api", "cms-admin", "review-agent", "static-sites-generator", "live-preview", "metrics-navigation",
            "infra", ".vercel",
            "design-spec", "referencias-material", ".quarto", "secrets", ".aws", ".ssh"}


def _invalid() -> DeliveryError:
    return DeliveryError("invalid_artifact")


def _parts(path: str) -> list[str]:
    parts = path.split("/")
    for part in parts:
        lower = part.casefold()
        if (not _SEGMENT.fullmatch(part) or part in {".", ".."} or part.endswith(".")
                or lower in _PRIVATE or lower.startswith((".git", ".env", ".generator-"))
                or lower.split(".", 1)[0] in _DEVICES
                or lower.endswith((".pem", ".key", ".pfx", ".p12", ".sqlite", ".sqlite3",
                                   ".qmd", ".ipynb", ".py", ".r", ".yml", ".yaml"))):
            raise _invalid()
    return parts


def validate_source_policy(policy: SourcePolicy, adopted_slugs: frozenset[str]) -> None:
    routes = set(policy.reserved_routes)
    if len(routes) != len(policy.reserved_routes) or "styles.css" not in policy.asset_digests:
        raise DeliveryError("invalid_source_policy")
    if any(f"/posts/{slug}/" in routes for slug in adopted_slugs):
        raise DeliveryError("adopted_route_still_reserved")
    for name in policy.asset_digests:
        if (name != "styles.css" and not name.startswith("images/")
                and not any(name.startswith(route[1:]) for route in routes)):
            raise DeliveryError("invalid_source_policy")
        _parts(name)


def _stat(path: Path, *, directory: bool) -> os.stat_result:
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if not kind(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(
        stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0
    ):
        raise DeliveryError("unsafe_delivery_path")
    return info


def _sync_directory(path: Path) -> None:
    if os.name != "nt":
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _write(path: Path, data: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _inventory(manifest: RemoteArtifact) -> dict[str, ArtifactFile]:
    result = {}
    folded_paths = set()
    directories = {}
    for entry in manifest.files:
        parts = _parts(entry.path)
        folded = entry.path.casefold()
        if folded in folded_paths:
            raise _invalid()
        folded_paths.add(folded)
        for end in range(1, len(parts)):
            directory = "/".join(parts[:end])
            if directories.setdefault(directory.casefold(), directory) != directory:
                raise _invalid()
        result[entry.path] = entry
    if folded_paths.intersection(directories) or sum(entry.size for entry in result.values()) > MAX_UNPACKED:
        raise _invalid()
    return result


def _extract(archive: bytes, manifest: RemoteArtifact, inventory: dict[str, ArtifactFile], target: Path) -> None:
    if len(archive) > MAX_ARCHIVE_BYTES or sha256(archive).hexdigest() != manifest.archive_sha256:
        raise _invalid()
    try:
        with ZipFile(BytesIO(archive)) as zip:
            entries = zip.infolist()
            if len(entries) != len(inventory) or set(zip.namelist()) != set(inventory):
                raise _invalid()
            for item in entries:
                record = inventory[item.filename]
                file_type = stat.S_IFMT(item.external_attr >> 16)
                if (item.orig_filename != item.filename or item.is_dir() or file_type not in {0, stat.S_IFREG}
                        or item.external_attr & 0x400 or item.flag_bits & 1
                        or item.compress_type not in {ZIP_DEFLATED, ZIP_STORED} or item.file_size != record.size):
                    raise _invalid()
                file = target.joinpath(*record.path.split("/"))
                file.parent.mkdir(parents=True, exist_ok=True)
                with zip.open(item) as source:
                    data = source.read(record.size + 1)
                if len(data) != record.size or sha256(data).hexdigest() != record.sha256:
                    raise _invalid()
                _write(file, data)
    except (BadZipFile, EOFError, NotImplementedError, RuntimeError):
        raise _invalid() from None


class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag, attributes):
        if tag == "a":
            self.hrefs.extend(value for name, value in attributes if name == "href" and value)


def _route(href: str, *, origin: str = "/") -> str:
    url = urlsplit(href)
    if url.scheme or url.netloc or not url.path:
        return ""
    path = posixpath.normpath(posixpath.join(origin, unquote(url.path)))
    return path.removesuffix("/index.html").rstrip("/") + "/"


def _verify_site(root: Path, inventory: dict[str, ArtifactFile], payload: dict, policy: SourcePolicy) -> None:
    routes = {doc["canonical_path"] for doc in payload["manifest"]["documents"]}
    adopted = {f"/posts/{slug}/" for slug in payload["manifest"].get("adopted_slugs", [])}
    required_routes = (set(policy.reserved_routes) - adopted) | {route for route in routes if route.startswith("/posts/")}
    pages = {route[1:] + "index.html" for route in required_routes}
    posts = {name for name in inventory if name.startswith("posts/") and name[6:].lower().endswith(".html")}
    project_pages = {route[1:] + "index.html" for route in routes if route.startswith("/proyectos/")}
    projects = {name for name in inventory if name.startswith("proyectos/") and name.endswith(".html")}
    project_catalog = "proyectos/index.html" in inventory
    required = {"index.html", "about.html", "proyectos/puravida/index.html", "listings.json", "search.json"}
    if (posts != pages | {"posts/index.html"} or required - inventory.keys()
            or (project_pages and not project_catalog)
            or projects - {"proyectos/puravida/index.html", "proyectos/index.html"} != project_pages
            or ("cms/index.html" in inventory) != ("/cms/" in routes)):
        raise _invalid()
    withdrawn = adopted - routes
    for path, sha in policy.asset_digests.items():
        if any(path.startswith(route[1:]) for route in withdrawn):
            if path in inventory:
                raise _invalid()
            continue
        if path not in inventory or inventory[path].sha256 != sha:
            raise _invalid()
    try:
        listings = json.loads((root / "listings.json").read_bytes())
        searches = json.loads((root / "search.json").read_bytes())
        listed = {_route(href) for row in listings if row.get("listing") == "/posts/index.html" for href in row["items"]}
        indexed = {_route(row["href"]) for row in searches}
        html = _Links()
        html.feed((root / "posts/index.html").read_text(encoding="utf-8"))
        linked = {_route(href, origin="/posts/") for href in html.hrefs}
        if required_routes - listed or required_routes - linked:
            raise _invalid()
        if project_catalog:
            expected = {f"/{name.removesuffix('index.html')}" for name in project_pages}
            expected.add("/proyectos/puravida/")
            listed_projects = {_route(href) for row in listings if row.get("listing") == "/proyectos/index.html"
                               for href in row["items"]}
            project_links = _Links()
            project_links.feed((root / "proyectos/index.html").read_text(encoding="utf-8"))
            if listed_projects != expected or expected - {_route(href, origin="/proyectos/") for href in project_links.hrefs}:
                raise _invalid()
            listed |= listed_projects
        if payload["action"] == "withdraw":
            withdrawn = payload["target"]["canonical_path"]
            if withdrawn != "/" and withdrawn in listed | linked | indexed:
                raise _invalid()
    except (AttributeError, KeyError, TypeError, ValueError):
        raise _invalid() from None


class LocalPromotion:
    """El consumidor resuelve active.json y sirve únicamente la carpeta www indicada."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.versions = root / "versions"
        self.pointer = root / "active.json"

    def initialize(self) -> None:
        for ancestor in reversed(self.root.parents):
            _stat(ancestor, directory=True)
        self.root.mkdir(exist_ok=True)
        _stat(self.root, directory=True)
        # Una raíz existente solo puede contener archivos del protocolo o staging huérfano.
        if any(child.name not in {"versions", self.pointer.name, PUBLICATION_HOLD} and not child.name.startswith(".active-")
               for child in self.root.iterdir()):
            raise DeliveryError("unexpected_delivery_root")
        self.versions.mkdir(exist_ok=True)
        _stat(self.versions, directory=True)

    @staticmethod
    def _read_pointer(path: Path) -> ActiveRelease:
        if _stat(path, directory=False).st_size > 1024:
            raise DeliveryError("invalid_release_pointer")
        try:
            return ActiveRelease.model_validate_json(path.read_bytes())
        except ValidationError:
            raise DeliveryError("invalid_release_pointer") from None

    def _check_release(self, release: ActiveRelease) -> Path:
        location = self.versions / release.directory
        _stat(self.versions, directory=True)
        _stat(location, directory=True)
        _stat(location / "www", directory=True)
        if self._read_pointer(location / "verified.json") != release:
            raise DeliveryError("release_mismatch")
        return location / "www"

    def current(self) -> ActiveRelease | None:
        _stat(self.root, directory=True)
        try:
            release = self._read_pointer(self.pointer)
        except FileNotFoundError:
            return None
        self._check_release(release)
        return release

    def prepare(self, release: ActiveRelease, manifest: RemoteArtifact, archive: bytes,
                payload: dict, policy: SourcePolicy) -> None:
        _stat(self.versions, directory=True)
        inventory = _inventory(manifest)
        published = self.versions / release.directory
        with TemporaryDirectory(prefix=".stage-", dir=self.versions) as scratch:
            candidate = Path(scratch) / "release"
            site = candidate / "www"
            site.mkdir(parents=True)
            _extract(archive, manifest, inventory, site)
            _verify_site(site, inventory, payload, policy)
            _write(candidate / "manifest.json", manifest.model_dump_json().encode("utf-8"))
            _write(candidate / "verified.json", release.model_dump_json().encode("utf-8"))
            for parent, _, _ in os.walk(candidate, topdown=False):
                _sync_directory(Path(parent))
            try:
                candidate.rename(published)
            except OSError:
                if not published.exists():
                    raise
                self._check_release(release)
            _sync_directory(self.versions)

    def activate(self, release: ActiveRelease) -> None:
        self._check_release(release)
        current = self.current()
        if current == release:
            return
        if current is not None and current.revision >= release.revision:
            raise DeliveryError("obsolete_release")
        filename = None
        try:
            with NamedTemporaryFile(prefix=".active-", dir=self.root, delete=False) as stream:
                filename = Path(stream.name)
                stream.write(release.model_dump_json().encode("utf-8"))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(filename, self.pointer)
            _sync_directory(self.root)
        finally:
            if filename is not None:
                filename.unlink(missing_ok=True)
