"""Intercambio privado con el generador y consulta administrativa."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
PublicRoute = Annotated[str, StringConstraints(pattern=r"^/posts/[a-z0-9]+(?:-[a-z0-9]+)*/$", max_length=128)]
BuildState = Literal["QUEUED", "RUNNING", "SUCCEEDED", "FAILED"]
DeliveryState = Literal["PENDING", "LIVE", "WITHDRAWN", "FAILED", "SUPERSEDED"]


class WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SourcePolicy(WireModel):
    source_revision: Digest
    reserved_routes: Annotated[list[PublicRoute], Field(max_length=5000)]
    asset_digests: Annotated[dict[str, Digest], Field(max_length=5000)]


class BuildAccepted(WireModel):
    build_id: UUID
    operation_id: UUID
    manifest_revision: int
    status: Literal["QUEUED"]


class RemoteBuild(WireModel):
    build_id: UUID
    operation_id: UUID
    site_key: Literal["personal-blog", "personal-landing", "cms-product"]
    deployment_key: Literal["shared-quarto"]
    source_revision: Digest
    manifest_revision: int
    status: BuildState
    attempts: int
    max_attempts: int
    error_code: str | None
    artifact_sha256: Digest | None
    updated_at: datetime


class ArtifactFile(WireModel):
    path: Annotated[str, StringConstraints(min_length=1, max_length=420)]
    size: Annotated[int, Field(strict=True, ge=0, le=20 * 1024 * 1024)]
    sha256: Digest


class RemoteArtifact(WireModel):
    build_id: UUID
    source_revision: Digest
    manifest_revision: int
    archive_sha256: Digest
    files: Annotated[list[ArtifactFile], Field(min_length=1, max_length=5000)]


class ActiveRelease(WireModel):
    operation_id: UUID
    revision: Annotated[int, Field(strict=True, gt=0)]
    sha256: Digest

    @property
    def directory(self) -> str:
        return f"{self.revision:020d}-{self.operation_id}"


class DeliveryStatus(WireModel):
    operation_id: UUID
    document_id: UUID
    action: Literal["publish", "withdraw"]
    deployment_key: Literal["shared-quarto"]
    manifest_revision: int
    public_revision: int
    public_operation_id: UUID | None
    build_id: UUID | None
    build_state: BuildState | None
    delivery_state: DeliveryState
    editorial_status: Literal["PUBLICADO", "ARCHIVADO"]
    artifact_sha256: Digest | None
    error_code: str | None
    updated_at: datetime
    retry_available: bool = False
    delivery_seconds: float | None = Field(default=None, exclude_if=lambda value: value is None)


class DeliveryListItem(DeliveryStatus):
    site_key: Literal["personal-blog", "personal-landing", "cms-product"]
    title: str


class DeliveryList(WireModel):
    items: list[DeliveryListItem]
