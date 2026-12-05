"""Configuración explícita del generador y de la promoción local temporal."""

from functools import lru_cache
from pathlib import Path
import re
from tempfile import gettempdir
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.domain.review import review_hash


DEPLOYMENT = "shared-quarto"
PUBLICATION_HOLD = "publication-hold.json"
SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
SHA256 = re.compile(r"[0-9a-f]{64}")


class DeliverySettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", frozen=True, hide_input_in_errors=True)

    delivery_generator_url: str
    delivery_generator_token: SecretStr = Field(repr=False, exclude=True)
    delivery_source_revision: str
    delivery_local_root: Path
    delivery_public_origin: str | None = None
    app_env: str = "development"
    delivery_adopted_slugs: str = ""
    delivery_http_timeout_seconds: float = Field(default=10, gt=0, le=60, allow_inf_nan=False)
    delivery_lease_seconds: float = Field(default=90, gt=0, le=300, allow_inf_nan=False)
    delivery_poll_seconds: float = Field(default=1, gt=0, le=60, allow_inf_nan=False)
    delivery_max_attempts: int = Field(default=5, ge=1, le=12)
    delivery_build_wait_seconds: int = Field(default=900, ge=10, le=86400)

    @field_validator("delivery_generator_url")
    @classmethod
    def origin(cls, value: str) -> str:
        url = urlsplit(value)
        if (url.scheme != "http" or url.hostname not in {"127.0.0.1", "::1"} or url.port in {None, 0}
                or url.path not in {"", "/"} or any(c.isspace() or c in "@?#\\" for c in value)):
            raise ValueError("El generador requiere un origen HTTP literal en loopback con puerto.")
        return value.rstrip("/")

    @field_validator("delivery_generator_token")
    @classmethod
    def token(cls, value: SecretStr) -> SecretStr:
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", value.get_secret_value()):
            raise ValueError("Se requiere un token de servicio opaco base64url.")
        return value

    @field_validator("delivery_public_origin")
    @classmethod
    def public_origin(cls, value: str | None) -> str | None:
        if value is None:
            return None
        url = urlsplit(value)
        if (url.scheme != "https" or not url.hostname or url.port not in {None, 443}
                or url.path not in {"", "/"} or any(c.isspace() or c in "@?#\\" for c in value)):
            raise ValueError("El dominio público debe ser un origen HTTPS.")
        return value.rstrip("/")

    @field_validator("delivery_source_revision")
    @classmethod
    def source(cls, value: str) -> str:
        if not SHA256.fullmatch(value):
            raise ValueError("La revisión de fuentes debe ser SHA-256.")
        return value

    @field_validator("delivery_local_root")
    @classmethod
    def temporary_root(cls, value: Path) -> Path:
        temporary = Path(gettempdir()).resolve()
        if (not value.is_absolute() or ".." in value.parts or value == temporary
                or not value.is_relative_to(temporary) or not value.resolve().is_relative_to(temporary)):
            raise ValueError("La promoción requiere una carpeta dedicada bajo el directorio temporal.")
        return value

    @model_validator(mode="after")
    def limits(self):
        if self.app_env == "production" and not self.delivery_public_origin:
            raise ValueError("La entrega productiva requiere verificar un dominio HTTPS.")
        if self.delivery_lease_seconds <= 3 * self.delivery_http_timeout_seconds:
            raise ValueError("El lease debe superar tres presupuestos HTTP.")
        if any(not SLUG.fullmatch(slug) or len(slug) > 120 for slug in self.adopted_slugs):
            raise ValueError("La lista de slugs adoptados no es válida.")
        return self

    @property
    def adopted_slugs(self) -> frozenset[str]:
        return frozenset(item.strip() for item in self.delivery_adopted_slugs.split(",") if item.strip())

    @property
    def binding(self) -> str:
        identity = [self.delivery_generator_url, self.delivery_generator_token.get_secret_value(),
                    self.delivery_source_revision, str(self.delivery_local_root), sorted(self.adopted_slugs)]
        if self.delivery_public_origin:
            identity.append(self.delivery_public_origin)
        return review_hash(identity)


@lru_cache(maxsize=1)
def get_delivery_settings() -> DeliverySettings | None:
    try:
        return DeliverySettings()
    except (ValidationError, OSError, RuntimeError):
        return None
