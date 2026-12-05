"""Cliente HTTP del agente y del callback de revisión."""

import asyncio
from uuid import UUID

import httpx2
from pydantic import UUID7, BaseModel, ConfigDict, ValidationError

from app.core.review_worker_config import ReviewWorkerSettings
from app.schemas.review import ReviewReportResponse, ReviewReportSchema, VersionHash


class ReviewDispatchError(Exception):
    """Código de diagnóstico sin cuerpos remotos ni datos de credenciales."""

    def __init__(self, code: str, *, retryable: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable


class AgentResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review_request_id: UUID7
    document_id: UUID
    editorial_version: VersionHash
    report: ReviewReportSchema


class ReviewHTTP:
    def __init__(self, settings: ReviewWorkerSettings, client: httpx2.AsyncClient) -> None:
        self._settings = settings
        self._client = client

    async def _post(self, stage: str, url: str, headers: dict, payload: dict) -> bytes:
        try:
            async with asyncio.timeout(self._settings.review_http_timeout_seconds):
                async with self._client.stream(
                    "POST", url, headers={**headers, "Accept-Encoding": "identity"}, json=payload,
                ) as response:
                    status = response.status_code
                    if status != 200:
                        raise ReviewDispatchError(f"{stage}_http_{status}",
                                                  retryable=status in {408, 425, 429} or 500 <= status < 600)
                    if response.headers.get("content-encoding", "identity").lower() != "identity":
                        raise ReviewDispatchError(f"{stage}_unsupported_encoding")
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > 2 * 1024 * 1024:
                            raise ReviewDispatchError(f"{stage}_response_too_large")
                        body.extend(chunk)
                    return bytes(body)
        except (httpx2.TimeoutException, TimeoutError):
            raise ReviewDispatchError(f"{stage}_timeout", retryable=True) from None
        except httpx2.TransportError:
            raise ReviewDispatchError(f"{stage}_transport_error", retryable=True) from None

    async def analyze(self, request_id: UUID, document_id: UUID, version: str, snapshot: dict) -> dict:
        token = self._settings.review_agent_token
        assert token is not None
        body = await self._post("agent", f"{self._settings.review_agent_url}/v1/reviews",
                                {"Authorization": f"Bearer {token.get_secret_value()}"},
                                {"review_request_id": str(request_id), "document_id": str(document_id),
                                 "editorial_version": version, "language": "es", "snapshot": snapshot})
        try:
            result = AgentResponse.model_validate_json(body)
        except ValidationError:
            raise ReviewDispatchError("agent_invalid_response") from None
        if (result.review_request_id, result.document_id, result.editorial_version) != (
            request_id, document_id, version,
        ):
            raise ReviewDispatchError("agent_correlation_mismatch")
        allowed_blocks = {block["block_id"] for block in snapshot["fragments"]}
        report = result.report.model_dump(mode="json", exclude_none=True)
        if any(item.get("block_id") and item["block_id"] not in allowed_blocks for item in report["findings"]):
            raise ReviewDispatchError("agent_unknown_block")
        return report

    async def deliver(
        self, request_id: UUID, document_id: UUID, version: str, report: dict, callback_key: str,
    ) -> None:
        token = self._settings.review_callback_token
        assert token is not None
        body = await self._post(
            "callback", f"{self._settings.review_callback_url}/api/v1/documents/{document_id}/review-report",
            {"Authorization": f"Bearer {token.get_secret_value()}", "Idempotency-Key": callback_key,
             "Review-Request-Id": str(request_id), "Review-Version": version}, report,
        )
        try:
            receipt = ReviewReportResponse.model_validate_json(body)
        except ValidationError:
            raise ReviewDispatchError("callback_invalid_receipt") from None
        if str(receipt.report_id) != report["report_id"] or receipt.document_id != document_id:
            raise ReviewDispatchError("callback_correlation_mismatch")
