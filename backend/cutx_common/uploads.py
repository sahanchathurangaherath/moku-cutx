"""Safe upload validation helpers for CSV/tabular imports."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from django.conf import settings
from rest_framework.exceptions import ValidationError

ALLOWED_CSV_EXTENSIONS = frozenset({".csv", ".txt"})
ALLOWED_CSV_CONTENT_TYPES = frozenset(
    {
        "",
        "text/csv",
        "application/csv",
        "text/plain",
        "application/vnd.ms-excel",
        "application/octet-stream",
    }
)


def validate_and_read_csv_upload(uploaded_file: Any, *, max_bytes: int | None = None) -> bytes:
    """
    Validate file extension, MIME type, and size BEFORE reading bytes into memory.
    Raises DRF ValidationError (HTTP 400) on disallowed type or oversized payload.
    """
    limit = max_bytes if max_bytes is not None else int(getattr(settings, "CSV_UPLOAD_MAX_BYTES", 10 * 1024 * 1024))

    name = str(getattr(uploaded_file, "name", "") or "")
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED_CSV_EXTENSIONS:
        raise ValidationError(
            {
                "code": "INVALID_UPLOAD_TYPE",
                "detail": f"Unsupported file extension '{ext or '(none)'}'. Allowed: .csv, .txt.",
            }
        )

    content_type = str(getattr(uploaded_file, "content_type", "") or "").split(";", 1)[0].strip().lower()
    if content_type not in ALLOWED_CSV_CONTENT_TYPES:
        raise ValidationError(
            {
                "code": "INVALID_UPLOAD_TYPE",
                "detail": f"Unsupported content type '{content_type}'. Expected text/csv.",
            }
        )

    declared_size = getattr(uploaded_file, "size", None)
    if declared_size is not None and declared_size > limit:
        raise ValidationError(
            {
                "code": "UPLOAD_TOO_LARGE",
                "detail": f"Uploaded file exceeds maximum allowed size of {limit} bytes.",
            }
        )

    data = uploaded_file.read(limit + 1)
    if len(data) > limit:
        raise ValidationError(
            {
                "code": "UPLOAD_TOO_LARGE",
                "detail": f"Uploaded file exceeds maximum allowed size of {limit} bytes.",
            }
        )
    return data
