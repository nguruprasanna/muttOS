"""Seva catalogue, per-day instances (capacity) and bookings.

Money is stored as integer paise. Booking states change only through
``apps.sevas.services`` (explicit state machine); payment success is never inferred
from a browser.
"""

import uuid

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from apps.tenants.models import TenantOwnedModel


class SevaKind(models.TextChoices):
    """How the mutt's accountant classifies the money. Never inferred from the name."""

    SERVICE = "SERVICE", _("Seva / service payment")
    DONATION = "DONATION", _("Donation (as set by the accountant)")


class Seva(TenantOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(_("name"), max_length=120)
    description = models.TextField(_("description"), blank=True)
    amount_paise = models.PositiveIntegerField(_("amount (paise)"), default=0)  # 0 = free
    kind = models.CharField(max_length=10, choices=SevaKind.choices, default=SevaKind.SERVICE)
    time_of_day = models.TimeField(_("usual time"), null=True, blank=True)
    # Booking rules
    weekdays = ArrayField(  # 0 = Monday … 6 = Sunday; empty = every day
        models.PositiveSmallIntegerField(), blank=True, default=list
    )
    capacity_per_day = models.PositiveIntegerField(_("bookings per day"), null=True, blank=True)
    advance_days = models.PositiveSmallIntegerField(
        _("can be booked up to (days ahead)"), default=60
    )
    cutoff_hours = models.PositiveSmallIntegerField(
        _("online booking closes (hours before the seva time)"), default=0
    )
    available_from = models.DateField(_("offered from"), null=True, blank=True)
    available_until = models.DateField(_("offered until"), null=True, blank=True)
    follows_calendar = models.BooleanField(
        _("no booking on days the calendar marks as 'no sevas'"), default=True
    )
    blocked_tags = ArrayField(  # e.g. ["Ekadashi"]: as configured by the mutt
        models.CharField(max_length=40), blank=True, default=list
    )
    presence_required = models.BooleanField(_("devotee should be present"), default=False)
    prasada_by_post = models.BooleanField(_("prasada can be sent by post"), default=False)
    receipt_note = models.CharField(_("note printed on the receipt"), max_length=300, blank=True)
    online = models.BooleanField(_("bookable on the website"), default=True)
    at_counter = models.BooleanField(_("bookable at the counter"), default=True)
    active = models.BooleanField(default=True)
    position = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["position", "name"]
        constraints = [
            models.CheckConstraint(
                condition=Q(available_until__isnull=True)
                | Q(available_from__isnull=True)
                | Q(available_until__gte=F("available_from")),
                name="seva_dates_in_order",
            ),
        ]

    def __str__(self) -> str:
        return self.name

    @property
    def is_free(self) -> bool:
        return self.amount_paise == 0


class SevaTranslation(TenantOwnedModel):
    """The seva's name and description in another website language (human-written)."""

    seva = models.ForeignKey(Seva, on_delete=models.CASCADE, related_name="translations")
    language = models.CharField(max_length=8)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["seva", "language"], name="one_translation_per_language"
            )
        ]


class FieldKind(models.TextChoices):
    TEXT = "TEXT", _("Text")
    CHOICE = "CHOICE", _("Choose from a list")
    DATE = "DATE", _("Date")


class SankalpaFieldDefinition(TenantOwnedModel):
    """Extra details a mutt asks for at booking (e.g. gotra). Configured by the mutt;
    applies to one seva, or to every seva when ``seva`` is empty."""

    seva = models.ForeignKey(
        Seva, null=True, blank=True, on_delete=models.CASCADE, related_name="fields"
    )
    label = models.CharField(_("label"), max_length=80)
    kind = models.CharField(max_length=8, choices=FieldKind.choices, default=FieldKind.TEXT)
    choices = models.TextField(_("choices (one per line)"), blank=True)
    required = models.BooleanField(default=False)
    position = models.PositiveSmallIntegerField(default=0)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["position", "label"]

    def __str__(self) -> str:
        return self.label

    @property
    def choice_list(self) -> list[str]:
        return [c.strip() for c in self.choices.splitlines() if c.strip()]


class InstanceStatus(models.TextChoices):
    OPEN = "OPEN", _("Open")
    CLOSED = "CLOSED", _("Closed")


