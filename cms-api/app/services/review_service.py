"""Aceptación durable de encargos y dictámenes."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from time import monotonic
from uuid import UUID

from sqlalchemy import event
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from uuid6 import uuid7

from app.core.exceptions import BusinessRuleViolation, DomainConflict, ResourceNotFound
from app.domain.enums import DocumentStatus
from app.domain.review import editorial_data, has_revisable_text, review_hash, review_snapshot
from app.infrastructure.database.document_repository import SQLAlchemyDocumentRepository
from app.infrastructure.database.models import DocumentModel, ReviewRequestModel
from app.infrastructure.database.review_repository import SQLAlchemyReviewRepository
from app.schemas.review import ReviewReportResponse, ReviewReportSchema, SubmitReviewResponse
from app.services.document_service import DocumentStorageUnavailable


def _remaining_ms(deadline: float) -> int:
    remaining = int((deadline - monotonic()) * 1000)
    if remaining <= 0:
        raise DocumentStorageUnavailable("La revisión agotó el plazo de aceptación.")
    return remaining


class ReviewService:
    def __init__(self, session_factory: Callable[[], Session]) -> None:
        self._session_factory = session_factory

    @contextmanager
    def _transaction(self, deadline: float) -> Iterator[tuple[SQLAlchemyDocumentRepository, SQLAlchemyReviewRepository]]:
        _remaining_ms(deadline)
        try:
            with self._session_factory() as session, session.begin():
                connection = session.connection()

                def set_remaining_timeout(_connection, cursor, *_args):
                    cursor.execute("SELECT set_config('statement_timeout', %s, true)",
                                   (str(_remaining_ms(deadline)),))

                event.listen(connection, "before_cursor_execute", set_remaining_timeout)
                try:
                    yield SQLAlchemyDocumentRepository(session), SQLAlchemyReviewRepository(session)
                    session.flush()
                    _remaining_ms(deadline)
                finally:
                    event.remove(connection, "before_cursor_execute", set_remaining_timeout)
        except SQLAlchemyError:
            raise DocumentStorageUnavailable("Servicio de revisión no disponible.") from None

    @staticmethod
    def _check_receipt(reviews: SQLAlchemyReviewRepository, scope: str, payload_hash: str) -> dict | None:
        receipt = reviews.receipt(scope, datetime.now(timezone.utc))
        if receipt is None:
            return None
        if receipt.request_hash != payload_hash:
            raise DomainConflict("Idempotency-Key ya se utilizó con otra solicitud.")
        return receipt.response

    @contextmanager
    def _lock_or_replay(
        self, document_id: UUID, scope: str, payload_hash: str, deadline: float, *, uses_template: bool = False,
    ) -> Iterator[tuple[dict | None, DocumentModel | None, SQLAlchemyDocumentRepository, SQLAlchemyReviewRepository]]:
        with self._transaction(deadline) as (documents, reviews):
            replay = self._check_receipt(reviews, scope, payload_hash)
            document = None
            if replay is None:
                if uses_template:
                    documents.lock_template_catalog()
                # Todas las escrituras editoriales compiten por esta misma fila.
                document = documents.get_by_id(document_id, for_update=True)
                replay = self._check_receipt(reviews, scope, payload_hash)
                if replay is None and document is None:
                    raise ResourceNotFound("Document no encontrado.")
            yield replay, document, documents, reviews

    def submit(self, document_id: UUID, admin_id: UUID, key: str, deadline: float) -> SubmitReviewResponse:
        scope = review_hash([str(admin_id), "submit-review", str(document_id), key])
        payload_hash = review_hash(None)  # La operación no recibe cuerpo.
        with self._lock_or_replay(
            document_id, scope, payload_hash, deadline, uses_template=True,
        ) as (replay, document, documents, reviews):
            if replay is not None:
                return SubmitReviewResponse.model_validate(replay)
            assert document is not None
            if document.status != DocumentStatus.BORRADOR:
                raise DomainConflict("Solo un BORRADOR puede enviarse a revisión.")
            template = documents.get_templates({document.template_id}).get(document.template_id)
            if template is None or template.target_type != document.content_type:
                raise BusinessRuleViolation("La Template no coincide con el content_type del Document.")
            if template.retired_at is not None:
                raise BusinessRuleViolation("La Template está retirada.")
            editorial = editorial_data(document)
            snapshot = review_snapshot(editorial)
            if not has_revisable_text(snapshot):
                raise BusinessRuleViolation("El lienzo carece de contenido textual revisable.")
            now = datetime.now(timezone.utc)
            review = ReviewRequestModel(
                request_id=uuid7(), document_id=document_id, editorial_version=review_hash(editorial),
                snapshot=snapshot, requested_at=now,
            )
            reviews.create_request(review)
            document.status = DocumentStatus.EN_REVISION
            document.updated_at = now
            response = SubmitReviewResponse(document_id=document_id, status=DocumentStatus.EN_REVISION,
                                            request_id=review.request_id, editorial_version=review.editorial_version)
            reviews.save_receipt(scope, payload_hash, now + timedelta(hours=1), response.model_dump(mode="json"))
            return response

    def receive(
        self, document_id: UUID, request_id: UUID, version: str, report: ReviewReportSchema, key: str, deadline: float,
    ) -> ReviewReportResponse:
        # Identidad estable para el único servicio habilitado, incluso si rota su token.
        scope = review_hash(["review-service", "review-report", str(document_id), key])
        payload = report.model_dump(mode="json", exclude_none=True)
        payload_hash = review_hash([str(request_id), version, payload])
        with self._lock_or_replay(document_id, scope, payload_hash, deadline) as (replay, document, _, reviews):
            if replay is not None:
                return ReviewReportResponse.model_validate(replay)
            assert document is not None
            review = reviews.get_request(request_id)
            if review is None or review.document_id != document_id or review.editorial_version != version:
                raise DomainConflict("El dictamen no corresponde a la solicitud y versión indicadas.")
            original = reviews.get_report(report.report_id)
            now = datetime.now(timezone.utc)
            if original is not None:
                if original.request_id != request_id or review.completed_at is None or (
                    ReviewReportSchema.model_validate(original).model_dump(mode="json", exclude_none=True) != payload
                ):
                    raise DomainConflict("report_id ya se utilizó con otro dictamen.")
                completed_at = review.completed_at
            else:
                if (document.status != DocumentStatus.EN_REVISION or review.invalidated_at is not None
                        or review.completed_at is not None or version != review_hash(editorial_data(document))):
                    raise DomainConflict("La solicitud de revisión ya no admite dictámenes nuevos.")
                reviewed_blocks = {fragment["block_id"] for fragment in review.snapshot["fragments"]}
                if any(finding.get("block_id") and finding["block_id"] not in reviewed_blocks
                       for finding in payload["findings"]):
                    raise BusinessRuleViolation("El dictamen hace referencia a un bloque ajeno a la versión revisada.")
                if not reviews.add_report(report.report_id, review, payload["findings"], report.audited_at):
                    raise DomainConflict("El dictamen o la solicitud ya se registraron.")
                review.completed_at = completed_at = now
                document.updated_at = now
            response = ReviewReportResponse(document_id=document_id, status=DocumentStatus.EN_REVISION,
                                            report_id=report.report_id, updated_at=completed_at)
            reviews.save_receipt(scope, payload_hash, now + timedelta(hours=24), response.model_dump(mode="json"))
            return response
