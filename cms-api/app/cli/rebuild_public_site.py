"""Solicita una compilación íntegra del destino local con las versiones editoriales actuales."""

import json
import os

from sqlalchemy import create_engine, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.delivery_config import DeliverySettings
from app.core.exceptions import DomainError
from app.infrastructure.database.models import DocumentModel
from app.services.delivery_queue import DeliveryQueue


def main() -> int:
    try:
        url = make_url(os.environ.get("DATABASE_URL", ""))
        if url.drivername != "postgresql+psycopg" or url.host not in {"127.0.0.1", "::1"} or url.query:
            raise ValueError("Se requiere DATABASE_URL de PostgreSQL en loopback.")
        settings = DeliverySettings()
        engine = create_engine(url, hide_parameters=True)
        with Session(engine) as session, session.begin():
            anchor = session.scalar(select(DocumentModel).where(
                DocumentModel.site_key == "personal-landing", DocumentModel.slug == "inicio",
                DocumentModel.status == "PUBLICADO",
            ).with_for_update())
            if anchor is None:
                raise ValueError("La reconstrucción local requiere una landing profesional publicada.")
            operation = DeliveryQueue(settings).enqueue(session, anchor, action="publish")
            result = {"operation_id": str(operation.operation_id), "revision": operation.manifest_revision}
        print(json.dumps(result))
        return 0
    except (SQLAlchemyError, ValueError, DomainError):
        print("No se pudo encargar la reconstrucción para el destino local indicado.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
