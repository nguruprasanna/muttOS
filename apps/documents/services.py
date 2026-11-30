"""Tenant file storage: choose the backend, store/read/move/delete, keep metadata.

Backend choice for NEW files:
  * Google Drive connected            -> the mutt's Drive
  * Drive access lost (REVOKED/ERROR) -> refuse with "reconnect" (never silently put
                                         files somewhere the mutt does not expect)
  * no Drive / deliberately disconnected -> platform storage (disk in dev, S3 in prod)
Existing files are always read from the backend they were stored in.

DB writes are deliberately NOT wrapped in one transaction around the provider call: a
failure must leave a FAILED record behind (with a non-sensitive error code) even when
the caller's transaction is rolled back by a raised exception.
"""

from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit import service as audit
from apps.integrations.models import IntegrationAccount, IntegrationStatus, Provider
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant

from . import folders
from .backends.base import StorageBackend, StorageError, StorageUnavailable, sha256_hex
from .backends.gdrive import GoogleDriveStorageBackend
from .backends.local import LocalStorageBackend
from .models import (
    FileSource,
    FileStatus,
    StorageKind,
    StoragePreference,
    StorageTarget,
    StoredFile,
)


def drive_backend(
    tenant: Tenant, account: IntegrationAccount, client: Any = None
) -> GoogleDriveStorageBackend:
    return GoogleDriveStorageBackend(
        account, client, root_name=f"{settings.PLATFORM_NAME} – {tenant.name}"
    )


def platform_backend(tenant_id: uuid.UUID) -> StorageBackend:
    if settings.PLATFORM_STORAGE == "s3":
        from .backends.s3 import S3CompatibleStorageBackend, make_s3_client

        return S3CompatibleStorageBackend(make_s3_client(), settings.S3_PRIVATE_BUCKET, tenant_id)
    return LocalStorageBackend(Path(settings.PRIVATE_MEDIA_ROOT) / "tenant-files", tenant_id)


def storage_target(tenant: Tenant) -> str:
    """The mutt's choice for new files; without an explicit choice, Drive when connected."""
    with tenant_context(tenant):
        preference = StoragePreference.objects.first()
        account = IntegrationAccount.objects.filter(provider=Provider.GOOGLE_DRIVE).first()
    if preference is not None:
        return str(preference.target)
    if account is not None and account.status != IntegrationStatus.DISCONNECTED:
        return StorageTarget.GOOGLE_DRIVE
    return StorageTarget.SERVER


def set_storage_target(*, actor: Any, tenant: Tenant, target: str) -> None:
    from apps.identity.permissions import require_capability
    from apps.identity.roles import Capability

    require_capability(actor, tenant, Capability.DOCUMENT_MANAGE)
    if target not in StorageTarget.values:
        raise ValueError(target)
    if target == StorageTarget.GOOGLE_DRIVE:
        from apps.integrations.services import connected_account

        if connected_account(tenant) is None:
            raise StorageUnavailable("drive_not_connected")
    _set_target(tenant, target, actor)
    audit.record(
        "document.storage_target_changed", tenant=tenant, actor=actor, metadata={"target": target}
    )


def _set_target(tenant: Tenant, target: str, actor: Any = None) -> None:
    user = actor if getattr(actor, "is_authenticated", False) else None
    with tenant_context(tenant):
        StoragePreference.objects.update_or_create(defaults={"target": target, "updated_by": user})


def backend_for_new_files(tenant: Tenant) -> StorageBackend:
    if storage_target(tenant) == StorageTarget.SERVER:
        return platform_backend(tenant.pk)
    with tenant_context(tenant):
        account = IntegrationAccount.objects.filter(provider=Provider.GOOGLE_DRIVE).first()
    if account is not None and account.status == IntegrationStatus.CONNECTED:
        return drive_backend(tenant, account)
    if account is not None and account.status in (
        IntegrationStatus.REVOKED,
        IntegrationStatus.ERROR,
    ):
        # Never silently put the mutt's files somewhere it did not choose.
        raise StorageUnavailable("drive_access_lost")
    return platform_backend(tenant.pk)


def backend_for_file(tenant: Tenant, stored: StoredFile) -> StorageBackend:
    if stored.backend == StorageKind.GDRIVE:
        with tenant_context(tenant):
            account = IntegrationAccount.objects.filter(provider=Provider.GOOGLE_DRIVE).first()
        if account is None or account.status != IntegrationStatus.CONNECTED:
            raise StorageUnavailable("drive_not_connected")
        return drive_backend(tenant, account)
    return platform_backend(tenant.pk)


