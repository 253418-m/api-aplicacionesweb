"""Empaqueta una revisión verificada y comprueba el dominio público de Vercel."""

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
                  release: ActiveRelease, payload: dict) -> bool:
    _, entries = artifact(promotion, release)
    canonical = payload["target"]["canonical_path"]
    target = canonical.removeprefix("/") + "index.html"
    checks = {"/": "index.html", "/posts/": "posts/index.html", "/cms/": "cms/index.html",
              canonical: target}
    if "proyectos/index.html" in entries:
        checks["/proyectos/"] = "proyectos/index.html"
    params = {"_cms_revision": str(release.revision)}
    try:
        async with client.stream("GET", f"{origin}/{MARKER}", params=params,
                                 headers={"Cache-Control": "no-cache"}) as response:
            if response.status_code != 200:
                return False
            response_bytes = bytearray()
            async for data in response.aiter_bytes():
                if len(response_bytes) + len(data) > 1024:
                    return False
                response_bytes.extend(data)
        if ActiveRelease.model_validate_json(response_bytes) != release:
            return False
        for route, name in checks.items():
            expected = entries.get(name)
            async with client.stream("GET", origin + route, params=params,
                                     headers={"Cache-Control": "no-cache"}) as response:
                if expected is None:
                    if response.status_code != 404:
                        return False
                    continue
                if response.status_code != 200:
                    return False
                digest = sha256()
                size = 0
                async for data in response.aiter_bytes():
                    size += len(data)
                    if size > expected.size:
                        return False
                    digest.update(data)
                if size != expected.size or digest.hexdigest() != expected.sha256:
                    return False
    except (httpx2.HTTPError, ValidationError):
        return False
    return True