class SevaInstance(TenantOwnedModel):
    """One seva on one day. ``booked`` is kept under a row lock and checked by the
    database, so two counters cannot oversell the last place."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    seva = models.ForeignKey(Seva, on_delete=models.PROTECT, related_name="instances")
    date = models.DateField()
    capacity = models.PositiveIntegerField(null=True, blank=True)  # snapshot; None = no limit
    booked = models.PositiveIntegerField(default=0)
    status = models.CharField(
        max_length=8, choices=InstanceStatus.choices, default=InstanceStatus.OPEN
    )

    class Meta:
        ordering = ["date"]
        constraints = [
            models.UniqueConstraint(fields=["seva", "date"], name="one_instance_per_seva_day"),
            models.CheckConstraint(
                condition=Q(capacity__isnull=True) | Q(booked__lte=F("capacity")),
                name="instance_not_overbooked",
            ),
        ]


class BookingStatus(models.TextChoices):
    RESERVED = "RESERVED", _("Reserved – payment due")
    CONFIRMED = "CONFIRMED", _("Confirmed")
    COMPLETED = "COMPLETED", _("Performed")
    CANCELLED = "CANCELLED", _("Cancelled")
    EXPIRED = "EXPIRED", _("Expired (not paid)")


class BookingChannel(models.TextChoices):
    COUNTER = "COUNTER", _("Counter")
    PHONE = "PHONE", _("Phone (reserved)")
    WEBSITE = "WEBSITE", _("Website")


class PaymentMode(models.TextChoices):
    CASH = "CASH", _("Cash")
    UPI = "UPI", _("UPI")
    CARD = "CARD", _("Card")
    CHEQUE = "CHEQUE", _("Cheque")
    BANK_TRANSFER = "BANK_TRANSFER", _("Bank transfer")
    ONLINE = "ONLINE", _("Online payment")
    FREE = "FREE", _("No payment (free)")


# Bookings that hold a place on the day.
HOLDING = (BookingStatus.RESERVED, BookingStatus.CONFIRMED, BookingStatus.COMPLETED)


class SevaBooking(TenantOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    seva = models.ForeignKey(Seva, on_delete=models.PROTECT, related_name="bookings")
    instance = models.ForeignKey(SevaInstance, on_delete=models.PROTECT, related_name="bookings")
    devotee = models.ForeignKey(
        "devotees.Devotee", on_delete=models.PROTECT, related_name="bookings"
    )
    # Snapshots: what was agreed, even if the catalogue or devotee record changes later.
    seva_name = models.CharField(max_length=120)
    devotee_name = models.CharField(max_length=150)
    performed_for = models.CharField(_("seva in the name of"), max_length=150, blank=True)
    quantity = models.PositiveSmallIntegerField(default=1)
    amount_paise = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=10, choices=BookingStatus.choices)
    channel = models.CharField(max_length=8, choices=BookingChannel.choices)
    payment_mode = models.CharField(max_length=14, choices=PaymentMode.choices, blank=True)
    payment_reference = models.CharField(_("payment reference"), max_length=80, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    postal_address = models.TextField(blank=True)
    cancel_reason = models.CharField(max_length=200, blank=True)
    refund_due = models.BooleanField(default=False)  # cancelled after payment; see payments
    # Website bookings of paid sevas hold their place only while the devotee pays.
    hold_expires_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["tenant", "status"]),
            models.Index(fields=["tenant", "created_at"]),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gte=1), name="booking_quantity_positive"),
            models.CheckConstraint(
                condition=~Q(status__in=["CONFIRMED", "COMPLETED"]) | ~Q(payment_mode=""),
                name="confirmed_booking_has_payment_mode",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.seva_name} ×{self.quantity}"


class SankalpaValue(TenantOwnedModel):
    booking = models.ForeignKey(SevaBooking, on_delete=models.CASCADE, related_name="sankalpa")
    field = models.ForeignKey(
        SankalpaFieldDefinition, null=True, on_delete=models.SET_NULL, related_name="+"
    )
    label = models.CharField(max_length=80)  # snapshot of the label
    value = models.CharField(max_length=200)

    class Meta:
        ordering = ["id"]
