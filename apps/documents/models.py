import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.tenants.models import TenantOwnedModel


class StorageKind(models.TextChoices):
    LOCAL = "LOCAL", _("Platform storage (disk)")
    S3 = "S3", _("Platform storage")
    GDRIVE = "GDRIVE", _("Your Google Drive")


class FileStatus(models.TextChoices):
    PENDING = "PENDING", _("Saving…")
    STORED = "STORED", _("Saved")
    FAILED = "FAILED", _("Not saved")
    DELETED = "DELETED", _("Deleted")


class FileSource(models.TextChoices):
    WEB = "WEB", _("Uploaded on the website")
    FIELD = "FIELD", _("Field visit")
    CMS = "CMS", _("Website media copy")
    WHATSAPP = "WHATSAPP", _("WhatsApp")
    SYSTEM = "SYSTEM", _("System")


class StoredFile(TenantOwnedModel):
    """Metadata for a file held by a storage backend. The bytes live in the backend
    (the mutt's Google Drive or platform storage); PostgreSQL holds the facts."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    backend = models.CharField(max_length=8, choices=StorageKind.choices)
    provider_file_id = models.CharField(max_length=512, blank=True)
    folder_key = models.CharField(max_length=32)
    folder_path = models.CharField(max_length=300)
    name = models.CharField(max_length=150)
    mime_type = models.CharField(max_length=100)
    size = models.PositiveBigIntegerField(default=0)
    sha256 = models.CharField(max_length=64)
    status = models.CharField(max_length=8, choices=FileStatus.choices, default=FileStatus.PENDING)
    error_code = models.CharField(max_length=64, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    source = models.CharField(max_length=10, choices=FileSource.choices, default=FileSource.WEB)
    owner_type = models.CharField(max_length=100, blank=True)  # e.g. cms.tenantimage
    owner_id = models.CharField(max_length=64, blank=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            # Duplicate uploads (same bytes, same folder, same backend) map to one file.
            models.UniqueConstraint(
                fields=["tenant", "backend", "folder_path", "sha256"],
                condition=~Q(status="DELETED"),
                name="one_live_copy_per_folder",
            ),
        ]
        indexes = [
            models.Index(fields=["tenant", "status"]),
            models.Index(fields=["owner_type", "owner_id"]),
        ]

    def __str__(self) -> str:
        return f"{self.folder_path}/{self.name}"


class StorageTarget(models.TextChoices):
    SERVER = "SERVER", _("Our server")
    GOOGLE_DRIVE = "GOOGLE_DRIVE", _("Your Google Drive")


class StoragePreference(TenantOwnedModel):
    """Where NEW files go. Server storage counts against the mutt's plan; Google Drive
    uses the mutt's own Google space. Website photos/videos are always on the server
    (and copied to Drive when Drive is the choice)."""

    target = models.CharField(
        max_length=16, choices=StorageTarget.choices, default=StorageTarget.SERVER
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["tenant"], name="one_storage_preference")]

    def __str__(self) -> str:
        return self.get_target_display()
