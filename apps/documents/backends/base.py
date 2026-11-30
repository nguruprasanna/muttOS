"""The storage contract every backend implements (Local, S3-compatible, Google Drive).

Domain code never talks to a provider directly: it goes through
apps.documents.services, which picks the tenant's backend and records metadata in
PostgreSQL (StoredFile). Folders are logical paths such as ("Finance", "2026-27",
"Expenses"); each backend maps them to its own structure.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Protocol


class StorageError(Exception):
    """Base class. `code` is a stable, non-sensitive identifier stored on StoredFile."""

    code = "storage_error"
    user_message = "The file could not be stored. Please try again."


class StorageUnavailable(StorageError):
    """Backend cannot be used (e.g. Google access revoked, not configured)."""

    code = "storage_unavailable"
    user_message = "The storage connection is not working. Please reconnect it."


class StorageQuotaExceeded(StorageError):
    code = "storage_quota_exceeded"
    user_message = "Your storage is full. Free up space or upgrade storage, then try again."


class StorageTemporaryError(StorageError):
    """Transient (rate limit, 5xx, network). Safe to retry with backoff."""

    code = "storage_temporary"
    user_message = "The storage service is busy. We will retry automatically."


class StorageNotFound(StorageError):
    code = "storage_not_found"
    user_message = "The file was not found in storage (it may have been deleted there)."


@dataclass(frozen=True)
class StoredObject:
    provider_file_id: str
    name: str
    size: int
    sha256: str
    mime_type: str
    folder: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class HealthStatus:
    ok: bool
    detail: str = ""
    quota_used: int | None = None
    quota_limit: int | None = None


class StorageBackend(Protocol):
    kind: str

    def put(
        self, folder: tuple[str, ...], name: str, content: bytes, mime_type: str
    ) -> StoredObject: ...

    def get(self, provider_file_id: str) -> bytes: ...

    def delete(self, provider_file_id: str) -> None: ...

    def move(self, provider_file_id: str, folder: tuple[str, ...]) -> StoredObject: ...

    def metadata(self, provider_file_id: str) -> StoredObject: ...

    def health_check(self) -> HealthStatus: ...


def sha256_hex(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def safe_name(name: str) -> str:
    """A display/file name with no path components or control characters."""
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(ch for ch in name if ch.isprintable() and ch not in '<>:"|?*').strip(" .")
    return cleaned[:150] or "file"
