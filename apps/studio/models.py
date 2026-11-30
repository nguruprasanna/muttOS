"""AI Website Studio: the platform team describes a mutt in a chat; the AI proposes four
complete website designs (one per template); the team previews, refines and applies.

Platform-level data (not tenant-owned): it is authored by the platform team and holds
only proposed PUBLIC website wording – never devotee, money or complaint data.
"""

import uuid

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _


class StudioProject(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    tenant = models.OneToOneField(
        "tenants.Tenant", on_delete=models.CASCADE, related_name="studio_project"
    )
    brief = models.TextField(_("what the team knows about this mutt"), blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Studio: {self.tenant}"


class MessageRole(models.TextChoices):
    TEAM = "TEAM", _("Team")
    AI = "AI", _("AI")


class MessageStatus(models.TextChoices):
    DONE = "DONE", _("Done")
    PENDING = "PENDING", _("Working…")
    FAILED = "FAILED", _("Failed")


class StudioMessage(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    project = models.ForeignKey(StudioProject, on_delete=models.CASCADE, related_name="messages")
    role = models.CharField(max_length=8, choices=MessageRole.choices)
    text = models.TextField(blank=True)
    status = models.CharField(
        max_length=8, choices=MessageStatus.choices, default=MessageStatus.DONE
    )
    error = models.CharField(max_length=200, blank=True)
    # The AI's structured answer: {"reply", "facts_to_confirm", "content", "options"}.
    result = models.JSONField(null=True, blank=True)
    engine = models.CharField(max_length=40, blank=True)  # model id, or "starter"
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self) -> str:
        return f"{self.role}: {self.text[:40]}"


class SiteOption(models.Model):
    """One of the four designs produced by an AI answer."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    message = models.ForeignKey(StudioMessage, on_delete=models.CASCADE, related_name="options")
    position = models.PositiveSmallIntegerField()
    template = models.CharField(max_length=16)
    palette = models.CharField(max_length=16)
    name = models.CharField(max_length=80)
    spec = models.JSONField()  # {"content": {...}, "option": {...}}
    applied_at = models.DateTimeField(null=True, blank=True)
    applied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["message", "position"], name="one_option_per_slot")
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.template})"
