"""Despacho en dos etapas con leases y preparación durable del callback."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
from uuid import UUID

from sqlalchemy.orm import Session
from uuid6 import uuid7

from app.core.review_worker_config import ReviewWorkerSettings
from app.infrastructure.database.models import ReviewRequestModel
from app.infrastructure.database.review_dispatch_repository import ReviewDispatchRepository
from app.infrastructure.review_http import ReviewDispatchError, ReviewHTTP


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Lease:
    request_id: UUID
    document_id: UUID
    editorial_version: str
    token: UUID
    snapshot: dict
    report: dict | None
    callback_key: str | None


def _release(row: ReviewRequestModel) -> None:
    row.lease_token = row.lease_until = None


def _terminal(row: ReviewRequestModel, status: str, code: str | None = None) -> None:
    _release(row)
    row.dispatch_status = status
    row.dispatch_error = code
    row.next_attempt_at = None
    logger.info("review_dispatch request_id=%s status=%s code=%s", row.request_id, status, code)


class ReviewDispatcher:
    def __init__(self, sessions: Callable[[], Session], settings: ReviewWorkerSettings, http: ReviewHTTP) -> None:
        self._sessions = sessions
        self._settings = settings
        self._http = http

    @staticmethod
    def _closed(row: ReviewRequestModel, accepted: bool) -> bool:
        if row.completed_at is not None and not accepted:
            _terminal(row, "obsolete", "review_completed_elsewhere")
            return True
        if row.invalidated_at is not None and not accepted:
            _terminal(row, "cancelled", "review_invalidated")
            return True
        return False

    def _take(self, row: ReviewRequestModel, repo: ReviewDispatchRepository) -> Lease | None:
        accepted = repo.has_accepted_report(row)
        if self._closed(row, accepted):
            return None
        stage = "analysis" if row.pending_report is None else "delivery"
        attempts = row.analysis_attempts if stage == "analysis" else row.delivery_attempts
        if attempts >= self._settings.review_max_attempts:
            if accepted:
                _terminal(row, "delivered")
            else:
                _terminal(row, "failed", row.dispatch_error if row.lease_token is None else f"{stage}_lease_expired")
            return None
        if row.lease_token is not None:
            row.dispatch_error = f"{stage}_lease_expired"
        if stage == "analysis":
            row.analysis_attempts += 1
        else:
            row.delivery_attempts += 1
        token = uuid7()
        row.lease_token = token
        row.lease_until = repo.now() + timedelta(seconds=self._settings.review_lease_seconds)
        return Lease(row.request_id, row.document_id, row.editorial_version, token, row.snapshot,
                     row.pending_report, row.callback_key)

    def _retry(self, row: ReviewRequestModel, now: datetime, error: ReviewDispatchError, accepted: bool) -> None:
        attempts = row.analysis_attempts if row.pending_report is None else row.delivery_attempts
        if error.retryable and attempts < self._settings.review_max_attempts:
            delay = min(self._settings.review_retry_cap_seconds,
                        self._settings.review_retry_base_seconds * 2 ** (attempts - 1))
            _release(row)
            row.dispatch_error = error.code
            row.next_attempt_at = now + timedelta(seconds=delay)
            logger.info("review_dispatch request_id=%s retry=%s code=%s", row.request_id, attempts, error.code)
        elif accepted:
            _terminal(row, "delivered")
        else:
            _terminal(row, "failed", error.code)

    def _finish(self, lease: Lease, report: dict | None, error: ReviewDispatchError | None) -> None:
        with self._sessions() as session, session.begin():
            repo = ReviewDispatchRepository(session)
            row = repo.leased(lease.request_id, lease.token)
            if row is None:
                return
            accepted = repo.has_accepted_report(row)
            if self._closed(row, accepted):
                return
            if error is not None:
                self._retry(row, repo.now(), error, accepted)
            elif lease.report is not None:
                if accepted:
                    _terminal(row, "delivered")
                else:
                    _terminal(row, "failed", "callback_not_persisted")
            else:
                assert report is not None
                row.pending_report = report
                row.callback_key = f"review-{report['report_id']}"
                row.next_attempt_at = repo.now()
                row.dispatch_error = None
                _release(row)

    async def run_once(self) -> bool:
        """Procesa una etapa o transición de estado, fuera de HTTP del Core."""
        with self._sessions() as session, session.begin():
            repo = ReviewDispatchRepository(session)
            row = repo.next_due()
            if row is None:
                return False
            lease = self._take(row, repo)
        if lease is None:
            return True

        report = None
        error = None
        try:
            if lease.report is None:
                report = await self._http.analyze(lease.request_id, lease.document_id,
                                                  lease.editorial_version, lease.snapshot)
            else:
                assert lease.callback_key is not None
                await self._http.deliver(lease.request_id, lease.document_id, lease.editorial_version,
                                         lease.report, lease.callback_key)
        except ReviewDispatchError as failure:
            error = failure
        self._finish(lease, report, error)
        return True
