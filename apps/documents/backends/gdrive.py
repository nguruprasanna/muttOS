"""Google Drive storage in the MUTT'S OWN Google account (scope: drive.file – the app
sees only files it created). Files are trashed rather than deleted, so the mutt can
recover them from Drive for 30 days."""

from __future__ import annotations

import contextlib
import json
import uuid
from typing import Any

from apps.integrations import google
from apps.integrations.models import IntegrationAccount

from .base import (
    HealthStatus,
    StorageError,
    StorageNotFound,
    StorageQuotaExceeded,
    StorageTemporaryError,
    StorageUnavailable,
    StoredObject,
    safe_name,
    sha256_hex,
)

SIMPLE_UPLOAD_LIMIT = 5 * 1024 * 1024
FILE_FIELDS = "id,name,size,mimeType,parents,trashed,appProperties"


def _quote(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


class GoogleDriveStorageBackend:
    kind = "GDRIVE"

    def __init__(
        self,
        account: IntegrationAccount,
        client: google.GoogleClient | None = None,
        root_name: str = "",
    ) -> None:
        self.account = account
        self.client = client or google.GoogleClient()
        self.root_name = root_name or "Mutt platform files"

    # --- plumbing -----------------------------------------------------------------------

    def _call(self, method: str, url: str, **kwargs: Any) -> Any:
        from apps.integrations.services import access_token, mark_revoked

        for attempt in (0, 1):
            try:
                token = access_token(self.account, self.client, force_refresh=attempt == 1)
                return self.client.request(method, url, access_token=token, **kwargs)
            except google.GoogleUnauthorized as exc:
                if attempt == 1:
                    mark_revoked(self.account, "unauthorized")
                    raise StorageUnavailable("unauthorized") from exc
            except google.GoogleAuthRevoked as exc:
                mark_revoked(self.account, exc.code)
                raise StorageUnavailable(exc.code) from exc
            except google.GoogleQuotaExceeded as exc:
                raise StorageQuotaExceeded(exc.code) from exc
            except google.GoogleTemporaryError as exc:
                raise StorageTemporaryError(exc.code) from exc
            except google.GoogleNotFound as exc:
                raise StorageNotFound(exc.code) from exc
            except google.GoogleError as exc:
                raise StorageError(exc.code) from exc
        raise StorageUnavailable("unauthorized")  # pragma: no cover

    def _save_folders(self) -> None:
        self.account.save_in_own_tenant(["root_folder_id", "folder_ids", "updated_at"])

    def _find_or_create_folder(self, name: str, parent: str | None) -> str:
        q = f"name = '{_quote(name)}' and mimeType = '{google.FOLDER_MIME}' and trashed = false"
        if parent:
            q += f" and '{parent}' in parents"
        found = self._call(
            "GET",
            f"{google.DRIVE_URL}/files",
            params={"q": q, "fields": "files(id,name)", "spaces": "drive"},
        ).json()
        if found.get("files"):
            return str(found["files"][0]["id"])
        meta: dict[str, Any] = {"name": name, "mimeType": google.FOLDER_MIME}
        if parent:
            meta["parents"] = [parent]
        return str(
            self._call(
                "POST", f"{google.DRIVE_URL}/files", json=meta, params={"fields": "id"}
            ).json()["id"]
        )

    def ensure_root(self) -> str:
        if not self.account.root_folder_id:
            self.account.root_folder_id = self._find_or_create_folder(self.root_name, None)
            self.account.folder_ids = {}
            self._save_folders()
        return self.account.root_folder_id

    def _folder_id(self, folder: tuple[str, ...], *, retry: bool = True) -> str:
        parent = self.ensure_root()
        path: list[str] = []
        try:
            for segment in (safe_name(p) for p in folder):
                path.append(segment)
                key = "/".join(path)
                cached = self.account.folder_ids.get(key)
                if cached is None:
                    cached = self._find_or_create_folder(segment, parent)
                    self.account.folder_ids[key] = cached
                    self._save_folders()
                parent = cached
        except StorageNotFound:
            # The mutt deleted our folder in Drive: forget the cache and rebuild once.
            if not retry:
                raise
            self.account.root_folder_id, self.account.folder_ids = "", {}
            self._save_folders()
            return self._folder_id(folder, retry=False)
        return parent

    def _folder_path(self, parents: list[str]) -> tuple[str, ...]:
        by_id = {v: k for k, v in self.account.folder_ids.items()}
        for parent in parents:
            if parent in by_id:
                return tuple(by_id[parent].split("/"))
        return ()

    def _object(self, record: dict[str, Any]) -> StoredObject:
        props = record.get("appProperties") or {}
        return StoredObject(
            str(record["id"]),
            str(record.get("name", "")),
            int(record.get("size") or 0),
            str(props.get("sha256", "")),
            str(record.get("mimeType", "")),
            self._folder_path(list(record.get("parents") or [])),
        )

    # --- contract -----------------------------------------------------------------------

    def put(
        self, folder: tuple[str, ...], name: str, content: bytes, mime_type: str
    ) -> StoredObject:
        try:
            return self._put(folder, name, content, mime_type)
        except StorageNotFound:
            # A cached folder was deleted in Drive by the mutt: rebuild folders, retry once.
            self.account.root_folder_id, self.account.folder_ids = "", {}
            self._save_folders()
            return self._put(folder, name, content, mime_type)

    def _put(
        self, folder: tuple[str, ...], name: str, content: bytes, mime_type: str
    ) -> StoredObject:
        digest = sha256_hex(content)
        meta = {
            "name": safe_name(name),
            "parents": [self._folder_id(folder)],
            "mimeType": mime_type,
            "appProperties": {"sha256": digest, "muttos_tenant": str(self.account.tenant_id)},
        }
        if len(content) <= SIMPLE_UPLOAD_LIMIT:
            boundary = uuid.uuid4().hex
            body = (
                (
                    f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
                    f"{json.dumps(meta)}\r\n--{boundary}\r\nContent-Type: {mime_type}\r\n\r\n"
                ).encode()
                + content
                + f"\r\n--{boundary}--".encode()
            )
            record = self._call(
                "POST",
                f"{google.UPLOAD_URL}/files",
                params={"uploadType": "multipart", "fields": FILE_FIELDS},
                content=body,
                headers={"Content-Type": f"multipart/related; boundary={boundary}"},
            ).json()
        else:
            start = self._call(
                "POST",
                f"{google.UPLOAD_URL}/files",
                params={"uploadType": "resumable", "fields": FILE_FIELDS},
                json=meta,
                headers={"X-Upload-Content-Type": mime_type},
            )
            record = self._call(
                "PUT",
                start.headers["Location"],
                content=content,
                headers={"Content-Type": mime_type},
            ).json()
        stored = self._object(record)
        return StoredObject(
            stored.provider_file_id, stored.name, len(content), digest, mime_type, tuple(folder)
        )

    def get(self, provider_file_id: str) -> bytes:
        self.metadata(provider_file_id)  # trashed files count as missing
        return bytes(
            self._call(
                "GET", f"{google.DRIVE_URL}/files/{provider_file_id}", params={"alt": "media"}
            ).content
        )

    def delete(self, provider_file_id: str) -> None:
        with contextlib.suppress(StorageNotFound):  # already gone in Drive
            self._call(
                "PATCH",
                f"{google.DRIVE_URL}/files/{provider_file_id}",
                json={"trashed": True},
                params={"fields": "id"},
            )

    def move(self, provider_file_id: str, folder: tuple[str, ...]) -> StoredObject:
        current = self._call(
            "GET", f"{google.DRIVE_URL}/files/{provider_file_id}", params={"fields": FILE_FIELDS}
        ).json()
        record = self._call(
            "PATCH",
            f"{google.DRIVE_URL}/files/{provider_file_id}",
            json={},
            params={
                "addParents": self._folder_id(folder),
                "removeParents": ",".join(current.get("parents") or []),
                "fields": FILE_FIELDS,
            },
        ).json()
        return self._object(record)

    def metadata(self, provider_file_id: str) -> StoredObject:
        record = self._call(
            "GET", f"{google.DRIVE_URL}/files/{provider_file_id}", params={"fields": FILE_FIELDS}
        ).json()
        if record.get("trashed"):
            raise StorageNotFound("trashed")
        return self._object(record)

    def health_check(self) -> HealthStatus:
        try:
            about = self._call(
                "GET",
                f"{google.DRIVE_URL}/about",
                params={"fields": "user(emailAddress),storageQuota"},
            ).json()
        except StorageError as exc:
            return HealthStatus(False, exc.code)
        quota = about.get("storageQuota", {})
        limit = int(quota["limit"]) if quota.get("limit") else None
        return HealthStatus(True, "google drive", int(quota.get("usage", 0)), limit)
