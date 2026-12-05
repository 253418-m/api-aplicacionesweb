"""Punto de entrada del proceso de revisión editorial."""

import argparse
import asyncio
import logging

import httpx2
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.core.review_worker_config import ReviewWorkerSettings
from app.infrastructure.review_http import ReviewHTTP
from app.services.review_dispatch import ReviewDispatcher


logger = logging.getLogger(__name__)


async def run(settings: ReviewWorkerSettings, *, once: bool) -> int:
    from app.infrastructure.database.session import SessionLocal

    async with httpx2.AsyncClient(trust_env=False, follow_redirects=False,
                                  timeout=settings.review_http_timeout_seconds) as client:
        worker = ReviewDispatcher(SessionLocal, settings, ReviewHTTP(settings, client))
        while True:
            try:
                worked = await worker.run_once()
            except SQLAlchemyError:
                logger.warning("review_dispatch database_unavailable")
                if once:
                    return 1
                worked = False
            if once:
                return 0
            if not worked:
                await asyncio.sleep(settings.review_poll_seconds)


def main() -> int:
    parser = argparse.ArgumentParser(description="Despacha solicitudes editoriales de revisión.")
    parser.add_argument("--once", action="store_true", help="Procesa como máximo una etapa y sale.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    try:
        settings = ReviewWorkerSettings()
        if not settings.review_worker_enabled:
            logger.error("Activa REVIEW_WORKER_ENABLED explícitamente para iniciar el despacho.")
            return 2
        return asyncio.run(run(settings, once=args.once))
    except (ValidationError, RuntimeError):
        logger.error("Configuración inválida del worker o del Core.")
        return 2
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
