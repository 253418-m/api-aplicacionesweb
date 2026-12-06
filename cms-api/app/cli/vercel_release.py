"""Inspección y exportación de revisiones. Los comandos no cambian el alias remoto."""

import argparse
import asyncio
import json
from pathlib import Path
import re
import sys

import httpx2
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.delivery_config import PUBLICATION_HOLD, SHA256, DeliverySettings
from app.infrastructure.database.models import DeliveryOperation
from app.infrastructure.database.session import SessionLocal
from app.infrastructure.delivery_http import DeliveryError, GeneratorHTTP
from app.infrastructure.local_promotion import LocalPromotion, _sync_directory, _write, validate_source_policy
from app.infrastructure.vercel_release import pack, visible
from app.schemas.delivery import ActiveRelease
from app.services.delivery_queue import lock_destination


def candidate(settings: DeliverySettings, revision: int | None = None, command: str = "stage"):
    if not settings.delivery_public_origin:
        raise DeliveryError("public_origin_required")
    with SessionLocal() as db, db.begin():
        destination = lock_destination(db)
        if destination.binding != settings.binding:
            raise DeliveryError("delivery_binding_changed")
        operation = db.scalar(select(DeliveryOperation).where(
            DeliveryOperation.deployment_key == destination.deployment_key,
            DeliveryOperation.manifest_revision == destination.desired_revision,
        ))
        if (operation is None or operation.delivery_state not in {"PENDING", "LIVE", "WITHDRAWN"}
                or operation.build_state != "SUCCEEDED" or not operation.artifact_sha256
                or operation.manifest_revision < destination.public_revision):
            raise DeliveryError("no_prepared_release")
        release = ActiveRelease(operation_id=operation.operation_id, revision=operation.manifest_revision,
                                sha256=operation.artifact_sha256)
        if revision is not None and revision != release.revision:
            raise DeliveryError("obsolete_release")
        promotion = LocalPromotion(settings.delivery_local_root)
        hold = promotion.root / PUBLICATION_HOLD
        if command == "hold":
            if not hold.exists():
                promotion._check_release(release)
                _write(hold, release.model_dump_json().encode("utf-8"))
                _sync_directory(hold.parent)
            if promotion._read_pointer(hold) != release:
                raise DeliveryError("different_publication_hold")
        if command == "resume":
            if (promotion._read_pointer(hold) != release or promotion.current() != release
                    or destination.public_operation_id != release.operation_id
                    or destination.public_revision != release.revision):
                raise DeliveryError("held_release_not_active")
            hold.unlink()
            _sync_directory(hold.parent)
        return release, operation.payload


def status(settings: DeliverySettings) -> dict:
    promotion = LocalPromotion(settings.delivery_local_root)
    with SessionLocal() as db, db.begin():
        destination = lock_destination(db)
        if destination.binding != settings.binding:
            raise DeliveryError("delivery_binding_changed")
        active = promotion.current()
        try:
            held = promotion._read_pointer(promotion.root / PUBLICATION_HOLD)
        except FileNotFoundError:
            held = None
        return {
            "public_origin": settings.delivery_public_origin,
            "active": active.model_dump(mode="json") if active else None,
            "held": held.model_dump(mode="json") if held else None,
            "desired_revision": destination.desired_revision,
            "public_revision": destination.public_revision,
        }


