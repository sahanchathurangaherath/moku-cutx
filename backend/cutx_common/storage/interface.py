"""Private object storage protocol and data types (Cloudflare R2 / S3-compatible)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class PresignedUploadResult:
    url: str
    method: str  # "PUT"
    headers: dict[str, str]
    expires_at: datetime


@dataclass(frozen=True)
class PresignedDownloadResult:
    url: str
    expires_at: datetime


@dataclass(frozen=True)
class ObjectMetadata:
    content_length: int
    content_type: str | None = None
    etag: str | None = None
    custom_metadata: dict[str, str] | None = None


class ObjectStorageProtocol(Protocol):
    def create_presigned_upload_url(
        self,
        *,
        storage_key: str,
        content_type: str,
        content_length: int,
        expires_in_seconds: int,
        metadata: dict[str, str] | None = None,
    ) -> PresignedUploadResult: ...

    def create_presigned_download_url(
        self,
        *,
        storage_key: str,
        expires_in_seconds: int,
        content_disposition: str | None = None,
    ) -> PresignedDownloadResult: ...

    def head_object(self, storage_key: str) -> ObjectMetadata | None: ...

    def delete_object(self, storage_key: str) -> None: ...
