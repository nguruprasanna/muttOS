"""Private onboarding data: who represents the mutt and the evidence for verification.

Both models are tenant-owned and protected by Row-Level Security. Evidence files live
in PRIVATE storage and are only ever served through an authorizing, audited view.
"""

import uuid
from pathlib import PurePosixPath
from typing import Any

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.tenants.models import TenantOwnedModel


def private_storage() -> FileSystemStorage:
    # base_url=None: files have no public URL at all.
    return FileSystemStorage(location=settings.PRIVATE_MEDIA_ROOT, base_url=None)


def evidence_path(instance: "VerificationDocument", filename: str) -> str:
    extension = PurePosixPath(filename).suffix.lower()
    return f"verification/{instance.tenant_id}/{uuid.uuid4().hex}{extension}"


class LegalEntityType(models.TextChoices):
    PUBLIC_TRUST = "PUBLIC_TRUST", _("Public trust")
    SOCIETY = "SOCIETY", _("Registered society")
    SECTION_8 = "SECTION_8", _("Section 8 company")
    BRANCH = "BRANCH", _("Branch of a parent matha")
    UNREGISTERED = "UNREGISTERED", _("Not registered")
    OTHER = "OTHER", _("Other / not sure")


class OnboardingSource(models.TextChoices):
    SELF = "SELF", _("Registered by the mutt")
    FIELD = "FIELD", _("Registered by a field volunteer")


class TenantProfile(TenantOwnedModel):
    representative_name = models.CharField(_("your name"), max_length=150)
    representative_role = models.CharField(
        _("your role at the mutt"),
        max_length=100,
        blank=True,
        help_text=_("e.g. Trustee, Archaka, Manager"),
    )
    contact_phone = models.CharField(_("mutt phone number"), max_length=16, blank=True)
    contact_email = models.EmailField(_("mutt email"), blank=True)
    address = models.TextField(_("full address"), blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    parent_matha = models.CharField(_("affiliated to (parent matha)"), max_length=200, blank=True)
    legal_entity_type = models.CharField(
        _("legal status"),
        max_length=20,
        choices=LegalEntityType.choices,
        default=LegalEntityType.OTHER,
    )
    registration_number = models.CharField(_("registration number"), max_length=100, blank=True)
    opening_hours_note = models.TextField(_("opening hours"), blank=True)
    field_notes = models.TextField(_("notes from the visit"), blank=True)
    source = models.CharField(
        max_length=8, choices=OnboardingSource.choices, default=OnboardingSource.SELF
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["tenant"], name="one_profile_per_tenant")]

    def __str__(self) -> str:
        return f"Profile of {self.tenant_id}"


class FieldAssignment(models.Model):
    """Platform-level link between a field volunteer and a mutt they onboarded.
    Holds no personal data, so it is not under RLS."""

    tenant = models.OneToOneField(
        "tenants.Tenant", on_delete=models.CASCADE, related_name="field_assignment"
    )
    volunteer = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="field_assignments"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"{self.volunteer_id} → {self.tenant_id}"


class DocumentKind(models.TextChoices):
    AFFILIATION_LETTER = "AFFILIATION_LETTER", _("Letter from parent matha")
    TRUST_REGISTRATION = "TRUST_REGISTRATION", _("Trust / society registration")
    ADDRESS_PROOF = "ADDRESS_PROOF", _("Address proof (e.g. electricity bill)")
    BANK_PROOF = "BANK_PROOF", _("Bank account proof (cancelled cheque)")
    PAN = "PAN", _("PAN card of the trust")
    FCRA = "FCRA", _("FCRA certificate")
    FIELD_PHOTO = "FIELD_PHOTO", _("Photo from field visit")
    FIELD_REPORT = "FIELD_REPORT", _("Field visit report")
    OTHER = "OTHER", _("Other")


class VerificationDocument(TenantOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(_("what is this?"), max_length=32, choices=DocumentKind.choices)
    file = models.FileField(storage=private_storage, upload_to=evidence_path, max_length=255)
    content_type = models.CharField(max_length=100)
    size = models.PositiveIntegerField()
    sha256 = models.CharField(max_length=64)
    note = models.CharField(_("note"), max_length=250, blank=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self) -> str:
        return f"{self.get_kind_display()} ({self.created_at:%Y-%m-%d})"

    def download_name(self) -> str:
        extension = PurePosixPath(self.file.name).suffix
        return f"{self.kind.lower()}-{str(self.pk)[:8]}{extension}"

    def delete(self, *args: Any, **kwargs: Any) -> Any:
        storage, name = self.file.storage, self.file.name
        result = super().delete(*args, **kwargs)
        if name:
            storage.delete(name)
        return result
