"""Empaqueta una revisión verificada y comprueba el dominio público de Vercel."""

from collections.abc import Callable
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory

import httpx2
from pydantic import ValidationError

from app.infrastructure.delivery_http import DeliveryError
from app.infrastructure.local_promotion import LocalPromotion, _inventory, _stat
from app.infrastructure.public_http import IMMUTABLE_MEDIA
from app.schemas.delivery import ActiveRelease, RemoteArtifact


MARKER = "__cms-release.json"


def artifact(promotion: LocalPromotion, release: ActiveRelease):
    site = promotion._check_release(release)
    receipt = site.parent / "manifest.json"
    if _stat(receipt, directory=False).st_size > 4 * 1024 * 1024:
        raise DeliveryError("release_mismatch")
    try:
        manifest = RemoteArtifact.model_validate_json(receipt.read_bytes())
    except ValidationError:
        raise DeliveryError("release_mismatch") from None
    if manifest.manifest_revision != release.revision or manifest.archive_sha256 != release.sha256:
        raise DeliveryError("release_mismatch")
    entries = _inventory(manifest)
    if MARKER in {name.casefold() for name in entries}:
        raise DeliveryError("reserved_release_marker")
    return site, entries


def pack(promotion: LocalPromotion, release: ActiveRelease, output: Path) -> None:
    site, entries = artifact(promotion, release)
    with TemporaryDirectory(prefix=".vercel-stage-", dir=output.parent) as scratch:
        staged = Path(scratch) / "release"
        output_api = staged / ".vercel" / "output"
        static = output_api / "static"
        static.mkdir(parents=True)
        routes = [
            {"src": r"^/__cms-release\.json$", "headers": {"Cache-Control": "no-store"}},
            {"src": r"^/(?:[^?]*(?:/|\.html|(?:listings|search)\.json))?$",
             "headers": {"Cache-Control": "no-cache, must-revalidate"}, "continue": True},
            {"src": "^/" + IMMUTABLE_MEDIA.pattern + "$",
             "headers": {"Cache-Control": "public, max-age=31536000, immutable"}, "continue": True},
        ]
        routes[0].update(dest="/" + MARKER)
        for name, item in sorted(entries.items()):
            source = site / name
            for parent in source.relative_to(site).parents:
                _stat(site / parent, directory=True)
            if _stat(source, directory=False).st_size != item.size:
                raise DeliveryError("release_file_changed")
            content = source.read_bytes()
            if sha256(content).hexdigest() != item.sha256:
                raise DeliveryError("release_file_changed")
            target = static / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            if name == "index.html" or name.endswith("/index.html"):
                route = "/" + name.removesuffix("index.html")
                routes.append({"src": "^" + re.escape(route) + "$", "dest": "/" + name})
        (static / MARKER).write_text(release.model_dump_json(), encoding="utf-8")
        routes.append({"handle": "filesystem"})
        (output_api / "config.json").write_text(json.dumps({"version": 3, "routes": routes}), encoding="utf-8")
        if output.exists() or output.is_symlink():
            raise FileExistsError(output)
        staged.rename(output)


async def visible(client: httpx2.AsyncClient, origin: str, promotion: LocalPromotion,
                  release: ActiveRelease, payload: dict, *,
                  report: Callable[[dict], None] | None = None) -> bool:
    _, entries = artifact(promotion, release)
    canonical = payload["target"]["canonical_path"]
    target = canonical.removeprefix("/") + "index.html"
    checks = {"/": "index.html", "/posts/": "posts/index.html", "/cms/": "cms/index.html",
              canonical: target}
    if "proyectos/index.html" in entries:
        checks["/proyectos/"] = "proyectos/index.html"

    for route, name in [(f"/{MARKER}", MARKER), *checks.items()]:
        marker = name == MARKER
        expected = entries.get(name)
        expected_status = 200 if marker or expected is not None else 404
        expected_marker = release.model_dump_json().encode("utf-8")
        details = {
            "route": route, "expected_http": expected_status,
            "expected_size": len(expected_marker) if marker else expected.size if expected else None,
            "expected_sha256": sha256(expected_marker).hexdigest() if marker else expected.sha256 if expected else None,
            "received_http": None, "received_size": None, "received_sha256": None,
        }
        code = "ok"
        try:
            async with client.stream("GET", origin + route, params={"_cms_revision": str(release.revision)},
                                     headers={"Cache-Control": "no-cache"}) as response:
                details["received_http"] = response.status_code
                if response.status_code != expected_status:
                    code = "http_status_mismatch"
                elif expected_status == 200:
                    digest = sha256()
                    size = 0
                    data = bytearray()
                    limit = 1024 if marker else expected.size
                    async for chunk in response.aiter_bytes():
                        size += len(chunk)
                        digest.update(chunk)
                        if size > limit:
                            code = "body_size_exceeded"
                            details["partial"] = True
                            break
                        if marker:
                            data.extend(chunk)
                    details.update(received_size=size, received_sha256=digest.hexdigest())
                    if code == "ok":
                        if marker:
                            if ActiveRelease.model_validate_json(data) != release:
                                code = "release_marker_mismatch"
                        elif size != expected.size:
                            code = "body_size_mismatch"
                        elif digest.hexdigest() != expected.sha256:
                            code = "body_sha256_mismatch"
        except ValidationError:
            code = "invalid_release_marker"
        except (httpx2.HTTPError, TimeoutError) as error:
            code = "release_transport_error"
            details["exceptions"] = exception_types(error)
        if report is not None:
            report(dict(details, code=code))
        if code != "ok":
            return False
    return True


def exception_types(error: BaseException) -> list[str]:
    types = []
    while error is not None and len(types) < 6:
        types.append(type(error).__name__)
        error = error.__cause__ or error.__context__
    return types