def _update(tenant: Tenant, stored: StoredFile, **fields: Any) -> None:
    with tenant_context(tenant):
        for key, value in fields.items():
            setattr(stored, key, value)
        stored.save(update_fields=[*fields, "updated_at"])


def store_file(
    *,
    tenant: Tenant,
    folder_key: str,
    name: str,
    content: bytes,
    mime_type: str,
    actor: Any = None,
    source: str = FileSource.WEB,
    owner_type: str = "",
    owner_id: str = "",
    day: date | None = None,
) -> StoredFile:
    from apps.core.uploads import VIDEO_EXTENSIONS
    from apps.plans.services import check_upload

    folder = folders.resolve(folder_key, day or timezone.localdate())
    folder_path = "/".join(folder)
    digest = sha256_hex(content)
    backend = backend_for_new_files(tenant)
    extension = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    on_server = backend.kind in (StorageKind.LOCAL, StorageKind.S3)

    with tenant_context(tenant), transaction.atomic():
        existing = (
            StoredFile.objects.select_for_update()
            .filter(backend=backend.kind, folder_path=folder_path, sha256=digest)
            .exclude(status=FileStatus.DELETED)
            .first()
        )
        if existing is not None and existing.status == FileStatus.STORED:
            return existing  # duplicate upload: same file already stored here
        # Plan limits (file size; server quota only for files kept on our storage).
        check_upload(
            tenant, len(content), on_server=on_server, is_video=extension in VIDEO_EXTENSIONS
        )
        stored = existing or StoredFile(
            backend=backend.kind,
            folder_key=folder_key,
            folder_path=folder_path,
            name=name[:150],
            mime_type=mime_type,
            size=len(content),
            sha256=digest,
            source=source,
            owner_type=owner_type,
            owner_id=owner_id,
            uploaded_by=actor if getattr(actor, "is_authenticated", False) else None,
        )
        stored.status = FileStatus.PENDING
        stored.attempts += 1
        try:
            with transaction.atomic():
                stored.save()
        except IntegrityError:  # concurrent identical upload won the race
            return StoredFile.objects.get(
                backend=backend.kind,
                folder_path=folder_path,
                sha256=digest,
                status=FileStatus.STORED,
            )

    try:
        obj = backend.put(folder, name, content, mime_type)
    except StorageError as exc:
        _update(tenant, stored, status=FileStatus.FAILED, error_code=exc.code)
        audit.record(
            "document.store_failed",
            obj=stored,
            tenant=tenant,
            actor=actor,
            metadata={"code": exc.code, "backend": backend.kind},
        )
        raise
    _update(
        tenant,
        stored,
        status=FileStatus.STORED,
        provider_file_id=obj.provider_file_id,
        error_code="",
    )
    audit.record(
        "document.stored",
        obj=stored,
        tenant=tenant,
        actor=actor,
        metadata={"folder": folder_path, "size": obj.size, "backend": backend.kind},
    )
    return stored


def get_file(tenant: Tenant, file_id: Any) -> StoredFile | None:
    with tenant_context(tenant):
        return StoredFile.objects.filter(pk=file_id).exclude(status=FileStatus.DELETED).first()


def read_file(*, tenant: Tenant, stored: StoredFile, actor: Any = None) -> bytes:
    content = backend_for_file(tenant, stored).get(stored.provider_file_id)
    audit.record("document.downloaded", obj=stored, tenant=tenant, actor=actor)
    return content


def delete_file(*, tenant: Tenant, stored: StoredFile, actor: Any = None) -> None:
    if stored.status == FileStatus.STORED:
        backend_for_file(tenant, stored).delete(stored.provider_file_id)
    _update(tenant, stored, status=FileStatus.DELETED)
    audit.record("document.deleted", obj=stored, tenant=tenant, actor=actor)


def move_file(*, tenant: Tenant, stored: StoredFile, folder_key: str, actor: Any = None) -> None:
    folder = folders.resolve(folder_key, timezone.localdate())
    obj = backend_for_file(tenant, stored).move(stored.provider_file_id, folder)
    _update(
        tenant,
        stored,
        folder_key=folder_key,
        folder_path="/".join(folder),
        provider_file_id=obj.provider_file_id,
    )
    audit.record(
        "document.moved", obj=stored, tenant=tenant, actor=actor, metadata={"to": "/".join(folder)}
    )


def list_files(tenant: Tenant) -> list[StoredFile]:
    with tenant_context(tenant):
        return list(
            StoredFile.objects.exclude(status=FileStatus.DELETED).select_related("uploaded_by")
        )
