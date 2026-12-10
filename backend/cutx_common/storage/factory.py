"""Factory resolving the configured object storage driver (`r2` vs `memory`)."""

from __future__ import annotations

import os

from django.conf import settings

from cutx_common.storage.cloudflare_r2 import CloudflareR2StorageService
from cutx_common.storage.interface import ObjectStorageProtocol
from cutx_common.storage.memory import MemoryObjectStorageService

_INSTANCE: ObjectStorageProtocol | None = None


def get_object_storage_service() -> ObjectStorageProtocol:
    global _INSTANCE
    if _INSTANCE is not None:
        return _INSTANCE

    allow_memory_in_tests = os.getenv("ALLOW_MEMORY_STORAGE_IN_TESTS", "0").lower() in {"1", "true"}
    default_driver = "memory" if (settings.DEBUG or allow_memory_in_tests) else "r2"
    driver = os.getenv("STORAGE_DRIVER", default_driver).strip().lower()

    if driver not in {"r2", "memory"}:
        raise RuntimeError(f"Invalid STORAGE_DRIVER={driver!r}. Allowed values: 'r2', 'memory'.")

    if driver == "memory":
        if not settings.DEBUG and not allow_memory_in_tests:
            raise RuntimeError("STORAGE_DRIVER=memory is strictly forbidden when DEBUG=False.")
        _INSTANCE = MemoryObjectStorageService()
    else:
        _INSTANCE = CloudflareR2StorageService()
    return _INSTANCE


def reset_object_storage_service() -> None:
    """Reset cached storage singleton (used in tests)."""
    global _INSTANCE
    _INSTANCE = None
