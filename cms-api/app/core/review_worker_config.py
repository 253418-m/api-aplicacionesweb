"""Configuración del proceso de despacho, exclusivamente desde el entorno."""

import re
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class ReviewWorkerSettings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", frozen=True, hide_input_in_errors=True)

    review_worker_enabled: bool = False
    editorial_review_enabled: bool = False
    review_agent_url: str | None = None
    review_callback_url: str | None = None
    review_agent_token: SecretStr | None = Field(default=None, repr=False, exclude=True)
    review_callback_token: SecretStr | None = Field(default=None, repr=False, exclude=True)
    review_http_timeout_seconds: Annotated[float, Field(gt=0, le=120)] = 10
    review_lease_seconds: Annotated[float, Field(gt=0, le=300)] = 30
    review_max_attempts: Annotated[int, Field(ge=1, le=12)] = 5
    review_retry_base_seconds: Annotated[float, Field(gt=0, le=3600)] = 2
    review_retry_cap_seconds: Annotated[float, Field(gt=0, le=86400)] = 120
    review_poll_seconds: Annotated[float, Field(gt=0, le=60)] = 1

    @field_validator("review_agent_token", "review_callback_token")
    @classmethod
    def validate_token(cls, token: SecretStr | None) -> SecretStr | None:
        if token is not None and not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", token.get_secret_value()):
            raise ValueError("Se requiere un token de servicio opaco base64url.")
        return token

    @field_validator("review_agent_url", "review_callback_url")
    @classmethod
    def validate_origin(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlsplit(value)
        loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
        if (not parsed.hostname or parsed.scheme not in ({"http", "https"} if loopback else {"https"})
                or any(char.isspace() for char in value) or any(char in value for char in "@?#\\")
                or parsed.path not in {"", "/"} or parsed.port == 0):
            raise ValueError("Se requiere un origen HTTPS, o HTTP en loopback.")
        return value.rstrip("/")

    @model_validator(mode="after")
    def validate_activation(self) -> "ReviewWorkerSettings":
        if not self.review_worker_enabled:
            return self
        if (not self.editorial_review_enabled or not self.review_agent_url or not self.review_callback_url
                or self.review_agent_token is None or self.review_callback_token is None):
            raise ValueError("El despacho requiere integración editorial, dos orígenes y dos tokens.")
        if self.review_agent_token == self.review_callback_token:
            raise ValueError("Los tokens del agente y del callback deben ser distintos.")
        if self.review_lease_seconds <= self.review_http_timeout_seconds:
            raise ValueError("El lease debe durar más que el timeout HTTP.")
        if self.review_retry_cap_seconds < self.review_retry_base_seconds:
            raise ValueError("El tope de espera debe cubrir la espera inicial.")
        return self
