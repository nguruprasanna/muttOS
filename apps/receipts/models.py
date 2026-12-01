"""Receipts: gapless numbers per mutt per financial year, never deleted.

A receipt is a snapshot of what was issued (payer, amount, any 80G statement). It is
voided, never edited or removed.
"""

import uuid

from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.tenants.models import TenantOwnedModel


class ReceiptKind(models.TextChoices):
    SEVA = "SEVA", _("Seva")
    DONATION = "DONATION", _("Donation")
    RESOURCE = "RESOURCE", _("Hall / room booking")


class ReceiptSequence(TenantOwnedModel):
    financial_year = models.CharField(max_length=7)  # e.g. 2026-27
    last_number = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "financial_year"], name="one_sequence_per_fy")
        ]


class Receipt(TenantOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    number = models.CharField(max_length=40)
    financial_year = models.CharField(max_length=7)
    sequence = models.PositiveIntegerField()
    kind = models.CharField(max_length=8, choices=ReceiptKind.choices)
    booking = models.OneToOneField(
        "sevas.SevaBooking", null=True, blank=True, on_delete=models.PROTECT, related_name="receipt"
    )
    donation = models.OneToOneField(
        "donations.Donation",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="receipt",
    )
    reservation = models.OneToOneField(
        "reservations.Reservation",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="receipt",
    )
    issued_at = models.DateTimeField()
    payer_name = models.CharField(max_length=150)
    description = models.CharField(max_length=300)
    amount_paise = models.PositiveBigIntegerField()
    payment_mode = models.CharField(max_length=14, blank=True)
    payment_reference = models.CharField(max_length=80, blank=True)
    tax_statement = models.TextField(blank=True)  # exactly what was printed about 80G
    void = models.BooleanField(default=False)
    void_reason = models.CharField(max_length=200, blank=True)
    # Unguessable link the devotee can open without an account.
    public_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    stored_file = models.ForeignKey(
        "documents.StoredFile", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    email_status = models.CharField(max_length=8, blank=True)  # "", SENT, FAILED, SKIPPED
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-issued_at"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "number"], name="unique_receipt_number"),
            models.UniqueConstraint(
                fields=["tenant", "financial_year", "sequence"], name="unique_receipt_sequence"
            ),
            models.CheckConstraint(
                condition=(
                    Q(booking__isnull=False)
                    & Q(donation__isnull=True)
                    & Q(reservation__isnull=True)
                )
                | (
                    Q(booking__isnull=True)
                    & Q(donation__isnull=False)
                    & Q(reservation__isnull=True)
                )
                | (
                    Q(booking__isnull=True)
                    & Q(donation__isnull=True)
                    & Q(reservation__isnull=False)
                ),
                name="receipt_for_exactly_one_thing",
            ),
        ]

    def __str__(self) -> str:
        return self.number
