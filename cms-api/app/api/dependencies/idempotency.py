"""Contexto autenticado de la cabecera opcional de idempotencia."""

from typing import Annotated

from fastapi import Depends, Header, HTTPException, Request

from app.api.dependencies.auth import get_current_admin
from app.infrastructure.database.models import AdminUserModel
from app.services.idempotency import IdempotencyKey


def get_idempotency_key(
    request: Request,
    admin: Annotated[AdminUserModel, Depends(get_current_admin)],
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=128,
                                     pattern=r"^[!-~]+$")] = None,
) -> IdempotencyKey | None:
    if len(request.headers.getlist("Idempotency-Key")) > 1:
        raise HTTPException(422, "Envía una sola cabecera Idempotency-Key.")
    return IdempotencyKey(admin.user_id, key) if key is not None else None
