"""Bookable resources (halls, rooms, venues…) and their reservations.

One engine for every kind of resource:

* ``Resource``          – a hall, room, venue, vehicle or piece of equipment.
* ``ResourceSlot``      – for halls: the sessions it is let for (Morning, Evening, Full
  day…), the days they are offered and the rent for each (availability rule + rate).
  Rooms are let by the NIGHT at ``nightly_rate_paise`` instead.
* ``CancellationRule``  – "cancelled N or more days before → refund X % of the rent".
* ``ResourceBlackout``  – dates on which a resource (or every resource) is not let.
* ``Reservation``       – one booking of a resource for a time range. The DATABASE
  refuses two overlapping holding reservations of the same resource (a PostgreSQL
  exclusion constraint), so no race can ever double-book a hall.

Money is integer paise. States change only through ``apps.reservations.services``.
"""

import uuid

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import ArrayField, DateTimeRangeField, RangeOperators
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from apps.tenants.models import TenantOwnedModel


class ResourceKind(models.TextChoices):
    HALL = "HALL", _("Hall")
    ROOM = "ROOM", _("Room / guest house")
    VENUE = "VENUE", _("Open space / venue")
    VEHICLE = "VEHICLE", _("Vehicle")
    EQUIPMENT = "EQUIPMENT", _("Equipment")


class BookingUnit(models.TextChoices):
    SLOT = "SLOT", _("By session (morning, evening, full day…)")
    NIGHT = "NIGHT", _("By the night (check-in / check-out)")


