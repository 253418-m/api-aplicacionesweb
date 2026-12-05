"""Despacha compilaciones y concilia la transición entre SQL y el puntero local."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from uuid6 import uuid7
import httpx2

from app.core.delivery_config import DEPLOYMENT, DeliverySettings
from app.infrastructure.database.models import DeliveryDestination, DeliveryOperation
from app.infrastructure.delivery_http import DeliveryError, GeneratorHTTP
from app.infrastructure.local_promotion import LocalPromotion, validate_source_policy
from app.infrastructure.vercel_release import visible
from app.schemas.delivery import ActiveRelease, SourcePolicy
from app.services.delivery_queue import lock_destination


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Lease:
    operation_id: UUID
    token: UUID
    payload: dict
    build_id: UUID | None
    artifact_sha256: str | None
    created_at: datetime
    policy: SourcePolicy

    @property
    def revision(self) -> int:
        return self.payload["manifest_revision"]


def _now(session: Session) -> datetime:
    return session.scalar(select(func.clock_timestamp()))


def _release(row: DeliveryOperation, now: datetime) -> None:
    row.lease_token = row.lease_until = None
    row.updated_at = now


class DeliveryWorker:
    def __init__(self, sessions: Callable[[], Session], settings: DeliverySettings,
                 http: GeneratorHTTP, promotion: LocalPromotion) -> None:
        self.sessions = sessions
        self.settings = settings
        self.http = http
        self.promotion = promotion

    async def preflight(self) -> None:
        self.promotion.initialize()
        with self.sessions() as session, session.begin():
            destination = lock_destination(session)
            if destination.binding == self.settings.binding:
                return
            if destination.desired_revision:
                raise DeliveryError("delivery_binding_changed")
        policy = await self.http.source_policy()
        validate_source_policy(policy, self.settings.adopted_slugs)
        with self.sessions() as session, session.begin():
            destination = lock_destination(session)
            if destination.binding == self.settings.binding:
                return
            if destination.desired_revision or self.promotion.current() is not None:
                raise DeliveryError("delivery_binding_changed")
            destination.binding = self.settings.binding
            destination.reserved_routes = policy.reserved_routes
            destination.asset_digests = policy.asset_digests

    @staticmethod
    def _record_active(destination: DeliveryDestination, row: DeliveryOperation, now: datetime) -> None:
        destination.public_revision = row.manifest_revision
        destination.public_operation_id = row.operation_id
        row.delivery_state = "WITHDRAWN" if row.action == "withdraw" else "LIVE"
        row.error_code = None
        _release(row, now)

    def _reconcile(self, session: Session, destination: DeliveryDestination) -> None:
        release = self.promotion.current()
        if release is None:
            if destination.public_revision:
                raise DeliveryError("missing_active_release")
            return
        if release.revision == destination.public_revision and release.operation_id == destination.public_operation_id:
            row = session.get(DeliveryOperation, release.operation_id)
            if (row is None or row.deployment_key != DEPLOYMENT or row.manifest_revision != release.revision
                    or row.artifact_sha256 != release.sha256 or row.delivery_state not in {"LIVE", "WITHDRAWN"}):
                raise DeliveryError("unrecognized_active_release")
            return
        if not destination.public_revision < release.revision <= destination.desired_revision:
            raise DeliveryError("active_revision_mismatch")
        row = session.get(DeliveryOperation, release.operation_id, with_for_update=True)
        if (row is None or row.deployment_key != DEPLOYMENT or row.manifest_revision != release.revision
                or row.artifact_sha256 != release.sha256 or row.delivery_state != "PENDING"):
            raise DeliveryError("unrecognized_active_release")
        self._record_active(destination, row, _now(session))
        session.flush()
        logger.info("delivery_reconciled operation_id=%s revision=%s", row.operation_id, row.manifest_revision)

    def _destination(self, session: Session) -> DeliveryDestination:
        destination = lock_destination(session)
        if destination.binding != self.settings.binding:
            raise DeliveryError("delivery_binding_changed")
        self._reconcile(session, destination)
        return destination

    def _claim(self) -> Lease | None:
        with self.sessions() as session, session.begin():
            destination = self._destination(session)
            now = _now(session)
            session.execute(update(DeliveryOperation).where(
                DeliveryOperation.deployment_key == DEPLOYMENT, DeliveryOperation.delivery_state == "PENDING",
                DeliveryOperation.manifest_revision < destination.desired_revision,
            ).values(delivery_state="SUPERSEDED", next_attempt_at=now, updated_at=now,
                     lease_token=None, lease_until=None, error_code=None))
            row = session.scalar(select(DeliveryOperation).where(
                DeliveryOperation.deployment_key == DEPLOYMENT, DeliveryOperation.delivery_state == "PENDING",
                DeliveryOperation.manifest_revision == destination.desired_revision,
                DeliveryOperation.next_attempt_at <= now,
                (DeliveryOperation.lease_until.is_(None) | (DeliveryOperation.lease_until <= now)),
            ).with_for_update())
            if row is None:
                return None
            if row.attempts >= self.settings.delivery_max_attempts:
                row.delivery_state = "FAILED"
                row.error_code = "delivery_lease_expired"
                _release(row, now)
                return None
            row.attempts += 1
            row.lease_token = uuid7()
            row.lease_until = now + timedelta(seconds=self.settings.delivery_lease_seconds)
            row.updated_at = now
            return Lease(row.operation_id, row.lease_token, row.payload, row.build_id, row.artifact_sha256,
                         row.created_at, SourcePolicy(
                             source_revision=self.settings.delivery_source_revision,
                             reserved_routes=destination.reserved_routes, asset_digests=destination.asset_digests,
                         ))

    @staticmethod
    def _leased(session: Session, lease: Lease, now: datetime) -> DeliveryOperation | None:
        return session.scalar(select(DeliveryOperation).where(
            DeliveryOperation.operation_id == lease.operation_id, DeliveryOperation.delivery_state == "PENDING",
            DeliveryOperation.lease_token == lease.token, DeliveryOperation.lease_until > now,
        ).with_for_update())

    def _checkpoint(self, lease: Lease, *, build_id: UUID | None = None, build_state: str | None = None,
                    sha: str | None = None, error: DeliveryError | None = None, awaiting_public=False) -> None:
        with self.sessions() as session, session.begin():
            destination = self._destination(session)
            now = _now(session)
            row = self._leased(session, lease, now)
            if row is None:
                return
            if build_id is not None:
                row.build_id = build_id
            if build_state is not None:
                row.build_state = build_state
            if sha is not None:
                row.artifact_sha256 = sha
            _release(row, now)
            if row.manifest_revision < destination.desired_revision:
                row.delivery_state = "SUPERSEDED"
            elif error is None:
                row.attempts = 0
                row.error_code = None
                waiting = build_id is None and build_state in {"QUEUED", "RUNNING"}
                delay = 15 if awaiting_public else self.settings.delivery_poll_seconds if waiting else 0
                row.next_attempt_at = now + timedelta(seconds=delay)
            else:
                row.error_code = error.code
                if error.retryable and row.attempts < self.settings.delivery_max_attempts:
                    row.next_attempt_at = now + timedelta(seconds=min(60, 2 ** (row.attempts - 1)))
                else:
                    row.delivery_state = "FAILED"
                logger.warning("delivery operation_id=%s state=%s code=%s", row.operation_id,
                               row.delivery_state, row.error_code)

    def _activate(self, lease: Lease) -> None:
        with self.sessions() as session, session.begin():
            destination = self._destination(session)
            now = _now(session)
            row = self._leased(session, lease, now)
            if row is None:
                return
            if row.manifest_revision != destination.desired_revision or row.manifest_revision <= destination.public_revision:
                row.delivery_state = "SUPERSEDED"
                _release(row, now)
                return
            self.promotion.activate(ActiveRelease(operation_id=row.operation_id, revision=row.manifest_revision,
                                                  sha256=row.artifact_sha256))
            self._record_active(destination, row, now)

    async def run_once(self) -> bool:
        lease = self._claim()
        if lease is None:
            return False
        build_state = None
        try:
            if lease.artifact_sha256 is not None:
                if self.settings.delivery_public_origin:
                    release = ActiveRelease(operation_id=lease.operation_id, revision=lease.revision,
                                            sha256=lease.artifact_sha256)
                    try:
                        async with asyncio.timeout(self.settings.delivery_http_timeout_seconds):
                            async with httpx2.AsyncClient(trust_env=False, follow_redirects=False) as client:
                                ready = await visible(client, self.settings.delivery_public_origin,
                                                      self.promotion, release, lease.payload)
                    except TimeoutError:
                        ready = False
                    if not ready:
                        self._checkpoint(lease, awaiting_public=True)
                        return True
                self._activate(lease)
                return True
            if lease.build_id is None:
                receipt = await self.http.submit(lease.operation_id, lease.payload)
                self._checkpoint(lease, build_id=receipt.build_id, build_state=receipt.status)
                return True
            status = await self.http.status(lease.build_id, lease.operation_id, lease.payload)
            build_state = status.status
            if build_state == "FAILED":
                raise DeliveryError("generator_build_failed")
            if build_state == "SUCCEEDED":
                if status.artifact_sha256 is None:
                    raise DeliveryError("generator_missing_artifact")
                manifest, archive = await self.http.artifact(lease.build_id, lease.payload, status.artifact_sha256)
                release = ActiveRelease(operation_id=lease.operation_id, revision=lease.revision,
                                        sha256=manifest.archive_sha256)
                self.promotion.prepare(release, manifest, archive, lease.payload, lease.policy)
                self._checkpoint(lease, build_state=build_state, sha=release.sha256)
            else:
                now = datetime.now(lease.created_at.tzinfo)
                if now - lease.created_at > timedelta(seconds=self.settings.delivery_build_wait_seconds):
                    raise DeliveryError("generator_build_wait_expired")
                self._checkpoint(lease, build_state=build_state)
        except DeliveryError as error:
            self._checkpoint(lease, build_state=build_state, error=error)
        except OSError:
            self._checkpoint(lease, build_state=build_state, error=DeliveryError("delivery_io", retryable=True))
        return True
