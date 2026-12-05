"""Reserva y reproducción de recibos para POST administrativos."""

from dataclasses import asdict, dataclass
from datetime import timedelta
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import BigInteger, cast, func, select
from sqlalchemy.orm import Session

from app.core.exceptions import BusinessRuleViolation, DomainConflict
from app.domain.review import review_hash
from app.infrastructure.database.idempotency_repository import SQLAlchemyIdempotencyRepository


@dataclass(frozen=True)
class IdempotencyKey:
    actor_id: UUID
    value: str


@dataclass(frozen=True)
class IdempotencyReceipt:
    status_code: int
    body: str


class IdempotencyInProgress(DomainConflict):
    """Otra transacción mantiene reservada la clave."""


class PostIdempotency:
    def __init__(self, session: Session, key: IdempotencyKey, route: str, payload: dict, *, method: str = "POST") -> None:
        self._session = session
        self._repository = SQLAlchemyIdempotencyRepository(session)
        self._scope = review_hash([str(key.actor_id), method, route, key.value])
        try:
            self._request_hash = review_hash(payload)
        except ValueError:
            raise BusinessRuleViolation("El cuerpo debe contener valores JSON finitos.") from None

    def replay(self) -> IdempotencyReceipt | None:
        if (existing := self._active_receipt()) is not None:
            return existing
        # Una colisión de los 64 bits del lock solo puede causar un 409 transitorio.
        # Los recibos se identifican por la huella completa, independiente del lock.
        lock_key = int.from_bytes(bytes.fromhex(self._scope[:16]), "big", signed=True)
        if not self._session.scalar(select(func.pg_try_advisory_xact_lock(cast(lock_key, BigInteger)))):
            raise IdempotencyInProgress("Hay una operación en curso con esta Idempotency-Key. Reintenta.")
        # Otra transacción pudo confirmar entre la primera consulta y la reserva.
        return self._active_receipt()

    def _active_receipt(self) -> IdempotencyReceipt | None:
        receipt = self._repository.receipt(self._scope)
        if receipt is None:
            return None
        if receipt.request_hash != self._request_hash:
            raise DomainConflict("Idempotency-Key ya se utilizó con otra solicitud.")
        return IdempotencyReceipt(**receipt.response)

    def save(self, response: BaseModel, *, status_code: int) -> IdempotencyReceipt:
        receipt = IdempotencyReceipt(status_code, response.model_dump_json(by_alias=True))
        now = self._session.connection().scalar(select(func.clock_timestamp()))
        self._repository.save_receipt(self._scope, self._request_hash, now + timedelta(hours=24), asdict(receipt))
        return receipt
