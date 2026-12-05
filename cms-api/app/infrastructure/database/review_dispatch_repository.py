"""Bloqueo y lectura durable de los encargos de revisión."""

from datetime import datetime
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.infrastructure.database.models import ReviewReportModel, ReviewRequestModel
from app.schemas.review import ReviewReportSchema


class ReviewDispatchRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def now(self) -> datetime:
        return self._session.connection().execute(select(func.clock_timestamp())).scalar_one()

    def next_due(self) -> ReviewRequestModel | None:
        review = ReviewRequestModel
        due = func.coalesce(review.next_attempt_at, review.requested_at)
        now = func.statement_timestamp()
        return self._session.scalar(
            select(review)
            .where(
                review.dispatch_status == "pending",
                or_(review.completed_at.is_(None), review.pending_report.is_not(None), review.analysis_attempts > 0),
                or_(review.lease_until.is_(None), review.lease_until <= now),
                or_(review.invalidated_at.is_not(None), due <= now),
            )
            .order_by(due, review.request_id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )

    def leased(self, request_id: UUID, token: UUID) -> ReviewRequestModel | None:
        review = ReviewRequestModel
        row = self._session.scalar(
            select(review).where(review.request_id == request_id, review.dispatch_status == "pending",
                                 review.lease_token == token).with_for_update()
        )
        # Medir después de esperar por la fila. Un lease vencido no puede finalizar.
        return row if row is not None and row.lease_until > self.now() else None

    def has_accepted_report(self, request: ReviewRequestModel) -> bool:
        if request.completed_at is None or request.pending_report is None:
            return False
        report = self._session.scalar(select(ReviewReportModel).where(
            ReviewReportModel.request_id == request.request_id,
            ReviewReportModel.document_id == request.document_id,
        ))
        if report is None or str(report.report_id) != request.pending_report.get("report_id"):
            return False
        try:
            return (ReviewReportSchema.model_validate(report).model_dump(mode="json", exclude_none=True)
                    == request.pending_report)
        except ValidationError:
            return False
