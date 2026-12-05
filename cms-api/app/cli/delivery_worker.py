"""Proceso de entrega de sitios desde el Core."""

import argparse
import asyncio
import logging

import httpx2
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from app.core.delivery_config import DeliverySettings
from app.infrastructure.delivery_http import DeliveryError, GeneratorHTTP
from app.infrastructure.local_promotion import LocalPromotion
from app.services.delivery_worker import DeliveryWorker


logger = logging.getLogger(__name__)


async def run(settings: DeliverySettings, *, once: bool, verify_only: bool) -> int:
    from app.infrastructure.database.session import SessionLocal

    async with httpx2.AsyncClient(trust_env=False, follow_redirects=False,
                                  timeout=settings.delivery_http_timeout_seconds) as client:
        worker = DeliveryWorker(SessionLocal, settings, GeneratorHTTP(settings, client),
                                LocalPromotion(settings.delivery_local_root))
        await worker.preflight()
        if verify_only:
            return 0
        while True:
            try:
                worked = await worker.run_once()
            except SQLAlchemyError:
                logger.warning("delivery database_unavailable")
                if once:
                    return 1
                worked = False
            if once:
                return 0
            if not worked:
                await asyncio.sleep(settings.delivery_poll_seconds)


def main() -> int:
    parser = argparse.ArgumentParser(description="Despacha y activa entregas locales de sitios.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="Procesa una etapa elegible.")
    mode.add_argument("--verify-only", action="store_true", help="Verifica y registra la configuración local.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    try:
        return asyncio.run(run(DeliverySettings(), once=args.once, verify_only=args.verify_only))
    except (ValidationError, RuntimeError):
        logger.error("Configuración inválida del worker o del Core.")
        return 2
    except DeliveryError as error:
        logger.error("delivery code=%s", error.code)
        return 1
    except (OSError, SQLAlchemyError):
        logger.error("Persistencia o directorio de entrega no disponible.")
        return 1
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
