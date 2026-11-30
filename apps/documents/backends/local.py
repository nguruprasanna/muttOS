"""Disk storage for development and single-server installs. Files of each tenant live
under <root>/<tenant_id>/…; ids are relative paths that are re-validated on every use so
an id can never escape the tenant's directory."""

from __future__ import annotations

import mimetypes
import shutil
import uuid
from pathlib import Path

from .base import (
    HealthStatus,
    StorageError,
    StorageNotFound,
    StoredObject,
    safe_name,
    sha256_hex,
)


class LocalStorageBackend:
    kind = "LOCAL"

    def __init__(self, root: Path, tenant_id: uuid.UUID) -> None:
        self.base = (Path(root) / str(tenant_id)).resolve()

    def _path(self, provider_file_id: str) -> Path:
        path = (self.base / provider_file_id).resolve()
        if self.base not in path.parents:
            raise StorageNotFound("File id outside tenant storage")
        return path

    def _segments(self, folder: tuple[str, ...]) -> list[str]:
        return [safe_name(part) for part in folder]

    def put(
        self, folder: tuple[str, ...], name: str, content: bytes, mime_type: str
    ) -> StoredObject:
        relative = Path(*self._segments(folder)) / f"{uuid.uuid4().hex}-{safe_name(name)}"
        path = self._path(str(relative))
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            path.write_bytes(content)
        except OSError as exc:
            raise StorageError(str(exc.errno)) from exc
        return StoredObject(
            str(relative),
            safe_name(name),
            len(content),
            sha256_hex(content),
            mime_type,
            tuple(folder),
        )

    def get(self, provider_file_id: str) -> bytes:
        path = self._path(provider_file_id)
        if not path.is_file():
            raise StorageNotFound(provider_file_id)
        return path.read_bytes()

    def delete(self, provider_file_id: str) -> None:
        path = self._path(provider_file_id)
        if path.is_file():
            path.unlink()

    def move(self, provider_file_id: str, folder: tuple[str, ...]) -> StoredObject:
        source = self._path(provider_file_id)
        if not source.is_file():
            raise StorageNotFound(provider_file_id)
        relative = Path(*self._segments(folder)) / source.name
        target = self._path(str(relative))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(source, target)
        return self.metadata(str(relative))

    def metadata(self, provider_file_id: str) -> StoredObject:
        path = self._path(provider_file_id)
        if not path.is_file():
            raise StorageNotFound(provider_file_id)
        content = path.read_bytes()
        display = path.name.split("-", 1)[-1]
        folder = tuple(path.parent.relative_to(self.base).parts)
        mime = mimetypes.guess_type(display)[0] or "application/octet-stream"
        return StoredObject(
            provider_file_id, display, len(content), sha256_hex(content), mime, folder
        )

    def health_check(self) -> HealthStatus:
        try:
            self.base.mkdir(parents=True, exist_ok=True)
            probe = self.base / ".health"
            probe.write_bytes(b"ok")
            probe.unlink()
        except OSError as exc:
            return HealthStatus(False, f"disk error {exc.errno}")
        usage = shutil.disk_usage(self.base)
        return HealthStatus(True, "local disk", usage.used, usage.total)
