from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.tenants.models import TenantOwnedModel


class Provider(models.TextChoices):
    GOOGLE_DRIVE = "GOOGLE_DRIVE", _("Google Drive")


class IntegrationStatus(models.TextChoices):
    CONNECTED = "CONNECTED", _("Connected")
    REVOKED = "REVOKED", _("Access lost – reconnect")
    ERROR = "ERROR", _("Not working")
    DISCONNECTED = "DISCONNECTED", _("Disconnected")


class IntegrationAccount(TenantOwnedModel):
    """A tenant's connection to an external provider. Tokens are encrypted with a key
    outside the database and bound to this tenant (apps.core.crypto)."""

    provider = models.CharField(max_length=32, choices=Provider.choices)
    status = models.CharField(
        max_length=16, choices=IntegrationStatus.choices, default=IntegrationStatus.DISCONNECTED
    )
    account_email = models.EmailField(blank=True)
    scopes = ArrayField(models.CharField(max_length=200), default=list, blank=True)
    refresh_token_enc = models.BinaryField(null=True, blank=True, editable=False)
    access_token_enc = models.BinaryField(null=True, blank=True, editable=False)
    access_token_expires_at = models.DateTimeField(null=True, blank=True)
    root_folder_id = models.CharField(max_length=128, blank=True)
    # Logical folder path ("Finance/2026-27/Expenses") -> provider folder id.
    folder_ids = models.JSONField(default=dict, blank=True)
    connected_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    connected_at = models.DateTimeField(null=True, blank=True)
    last_error = models.CharField(max_length=64, blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "provider"], name="one_integration_per_provider"
            )
        ]

    def __str__(self) -> str:
        return f"{self.get_provider_display()} ({self.get_status_display()})"

    def save_in_own_tenant(self, update_fields: list[str] | None = None) -> None:
        """Persist from code that may run outside a request (workers, backends): writes
        always happen inside THIS account's tenant context (RLS + scoping)."""
        from apps.tenants.context import tenant_context

        with tenant_context(self.tenant):
            self.save(update_fields=update_fields)

    def wipe_tokens(self) -> None:
        self.refresh_token_enc = None
        self.access_token_enc = None
        self.access_token_expires_at = None