class Resource(TenantOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(_("name"), max_length=120)
    kind = models.CharField(
        _("type"), max_length=10, choices=ResourceKind.choices, default=ResourceKind.HALL
    )
    description = models.TextField(_("description"), blank=True)
    facilities = models.TextField(_("facilities (one per line)"), blank=True)
    capacity = models.PositiveIntegerField(_("how many people it holds"), null=True, blank=True)
    unit = models.CharField(
        _("let"), max_length=5, choices=BookingUnit.choices, default=BookingUnit.SLOT
    )
    # Rooms (unit = NIGHT)
    nightly_rate_paise = models.PositiveIntegerField(_("rent per night (paise)"), default=0)
    check_in_time = models.TimeField(_("check-in from"), null=True, blank=True)
    check_out_time = models.TimeField(_("check-out by"), null=True, blank=True)
    max_nights = models.PositiveSmallIntegerField(_("longest stay (nights)"), default=3)
    # Refundable security deposit, collected with the rent.
    deposit_paise = models.PositiveIntegerField(_("refundable deposit (paise)"), default=0)
    advance_days = models.PositiveSmallIntegerField(
        _("can be booked up to (days ahead)"), default=90
    )
    notice_hours = models.PositiveSmallIntegerField(
        _("online booking closes (hours before the start)"), default=24
    )
    terms = models.TextField(_("rules shown to the devotee and printed on the receipt"), blank=True)
    online = models.BooleanField(_("bookable on the website"), default=True)
    at_counter = models.BooleanField(_("bookable at the office"), default=True)
    active = models.BooleanField(_("offered"), default=True)
    position = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["position", "name"]
        constraints = [
            models.CheckConstraint(
                condition=~Q(unit="NIGHT")
                | (Q(check_in_time__isnull=False) & Q(check_out_time__isnull=False)),
                name="night_resource_has_times",
            ),
            models.CheckConstraint(
                condition=~Q(unit="NIGHT") | Q(check_out_time__lte=F("check_in_time")),
                name="check_out_not_after_check_in",
            ),
            models.CheckConstraint(condition=Q(max_nights__gte=1), name="max_nights_positive"),
        ]

    def __str__(self) -> str:
        return self.name

    @property
    def by_night(self) -> bool:
        return self.unit == BookingUnit.NIGHT

    @property
    def facility_list(self) -> list[str]:
        return [f.strip() for f in self.facilities.splitlines() if f.strip()]


class ResourceSlot(TenantOwnedModel):
    """A session a hall is let for, the days it is offered and its rent."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    resource = models.ForeignKey(Resource, on_delete=models.CASCADE, related_name="slots")
    name = models.CharField(_("name"), max_length=60)
    start_time = models.TimeField(_("from"))
    end_time = models.TimeField(_("to"))
    weekdays = ArrayField(  # 0 = Monday … 6 = Sunday; empty = every day
        models.PositiveSmallIntegerField(), blank=True, default=list
    )
    rent_paise = models.PositiveIntegerField(_("rent (paise)"))
    active = models.BooleanField(default=True)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["position", "start_time"]
        constraints = [
            models.CheckConstraint(
                condition=Q(end_time__gt=F("start_time")), name="slot_ends_after_start"
            )
        ]

    def __str__(self) -> str:
        return f"{self.name} ({self.start_time:%H:%M}–{self.end_time:%H:%M})"


class CancellationRule(TenantOwnedModel):
    """Cancelled at least ``days_before`` days before the start → ``refund_percent`` %
    of the rent back. The rule with the largest ``days_before`` that applies wins; no
    rule applies → no rent back. The deposit is always returned on cancellation."""

    resource = models.ForeignKey(
        Resource, on_delete=models.CASCADE, related_name="cancellation_rules"
    )
    days_before = models.PositiveSmallIntegerField(_("cancelled at least (days before)"))
    refund_percent = models.PositiveSmallIntegerField(_("rent refunded (%)"))

    class Meta:
        ordering = ["-days_before"]
        constraints = [
            models.UniqueConstraint(fields=["resource", "days_before"], name="one_rule_per_notice"),
            models.CheckConstraint(
                condition=Q(refund_percent__lte=100), name="refund_percent_at_most_100"
            ),
        ]


class ResourceBlackout(TenantOwnedModel):
    """Not let on these dates (festival, repairs, the mutt's own use). Empty
    ``resource`` = every resource."""

    resource = models.ForeignKey(
        Resource, null=True, blank=True, on_delete=models.CASCADE, related_name="blackouts"
    )
    start_date = models.DateField(_("from"))
    end_date = models.DateField(_("to"))
    reason = models.CharField(_("reason"), max_length=120, blank=True)

    class Meta:
        ordering = ["start_date"]
        constraints = [
            models.CheckConstraint(
                condition=Q(end_date__gte=F("start_date")), name="resource_blackout_dates_in_order"
            )
        ]


class ReservationStatus(models.TextChoices):
    RESERVED = "RESERVED", _("On hold – payment due")
    CONFIRMED = "CONFIRMED", _("Confirmed")
    COMPLETED = "COMPLETED", _("Completed")
    CANCELLED = "CANCELLED", _("Cancelled")
    EXPIRED = "EXPIRED", _("Expired (not paid)")


# Reservations that occupy their time range (the exclusion constraint covers these).
OCCUPYING = ("RESERVED", "CONFIRMED", "COMPLETED")


class ReservationChannel(models.TextChoices):
    OFFICE = "OFFICE", _("At the office")
    PHONE = "PHONE", _("Phone (held)")
    WEBSITE = "WEBSITE", _("Website")
    MUTT_USE = "MUTT_USE", _("Mutt's own use")


class DepositStatus(models.TextChoices):
    NONE = "NONE", _("No deposit")
    HELD = "HELD", _("Held")
    RETURNED = "RETURNED", _("Returned")
    PART_RETURNED = "PART", _("Partly returned")
    KEPT = "KEPT", _("Kept")


class Reservation(TenantOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    resource = models.ForeignKey(Resource, on_delete=models.PROTECT, related_name="reservations")
    slot = models.ForeignKey(
        ResourceSlot, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    period = DateTimeRangeField()  # [start, end) – back-to-back bookings do not clash
    start_date = models.DateField()  # the day it starts (lists, reports)
    nights = models.PositiveSmallIntegerField(default=0)  # rooms only
    # Snapshots: what was agreed, even if the resource or devotee record changes.
    resource_name = models.CharField(max_length=120)
    slot_name = models.CharField(max_length=60, blank=True)
    devotee = models.ForeignKey(
        "devotees.Devotee",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reservations",
    )
    contact_name = models.CharField(max_length=150)
    occasion = models.CharField(_("occasion"), max_length=120, blank=True)
    guests = models.PositiveIntegerField(_("guests"), null=True, blank=True)
    rent_paise = models.PositiveIntegerField(default=0)
    deposit_paise = models.PositiveIntegerField(default=0)
    amount_paise = models.PositiveIntegerField(default=0)  # rent + deposit
    status = models.CharField(max_length=10, choices=ReservationStatus.choices)
    channel = models.CharField(max_length=8, choices=ReservationChannel.choices)
    payment_mode = models.CharField(max_length=14, blank=True)
    payment_reference = models.CharField(max_length=80, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    # A held reservation keeps its time only until then (website: minutes; phone: days).
    hold_expires_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=200, blank=True)
    cancelled_by_mutt = models.BooleanField(default=False)
    # Money owed back after a cancellation (policy), less what has been refunded.
    refund_due_paise = models.PositiveIntegerField(default=0)
    deposit_status = models.CharField(
        max_length=8, choices=DepositStatus.choices, default=DepositStatus.NONE
    )
    deposit_returned_paise = models.PositiveIntegerField(default=0)
    deposit_note = models.CharField(max_length=200, blank=True)
    notes = models.CharField(_("office note"), max_length=300, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["period"]
        indexes = [
            models.Index(fields=["tenant", "status"]),
            models.Index(fields=["tenant", "start_date"]),
        ]
        constraints = [
            # THE invariant: one resource, one holder, at any moment.
            ExclusionConstraint(
                name="reservation_no_overlap",
                expressions=[
                    ("resource", RangeOperators.EQUAL),
                    ("period", RangeOperators.OVERLAPS),
                ],
                condition=Q(status__in=OCCUPYING),
            ),
            models.CheckConstraint(
                condition=Q(period__isempty=False)
                & Q(period__lower_inf=False)
                & Q(period__upper_inf=False),
                name="reservation_period_bounded",
            ),
            models.CheckConstraint(
                condition=Q(amount_paise=F("rent_paise") + F("deposit_paise")),
                name="reservation_amount_is_rent_plus_deposit",
            ),
            models.CheckConstraint(
                condition=Q(deposit_returned_paise__lte=F("deposit_paise")),
                name="deposit_returned_not_above_deposit",
            ),
            models.CheckConstraint(
                condition=Q(refund_due_paise__lte=F("amount_paise")),
                name="refund_due_not_above_amount",
            ),
            models.CheckConstraint(
                condition=~Q(status__in=["CONFIRMED", "COMPLETED"])
                | Q(amount_paise=0)
                | ~Q(payment_mode=""),
                name="confirmed_paid_reservation_has_mode",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.resource_name} – {self.start_date:%d %b %Y}"

    @property
    def payment_mode_label(self) -> str:
        labels = {"UPI": "UPI", "BANK_TRANSFER": "Bank transfer", "ONLINE": "Online"}
        return labels.get(self.payment_mode, self.payment_mode.replace("_", " ").title())

    @property
    def start(self):
        return self.period.lower

    @property
    def end(self):
        return self.period.upper

    @property
    def when(self) -> str:
        from django.utils import timezone

        start, end = timezone.localtime(self.period.lower), timezone.localtime(self.period.upper)
        if self.nights:
            plural = "s" if self.nights > 1 else ""
            return f"{start:%d %b %Y} → {end:%d %b %Y} ({self.nights} night{plural})"
        label = f"{self.slot_name}, " if self.slot_name else ""
        return f"{start:%d %b %Y}, {label}{start:%I:%M %p}–{end:%I:%M %p}"