async def verify(settings, promotion, release, payload, origin, *, report=None, bypass_secret=None):
    origin = settings.public_origin(origin) if origin else settings.delivery_public_origin
    hooks = {}
    if bypass_secret is not None:
        if (origin is None or not re.fullmatch(r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.vercel\.app", origin)):
            raise DeliveryError("invalid_vercel_candidate")
        candidate_url = httpx2.URL(origin)
        if settings.delivery_public_origin and candidate_url == httpx2.URL(settings.delivery_public_origin):
            raise DeliveryError("invalid_vercel_candidate")

        async def add_candidate_header(request):
            if (request.url.scheme, request.url.host, request.url.port) != (
                    candidate_url.scheme, candidate_url.host, candidate_url.port):
                raise DeliveryError("invalid_vercel_candidate")
            request.headers["x-vercel-protection-bypass"] = bypass_secret

        hooks["request"] = [add_candidate_header]
    async with asyncio.timeout(settings.delivery_http_timeout_seconds):
        async with httpx2.AsyncClient(trust_env=False, follow_redirects=False, event_hooks=hooks) as client:
            return await visible(client, origin, promotion, release, payload, report=report)


async def rebind(settings: DeliverySettings, expected_desired: int, expected_public: int) -> None:
    """Adopta un destino externo tras importar una base y cerrar escritores."""
    if settings.app_env != "production" or not settings.delivery_public_origin:
        raise DeliveryError("public_origin_required")
    promotion = LocalPromotion(settings.delivery_local_root)
    promotion.initialize()
    if (promotion.current() is not None or any(promotion.versions.iterdir())
            or (promotion.root / PUBLICATION_HOLD).exists()):
        raise DeliveryError("rebind_requires_empty_target")
    async with httpx2.AsyncClient(trust_env=False, follow_redirects=False,
                                  timeout=settings.delivery_http_timeout_seconds) as client:
        policy = await GeneratorHTTP(settings, client).source_policy()
    validate_source_policy(policy, settings.adopted_slugs)
    with SessionLocal() as db, db.begin():
        dest = lock_destination(db)
        pending = db.scalar(select(DeliveryOperation.operation_id).where(
            DeliveryOperation.deployment_key == dest.deployment_key,
            DeliveryOperation.delivery_state == "PENDING").limit(1))
        if pending or (dest.desired_revision, dest.public_revision) != (expected_desired, expected_public):
            raise DeliveryError("rebind_state_changed")
        if dest.binding is None or dest.binding == settings.binding:
            raise DeliveryError("rebind_requires_historical_binding")
        dest.binding = settings.binding
        dest.reserved_routes = policy.reserved_routes
        dest.asset_digests = policy.asset_digests
        dest.public_revision = 0
        dest.public_operation_id = None


async def rebind_source(settings: DeliverySettings, source: str, expected_revision: int,
                        *, apply: bool) -> ActiveRelease:
    if not settings.delivery_public_origin:
        raise DeliveryError("public_origin_required")
    if not SHA256.fullmatch(source) or source == settings.delivery_source_revision or expected_revision < 1:
        raise DeliveryError("invalid_source_transition")
    target = settings.model_copy(update={"delivery_source_revision": source})
    promotion = LocalPromotion(settings.delivery_local_root)
    async with httpx2.AsyncClient(trust_env=False, follow_redirects=False,
                                  timeout=settings.delivery_http_timeout_seconds) as client:
        old_policy = await GeneratorHTTP(settings, client).source_policy()
        new_policy = await GeneratorHTTP(target, client).source_policy()
    for policy in (old_policy, new_policy):
        validate_source_policy(policy, settings.adopted_slugs)

    with SessionLocal.begin() as db:
        db.execute(text("SET LOCAL lock_timeout = '5s'"))
        dest = lock_destination(db)
        if dest.binding != settings.binding:
            raise DeliveryError("delivery_binding_changed")
        if (dest.public_revision, dest.desired_revision) != (expected_revision, expected_revision):
            raise DeliveryError("rebind_state_changed")
        if db.scalar(select(DeliveryOperation.operation_id).where(
            DeliveryOperation.deployment_key == dest.deployment_key,
            (DeliveryOperation.delivery_state == "PENDING") | (DeliveryOperation.lease_until > func.clock_timestamp()),
        ).limit(1)) is not None:
            raise DeliveryError("rebind_delivery_in_progress")

        try:
            (promotion.root / PUBLICATION_HOLD).lstat()
        except FileNotFoundError:
            pass
        else:
            raise DeliveryError("rebind_publication_held")
        if (dest.reserved_routes is None
                or sorted(dest.reserved_routes) != sorted(old_policy.reserved_routes)
                or dest.asset_digests != old_policy.asset_digests
                or sorted(new_policy.reserved_routes) != sorted(old_policy.reserved_routes)
                or new_policy.asset_digests != old_policy.asset_digests):
            raise DeliveryError("rebind_source_policy_changed")

        release = promotion.current()
        operation = db.get(DeliveryOperation, dest.public_operation_id)
        if (release is None or operation is None or release.operation_id != operation.operation_id
                or operation.deployment_key != dest.deployment_key
                or operation.manifest_revision != expected_revision or release.revision != expected_revision
                or operation.artifact_sha256 != release.sha256 or operation.build_state != "SUCCEEDED"
                or operation.delivery_state not in {"LIVE", "WITHDRAWN"}):
            raise DeliveryError("rebind_active_release_mismatch")
        if not await verify(settings, promotion, release, operation.payload, None):
            raise DeliveryError("rebind_public_release_mismatch")
        if apply:
            dest.binding = target.binding
    return release


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepara o verifica un paquete precompilado de Vercel.")
    modes = parser.add_subparsers(dest="command", required=True)
    modes.add_parser("status")
    stage = modes.add_parser("stage")
    stage.add_argument("--output", required=True, type=Path)
    verify_mode = modes.add_parser("verify")
    verify_mode.add_argument("--origin")
    verify_mode.add_argument("--trace", action="store_true")
    verify_mode.add_argument("--bypass-stdin", action="store_true")
    verify_mode.add_argument("--revision", required=True, type=int)
    inspect_mode = modes.add_parser("check")
    inspect_mode.add_argument("--revision", required=True, type=int)
    for action in ("hold", "resume"):
        modes.add_parser(action).add_argument("--revision", required=True, type=int)
    rebind_mode = modes.add_parser("rebind-import")
    rebind_mode.add_argument("--expected-desired", required=True, type=int)
    rebind_mode.add_argument("--expected-public", required=True, type=int)
    source_mode = modes.add_parser("rebind-source")
    source_mode.add_argument("--to-source", required=True)
    source_mode.add_argument("--expected-revision", required=True, type=int)
    authorization = source_mode.add_mutually_exclusive_group(required=True)
    authorization.add_argument("--dry-run", action="store_true")
    authorization.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        settings = DeliverySettings()
        if args.command == "status":
            print(json.dumps(status(settings)))
            return 0
        if args.command == "rebind-import":
            asyncio.run(rebind(settings, args.expected_desired, args.expected_public))
            print(json.dumps({"public_revision": 0, "desired_revision": args.expected_desired}))
            return 0
        if args.command == "rebind-source":
            release = asyncio.run(rebind_source(settings, args.to_source, args.expected_revision, apply=args.apply))
            print(json.dumps({"mode": "apply" if args.apply else "dry-run",
                              "from_source": settings.delivery_source_revision, "to_source": args.to_source,
                              "active": release.model_dump(mode="json")}))
            return 0
        release, payload = candidate(settings, getattr(args, "revision", None), args.command)
        promo = LocalPromotion(settings.delivery_local_root)
        if args.command == "stage":
            pack(promo, release, args.output.absolute())
        elif args.command == "verify":
            bypass_secret = None
            if args.bypass_stdin:
                if not args.origin:
                    raise DeliveryError("invalid_vercel_candidate")
                bypass_secret = sys.stdin.read(4097)
                if not re.fullmatch(r"[!-~]{1,4096}", bypass_secret):
                    raise DeliveryError("invalid_bypass_secret")
            checks = []
            phase = "candidate" if args.origin else "stable"
            try:
                ready = asyncio.run(verify(settings, promo, release, payload, args.origin,
                                           report=checks.append, bypass_secret=bypass_secret))
            except TimeoutError:
                print(json.dumps({"code": "verification_timeout", "phase": phase, "checks": checks}))
                return 1
            if not ready:
                print(json.dumps({"code": checks[-1]["code"], "phase": phase, "checks": checks}))
                return 1
            if args.trace:
                print(json.dumps({"phase": phase, "checks": checks}), file=sys.stderr)

        print(release.model_dump_json())
        return 0
    except (DeliveryError, OSError, TimeoutError, ValueError, SQLAlchemyError) as error:
        print(json.dumps({"code": error.code if isinstance(error, DeliveryError) else "release_unavailable"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
