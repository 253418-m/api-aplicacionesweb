"""Worker local recuperable. Ejecutar como proceso separado de la API."""

import argparse
import logging
import sqlite3
from time import sleep
from zipfile import BadZipFile

from .config import Settings
from .contracts import GeneratorError
from .quarto import QuartoBuilder
from .store import Store


logger = logging.getLogger(__name__)


def run_once(store: Store, builder: QuartoBuilder, lease: float) -> bool:
    claim = store.claim(lease)
    if claim is None:
        return False
    try:
        manifest, archive = builder.build(claim)
    except GeneratorError as error:
        store.fail(claim, error)
        logger.warning("build=%s error=%s", claim.build_id, error.code)
    except (ValueError, BadZipFile):
        store.fail(claim, GeneratorError("invalid_build_data", "La salida o la entrada no se pudo interpretar."))
        logger.warning("build=%s error=invalid_build_data", claim.build_id)
    except OSError:
        store.fail(claim, GeneratorError("filesystem_error", "El workspace no está disponible.", retryable=True))
        logger.warning("build=%s error=filesystem_error", claim.build_id)
    else:
        saved = store.succeed(claim, manifest, archive)
        logger.info("build=%s status=%s", claim.build_id, "SUCCEEDED" if saved else "LEASE_LOST")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Compila encargos Quarto registrados.")
    parser.add_argument("--once", action="store_true", help="Procesa como máximo un encargo.")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        settings = Settings.load()
        store = Store(settings.data_dir)
        builder = QuartoBuilder(settings, store)
    except (ValueError, OSError, sqlite3.Error):
        logger.error("Configuración o persistencia local no disponible.")
        return 1
    try:
        while True:
            try:
                processed = run_once(store, builder, settings.lease)
            except sqlite3.Error:
                logger.error("Persistencia local no disponible.")
                if args.once:
                    return 1
                processed = False
            if args.once:
                return 0
            if not processed:
                sleep(settings.poll)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
