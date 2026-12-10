"""Cloudflare R2 (S3-compatible) private object storage implementation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
import os
from typing import Any

import structlog

from cutx_common.storage.interface import (
    ObjectMetadata,
    PresignedDownloadResult,
    PresignedUploadResult,
)

logger = structlog.get_logger("cutx.storage.r2")


class CloudflareR2StorageService:
    """Private Cloudflare R2 storage client using boto3 S3v4 presigned URLs."""

    def __init__(
        self,
        *,
        account_id: str | None = None,
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
        bucket_name: str | None = None,
    ) -> None:
        self.account_id = (account_id if account_id is not None else os.getenv("R2_ACCOUNT_ID", "")).strip()
        self.access_key_id = (
            access_key_id if access_key_id is not None else os.getenv("R2_ACCESS_KEY_ID", "")
        ).strip()
        self.secret_access_key = (
            secret_access_key if secret_access_key is not None else os.getenv("R2_SECRET_ACCESS_KEY", "")
        ).strip()
        self.bucket_name = (
            bucket_name if bucket_name is not None else os.getenv("R2_BUCKET_NAME", "cutx-private-files")
        ).strip()
        self._client: Any = None

    def _get_client(self) -> Any:
        if self._client is None:
            import boto3
            from botocore.config import Config

            endpoint = (
                f"https://{self.account_id}.r2.cloudflarestorage.com"
                if self.account_id
                else "https://auto.r2.cloudflarestorage.com"
            )
            self._client = boto3.client(
                "s3",
                region_name="auto",
                endpoint_url=endpoint,
                aws_access_key_id=self.access_key_id,
                aws_secret_access_key=self.secret_access_key,
                config=Config(signature_version="s3v4"),
            )
        return self._client

    def create_presigned_upload_url(
        self,
        *,
        storage_key: str,
        content_type: str,
        content_length: int,
        expires_in_seconds: int,
        metadata: dict[str, str] | None = None,
    ) -> PresignedUploadResult:
        params: dict[str, Any] = {
            "Bucket": self.bucket_name,
            "Key": storage_key,
            "ContentType": content_type,
            "ContentLength": content_length,
        }
        if metadata:
            params["Metadata"] = metadata

        url = self._get_client().generate_presigned_url(
            ClientMethod="put_object",
            Params=params,
            ExpiresIn=expires_in_seconds,
        )
        return PresignedUploadResult(
            url=url,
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
        params: dict[str, Any] = {
            "Bucket": self.bucket_name,
            "Key": storage_key,
        }
        if content_disposition:
            params["ResponseContentDisposition"] = content_disposition

        url = self._get_client().generate_presigned_url(
            ClientMethod="get_object",
            Params=params,
            ExpiresIn=expires_in_seconds,
        )
        return PresignedDownloadResult(
            url=url,
            expires_at=datetime.now(tz=UTC) + timedelta(seconds=expires_in_seconds),
        )

    def head_object(self, storage_key: str) -> ObjectMetadata | None:
        from botocore.exceptions import ClientError

        try:
            resp = self._get_client().head_object(Bucket=self.bucket_name, Key=storage_key)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            status_code = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if code in {"404", "NotFound", "NoSuchKey"} or status_code == 404:
                return None
            logger.error("r2_head_object_failed", storage_key=storage_key, error=str(exc))
            raise

        etag = resp.get("ETag")
        return ObjectMetadata(
            content_length=int(resp.get("ContentLength") or 0),
            content_type=resp.get("ContentType"),
            etag=etag.replace('"', "") if isinstance(etag, str) else None,
            custom_metadata=resp.get("Metadata") or None,
        )

    def delete_object(self, storage_key: str) -> None:
        try:
            self._get_client().delete_object(Bucket=self.bucket_name, Key=storage_key)
        except Exception as exc:
            logger.error("r2_delete_object_failed", storage_key=storage_key, error=str(exc))
            raise
