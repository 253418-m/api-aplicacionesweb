"""Persistencia compartida de recibos dentro de la transacción del llamador."""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.infrastructure.database.models import ReviewIdempotencyModel


class SQLAlchemyIdempotencyRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def receipt(self, scope: str, now: datetime | None = None) -> ReviewIdempotencyModel | None:
        cutoff = now if now is not None else func.clock_timestamp()
        return self._session.scalar(select(ReviewIdempotencyModel).where(
            ReviewIdempotencyModel.scope_hash == scope, ReviewIdempotencyModel.expires_at > cutoff,
        ))

    def save_receipt(self, scope: str, request_hash: str, expires_at: datetime, response: dict) -> None:
        statement = insert(ReviewIdempotencyModel).values(
            scope_hash=scope, request_hash=request_hash, expires_at=expires_at, response=response,
        )
        self._session.execute(statement.on_conflict_do_update(
            index_elements=[ReviewIdempotencyModel.scope_hash],
            set_={"request_hash": request_hash, "expires_at": expires_at, "response": response},
        ))
