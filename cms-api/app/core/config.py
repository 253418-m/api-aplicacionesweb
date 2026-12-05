"""Configuración central: entorno del proceso sobre el .env local del backend."""

from functools import lru_cache
from pathlib import Path
import re
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict, SettingsError
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    """Valores inmutables; la URL sensible se excluye de repr y serialización."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
        hide_input_in_errors=True,
    )

    app_env: str = "development"
    app_host: str = "127.0.0.1"
    app_port: int = 8000
    database_url: SecretStr = Field(repr=False, exclude=True)
    jwt_secret_key: SecretStr = Field(repr=False, exclude=True)
    jwt_algorithm: Literal["HS256"] = "HS256"
    jwt_access_token_expire_minutes: int = Field(default=30, gt=0)
    editorial_review_enabled: bool = False
    review_callback_token: SecretStr | None = Field(default=None, repr=False, exclude=True)
    cors_allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @field_validator("cors_allowed_origins")
    @classmethod
    def validate_cors_origins(cls, value: str) -> str:
        for origin in (item.strip() for item in value.split(",") if item.strip()):
            parsed = urlsplit(origin)
            if (parsed.scheme not in {"http", "https"} or not parsed.hostname or
                    "*" in parsed.netloc or any(char.isspace() for char in origin) or
                    parsed.username or parsed.password or parsed.path or parsed.query or
                    parsed.fragment or origin == "*"):
                raise ValueError("CORS_ALLOWED_ORIGINS debe contener orígenes HTTP(S) válidos.")
            try:
                parsed.port
            except ValueError:
                raise ValueError("CORS_ALLOWED_ORIGINS contiene un puerto inválido.") from None
        return value

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_allowed_origins.split(",") if origin.strip()]

    @field_validator("jwt_secret_key")
    @classmethod
    def validate_jwt_secret(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value().encode("utf-8")) < 32:
            raise ValueError("JWT_SECRET_KEY debe tener al menos 32 bytes.")
        return value

    @field_validator("review_callback_token")
    @classmethod
    def validate_review_token(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", value.get_secret_value()):
            raise ValueError("REVIEW_CALLBACK_TOKEN debe ser un token opaco base64url de 32 a 256 caracteres.")
        return value

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: SecretStr) -> SecretStr:
        try:
            url = make_url(value.get_secret_value())
        except (ArgumentError, TypeError, ValueError):
            raise ValueError("DATABASE_URL debe ser una URL SQLAlchemy válida.") from None
        if url.drivername != "postgresql+psycopg":
            raise ValueError("DATABASE_URL debe usar el driver postgresql+psycopg.")
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Carga una vez por proceso; reinicia el proceso para releer el .env."""
    try:
        return Settings()
    except ValidationError as error:
        errors = error.errors(include_input=False, include_context=False)
        if any(e["loc"] == ("database_url",) and e["type"] == "missing" for e in errors):
            raise RuntimeError("Define DATABASE_URL en el entorno o en el .env local del backend.") from None
        if any(e["loc"] == ("jwt_secret_key",) and e["type"] == "missing" for e in errors):
            raise RuntimeError("Define JWT_SECRET_KEY en el entorno o en el .env local del backend.") from None
        raise RuntimeError("Configuración inválida; revisa DATABASE_URL, JWT_* y APP_*.") from None
    except (SettingsError, OSError):
        raise RuntimeError("No se pudo cargar la configuración del entorno o del .env local.") from None


def get_database_url() -> str:
    """Devuelve la URL únicamente al consumidor de persistencia, sin imprimirla."""
    return get_settings().database_url.get_secret_value()
