"""Ajustes locales de la API y el worker."""

from dataclasses import dataclass
import math
import os
from pathlib import Path
import re


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    quarto: str = "quarto"
    timeout: float = 120
    lease: float = 150
    poll: float = 1
    attempts: int = 3
    media_dir: Path | None = None
    demo_admin_origin: str = ""

    @classmethod
    def load(cls):
        directory = Path(os.environ.get("GENERATOR_DATA_DIR", ""))
        timeout = float(os.environ.get("GENERATOR_TIMEOUT_SECONDS", "120"))
        lease = float(os.environ.get("GENERATOR_LEASE_SECONDS", "150"))
        poll = float(os.environ.get("GENERATOR_POLL_SECONDS", "1"))
        attempts = int(os.environ.get("GENERATOR_MAX_ATTEMPTS", "3"))
        if (not directory.is_absolute() or not all(map(math.isfinite, (timeout, lease, poll)))
                or not 0 < timeout < lease <= 3600 or not 0 < poll <= 60 or not 1 <= attempts <= 10):
            raise ValueError("Configuración del generador inválida.")
        media_dir = Path(value) if (value := os.getenv("CMS_MEDIA_DIR")) else None
        if media_dir is not None and not media_dir.is_absolute():
            raise ValueError("CMS_MEDIA_DIR requiere una ruta absoluta.")
        demo_admin = os.getenv("GENERATOR_DEMO_ADMIN_ORIGIN", "")
        if demo_admin and not re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}", demo_admin):
            raise ValueError("La URL del CMS de demostración debe estar en loopback.")
        return cls(directory, os.environ.get("GENERATOR_QUARTO", "quarto"), timeout, lease, poll, attempts,
                   media_dir, demo_admin)


def configured_token() -> bytes:
    value = os.environ.get("GENERATOR_TOKEN", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", value):
        raise ValueError("Configura GENERATOR_TOKEN como token base64url de 32 a 256 caracteres.")
    return value.encode("ascii")
