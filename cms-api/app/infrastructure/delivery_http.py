"""Transporte autenticado y acotado al generador, sin redirecciones."""

import asyncio
from uuid import UUID

import httpx2
from pydantic import ValidationError

from app.core.delivery_config import DeliverySettings
from app.schemas.delivery import BuildAccepted, RemoteArtifact, RemoteBuild, SourcePolicy


MAX_ARCHIVE_BYTES = 84 * 1024 * 1024


class DeliveryError(Exception):
    def __init__(self, code: str, *, retryable: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable


class GeneratorHTTP:
    def __init__(self, settings: DeliverySettings, client: httpx2.AsyncClient) -> None:
        self.settings = settings
        self.client = client

    async def _request(self, method: str, path: str, expected: int, *, limit: int,
                       payload: dict | None = None, key: str | None = None) -> bytes:
        headers = {"Authorization": f"Bearer {self.settings.delivery_generator_token.get_secret_value()}",
                   "Accept-Encoding": "identity"}
        if key is not None:
            headers["Idempotency-Key"] = key
        try:
            async with asyncio.timeout(self.settings.delivery_http_timeout_seconds):
                async with self.client.stream(method, self.settings.delivery_generator_url + path,
                                              headers=headers, json=payload) as response:
                    status = response.status_code
                    if status != expected:
                        raise DeliveryError(f"generator_http_{status}",
                                            retryable=status in {408, 425, 429} or 500 <= status < 600)
                    if response.headers.get("content-encoding", "identity").lower() != "identity":
                        raise DeliveryError("generator_invalid_encoding")
                    data = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(data) + len(chunk) > limit:
                            raise DeliveryError("generator_response_too_large")
                        data.extend(chunk)
                    return bytes(data)
        except (httpx2.TimeoutException, TimeoutError):
            raise DeliveryError("generator_timeout", retryable=True) from None
        except httpx2.TransportError:
            raise DeliveryError("generator_transport", retryable=True) from None

    async def _json(self, schema, method: str, path: str, expected: int, **kwargs):
        value = await self._request(method, path, expected, limit=4 * 1024 * 1024, **kwargs)
        try:
            return schema.model_validate_json(value)
        except ValidationError:
            raise DeliveryError("generator_invalid_response") from None

    async def source_policy(self) -> SourcePolicy:
        revision = self.settings.delivery_source_revision
        policy = await self._json(SourcePolicy, "GET", f"/api/v1/sources/{revision}", 200)
        if policy.source_revision != revision:
            raise DeliveryError("generator_source_mismatch")
        return policy

    async def article_inventory(self, adapter):
        path = f"/api/v1/sources/{self.settings.delivery_source_revision}/articles"
        value = await self._request("GET", path, 200, limit=4 * 1024 * 1024)
        try:
            return adapter.validate_json(value)
        except ValidationError:
            raise DeliveryError("generator_invalid_response") from None

    async def submit(self, operation: UUID, payload: dict) -> BuildAccepted:
        result = await self._json(BuildAccepted, "POST", "/api/v1/builds", 202, payload=payload,
                                  key=f"delivery-{operation}")
        if (result.operation_id, result.manifest_revision) != (operation, payload["manifest_revision"]):
            raise DeliveryError("generator_receipt_mismatch")
        return result

    async def status(self, build: UUID, operation: UUID, payload: dict) -> RemoteBuild:
        result = await self._json(RemoteBuild, "GET", f"/api/v1/builds/{build}", 200)
        if (result.build_id, result.operation_id, result.site_key, result.manifest_revision, result.source_revision) != (
            build, operation, payload["site_key"], payload["manifest_revision"], payload["manifest"]["source_revision"]
        ):
            raise DeliveryError("generator_build_mismatch")
        return result

    async def artifact(self, build: UUID, payload: dict, sha: str) -> tuple[RemoteArtifact, bytes]:
        path = f"/api/v1/builds/{build}/artifact"
        manifest = await self._json(RemoteArtifact, "GET", path, 200)
        if (manifest.build_id, manifest.manifest_revision, manifest.source_revision, manifest.archive_sha256) != (
            build, payload["manifest_revision"], payload["manifest"]["source_revision"], sha
        ):
            raise DeliveryError("generator_artifact_mismatch")
        archive = await self._request("GET", path + "/download", 200, limit=MAX_ARCHIVE_BYTES)
        return manifest, archive
