"""Persistencia transaccional específica de las revisiones editoriales."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.infrastructure.database.idempotency_repository import SQLAlchemyIdempotencyRepository
from app.infrastructure.database.models import ReviewReportModel, ReviewRequestModel


class SQLAlchemyReviewRepository(SQLAlchemyIdempotencyRepository):
    def active_request(self, document_id: UUID) -> ReviewRequestModel | None:
        return self._session.scalar(select(ReviewRequestModel).where(
            ReviewRequestModel.document_id == document_id, ReviewRequestModel.invalidated_at.is_(None),
        ))

    def create_request(self, review: ReviewRequestModel) -> None:
        self._session.add(review)

    def get_request(self, request_id: UUID) -> ReviewRequestModel | None:
        return self._session.get(ReviewRequestModel, request_id)

    def get_report(self, report_id: UUID) -> ReviewReportModel | None:
        return self._session.get(ReviewReportModel, report_id)

    def add_report(self, report_id: UUID, review: ReviewRequestModel, findings: list, audited_at: datetime) -> bool:
        statement = insert(ReviewReportModel).values(
            report_id=report_id, request_id=review.request_id, document_id=review.document_id,
            findings=findings, audited_at=audited_at,
        )
        result = self._session.scalar(statement.on_conflict_do_nothing().returning(ReviewReportModel.report_id))
        return result is not None
