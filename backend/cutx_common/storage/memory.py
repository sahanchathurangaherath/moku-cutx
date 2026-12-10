"""In-memory object storage driver for local development and pytest (forbidden in production)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from cutx_common.storage.interface import (
    ObjectMetadata,
    PresignedDownloadResult,
    PresignedUploadResult,
)


class MemoryObjectStorageService:
    """In-memory object storage fake matching CloudflareR2StorageService's contract."""

    def __init__(self) -> None:
        self._objects: dict[str, ObjectMetadata] = {}

    def put_mock_object(
        self,
        storage_key: str,
        *,
        content_length: int,
        content_type: str = "application/octet-stream",
        etag: str = "mock-etag-001",
        custom_metadata: dict[str, str] | None = None,
    ) -> None:
        self._objects[storage_key] = ObjectMetadata(
            content_length=content_length,
            content_type=content_type,
            etag=etag,
            custom_metadata=custom_metadata,
        )

    def clear(self) -> None:
        self._objects.clear()

    def create_presigned_upload_url(
        self,
        *,
        storage_key: str,
        content_type: str,
        content_length: int,
        expires_in_seconds: int,
        metadata: dict[str, str] | None = None,
    ) -> PresignedUploadResult:
        return PresignedUploadResult(
            url=f"https://memory-storage.local/upload/{quote(storage_key, safe='/')}",
            method="PUT",
            headers={"Content-Type": content_type},
            expires_at=datetime.now(tz=UTC) + timedelta(seconds=expires_in_seconds),
        )

    def create_presigned_download_url(
        self,
        *,
        storage_key: str,
        expires_in_seconds: int,
        content_disposition: str | None = None,
    ) -> PresignedDownloadResult:
        qs = f"?disposition={quote(content_disposition)}" if content_disposition else ""
        return PresignedDownloadResult(
            url=f"https://memory-storage.local/download/{quote(storage_key, safe='/')}{qs}",
            expires_at=datetime.now(tz=UTC) + timedelta(seconds=expires_in_seconds),
        )

    def head_object(self, storage_key: str) -> ObjectMetadata | None:
        return self._objects.get(storage_key)

    def delete_object(self, storage_key: str) -> None:
        self._objects.pop(storage_key, None)
