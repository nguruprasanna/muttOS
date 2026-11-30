import uuid
from typing import Any

from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.utils import timezone


class AuditSource(models.TextChoices):
    WEB = "WEB"
    ADMIN = "ADMIN"
    API = "API"
    FIELD = "FIELD"
    WHATSAPP = "WHATSAPP"
    SYSTEM = "SYSTEM"
    PAYMENT_WEBHOOK = "PAYMENT_WEBHOOK"


class ActorType(models.TextChoices):
    USER = "USER"
    SYSTEM = "SYSTEM"
    ANONYMOUS = "ANONYMOUS"
    INTEGRATION = "INTEGRATION"


class ImmutableAuditEventError(RuntimeError):
    pass


class AuditEvent(models.Model):
    """Append-only record of who did what, when, where.

    Immutability is enforced three times: here, by a database trigger, and by the runtime
    role lacking UPDATE/DELETE privileges. ``safe_metadata`` must never contain secrets,
    personal data beyond identifiers, or sensitive content such as complaint text –
    ``apps.audit.service.record`` redacts known-sensitive keys defensively.

    ``tenant_id`` is a plain UUID (no FK) so history survives any tenant lifecycle and
    rows can never be cascaded away. NULL means a platform-level event.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant_id = models.UUIDField(null=True, blank=True)
    actor_type = models.CharField(max_length=16, choices=ActorType.choices)
    actor_id = models.CharField(max_length=64, blank=True)
    request_id = models.CharField(max_length=64, blank=True)
    source = models.CharField(max_length=20, choices=AuditSource.choices)
    action = models.CharField(max_length=100)
    object_type = models.CharField(max_length=100, blank=True)
    object_id = models.CharField(max_length=64, blank=True)
    timestamp = models.DateTimeField(default=timezone.now)
    safe_metadata = models.JSONField(default=dict, blank=True, encoder=DjangoJSONEncoder)

    class Meta:
        ordering = ["-timestamp"]
        indexes = [
            models.Index(fields=["tenant_id", "-timestamp"]),
            models.Index(fields=["object_type", "object_id"]),
        ]

    def __str__(self) -> str:
        return f"{self.timestamp:%Y-%m-%d %H:%M} {self.action}"

    def save(self, *args: Any, **kwargs: Any) -> None:
        if not self._state.adding:
            raise ImmutableAuditEventError("Audit events cannot be modified")
        super().save(*args, **kwargs)

    def delete(self, *args: Any, **kwargs: Any) -> Any:
        raise ImmutableAuditEventError("Audit events cannot be deleted")
