"""Donations and the mutt's tax / FCRA configuration.

Legal conclusions are never made in code: whether a receipt may say "80G" depends only
on what the mutt's accountant recorded (TaxProfile + Fund.eligible_80g). Foreign
contributions are refused unless an authorised person has recorded an FCRA basis.
"""

import uuid
from datetime import date

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.tenants.models import TenantOwnedModel


class G80Status(models.TextChoices):
    UNKNOWN = "UNKNOWN", _("Not recorded")
    NOT_APPROVED = "NOT_APPROVED", _("Not approved under 80G")
    APPROVED = "APPROVED", _("Approved under 80G")


class FCRAStatus(models.TextChoices):
    NOT_REGISTERED = "NOT_REGISTERED", _("Not registered")
    REGISTERED = "REGISTERED", _("Registered")
    PRIOR_PERMISSION = "PRIOR_PERMISSION", _("Prior permission")


class TaxProfile(TenantOwnedModel):
    """What the mutt's accountant has recorded. Edited only with ``tax.configure``."""

    legal_entity_type = models.CharField(_("legal entity type"), max_length=80, blank=True)
    legal_name = models.CharField(_("legal name on receipts"), max_length=200, blank=True)
    pan = models.CharField(_("PAN"), max_length=10, blank=True)
    registration_authority = models.CharField(
        _("registration authority"), max_length=120, blank=True
    )
    registration_number = models.CharField(_("registration number"), max_length=80, blank=True)
    g80_status = models.CharField(
        _("80G status"), max_length=14, choices=G80Status.choices, default=G80Status.UNKNOWN
    )
    g80_urn = models.CharField(_("80G URN / approval number"), max_length=60, blank=True)
    g80_valid_from = models.DateField(_("80G valid from"), null=True, blank=True)
    g80_valid_to = models.DateField(_("80G valid until"), null=True, blank=True)
    fcra_status = models.CharField(
        _("FCRA status"),
        max_length=18,
        choices=FCRAStatus.choices,
        default=FCRAStatus.NOT_REGISTERED,
    )
    fcra_number = models.CharField(_("FCRA number"), max_length=40, blank=True)
    fcra_valid_to = models.DateField(_("FCRA valid until"), null=True, blank=True)
    foreign_contributions_enabled = models.BooleanField(
        _("accept foreign contributions (needs FCRA)"), default=False
    )
    receipt_footer = models.CharField(
        _("text at the bottom of every receipt"), max_length=300, blank=True
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant"], name="one_tax_profile"),
            # Foreign contributions only with a recorded FCRA basis.
            models.CheckConstraint(
                condition=Q(foreign_contributions_enabled=False)
                | (~Q(fcra_status="NOT_REGISTERED") & ~Q(fcra_number="")),
                name="foreign_needs_fcra_basis",
            ),
        ]

    def g80_valid_on(self, day: date) -> bool:
        return (
            self.g80_status == G80Status.APPROVED
            and bool(self.g80_urn)
            and (self.g80_valid_from is None or self.g80_valid_from <= day)
            and (self.g80_valid_to is None or day <= self.g80_valid_to)
        )


class DonationStatus(models.TextChoices):
    RECORDED = "RECORDED", _("Received")
    VOIDED = "VOIDED", _("Cancelled (void)")


class Donation(TenantOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    devotee = models.ForeignKey(
        "devotees.Devotee",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="donations",
    )
    donor_name = models.CharField(max_length=150)  # snapshot ("Anonymous" allowed)
    donor_pan = models.CharField(_("donor PAN (for 80G)"), max_length=10, blank=True)
    fund = models.ForeignKey("campaigns.Fund", on_delete=models.PROTECT, related_name="donations")
    campaign = models.ForeignKey(
        "campaigns.Campaign",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="donations",
    )
    amount_paise = models.PositiveBigIntegerField()
    is_foreign_contribution = models.BooleanField(default=False)
    status = models.CharField(
        max_length=8, choices=DonationStatus.choices, default=DonationStatus.RECORDED
    )
    payment_mode = models.CharField(max_length=14)
    payment_reference = models.CharField(max_length=80, blank=True)
    received_at = models.DateTimeField()
    note = models.CharField(max_length=200, blank=True)
    show_name_publicly = models.BooleanField(default=False)
    void_reason = models.CharField(max_length=200, blank=True)
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    voided_at = models.DateTimeField(null=True, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-received_at"]
        indexes = [
            models.Index(fields=["tenant", "received_at"]),
            models.Index(fields=["tenant", "status"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount_paise__gt=0), name="donation_amount_positive"
            ),
            models.CheckConstraint(
                condition=Q(status="RECORDED") | ~Q(void_reason=""), name="void_needs_reason"
            ),
        ]

    def __str__(self) -> str:
        return f"Donation {self.amount_paise / 100:.2f}"
