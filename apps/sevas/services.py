"""SevaBookingService: availability, booking, payment at the counter, completion,
cancellation and expiry. Every state change goes through ``_move`` (explicit state
machine). Capacity is protected by a row lock plus a database check constraint."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.audit import service as audit
from apps.calendars import services as calendar
from apps.calendars.models import BlackoutRule
from apps.core.ids import as_uuid
from apps.identity.permissions import has_capability
from apps.identity.roles import Capability
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant

from .models import (
    HOLDING,
    BookingChannel,
    BookingStatus,
    FieldKind,
    PaymentMode,
    SankalpaFieldDefinition,
    SankalpaValue,
    Seva,
    SevaBooking,
    SevaInstance,
)

MAX_QUANTITY = 20

ALLOWED: dict[str, set[str]] = {
    BookingStatus.RESERVED: {
        BookingStatus.CONFIRMED,
        BookingStatus.CANCELLED,
        BookingStatus.EXPIRED,
    },
    BookingStatus.CONFIRMED: {BookingStatus.COMPLETED, BookingStatus.CANCELLED},
    BookingStatus.COMPLETED: set(),
    BookingStatus.CANCELLED: set(),
    BookingStatus.EXPIRED: set(),
}

COUNTER_MODES = {m for m in PaymentMode.values if m not in (PaymentMode.FREE, PaymentMode.ONLINE)}
# A booking that lapsed unpaid may be put back ONLY when its money arrived late and a
# place is still free (``reinstate_paid``); never by an ordinary transition.
REINSTATE: dict[str, set[str]] = {BookingStatus.EXPIRED: {BookingStatus.CONFIRMED}}


class InvalidTransition(ValidationError):
    pass


def _move(booking: SevaBooking, to: str, allowed: dict[str, set[str]] = ALLOWED) -> None:
    if to not in allowed.get(booking.status, set()):
        raise InvalidTransition(
            _("A booking that is '%(from)s' cannot become '%(to)s'.")
            % {"from": booking.get_status_display(), "to": BookingStatus(to).label}
        )
    booking.status = to


def _require(actor: Any, tenant: Tenant, capability: Capability) -> None:
    if not has_capability(actor, tenant, capability):
        raise PermissionDenied(capability)


# --- Availability ---------------------------------------------------------------------------


def closes_at(seva: Seva, day: date) -> datetime:
    """Online booking for ``day`` closes ``cutoff_hours`` before the seva's usual time
    (or before the end of the day when no time is set)."""
    at = timezone.make_aware(datetime.combine(day, seva.time_of_day or time(23, 59)))
    return at - timedelta(hours=seva.cutoff_hours)


def unavailable_reason(
    seva: Seva, day: date, *, now: datetime | None = None, staff: bool = False
) -> str:
    """Why ``seva`` cannot be booked on ``day`` (empty string = it can). Staff at the
    counter may book on the day itself even after an online cut-off."""
    now = now or timezone.now()
    today = timezone.localdate(now)
    if not seva.active:
        return _("This seva is not offered now.")
    if day < today:
        return _("This date has passed.")
    if day > today + timedelta(days=seva.advance_days):
        return _("Bookings open %(n)s days ahead.") % {"n": seva.advance_days}
    if not staff and now >= closes_at(seva, day):
        return _("Online bookings for this day have closed.")
    if seva.available_from and day < seva.available_from:
        return _("Offered from %(d)s.") % {"d": f"{seva.available_from:%d %b %Y}"}
    if seva.available_until and day > seva.available_until:
        return _("No longer offered after %(d)s.") % {"d": f"{seva.available_until:%d %b %Y}"}
    if seva.weekdays and day.weekday() not in seva.weekdays:
        return _("Not offered on this day of the week.")
    with tenant_context(seva.tenant):
        blackout = (
            BlackoutRule.objects.filter(start_date__lte=day, end_date__gte=day)
            .filter(models_q_seva(seva))
            .first()
        )
    if blackout is not None:
        return blackout.reason or _("No bookings on this day.")
    if seva.follows_calendar:
        info = calendar.day(seva.tenant, day)
        if info.seva_allowed is False:
            return _("No sevas on this day (%(why)s).") % {
                "why": ", ".join(info.festivals) or _("mutt calendar")
            }
        blocked = {t.lower() for t in seva.blocked_tags} & info.tags
        if blocked:
            return _("Not performed on %(tag)s.") % {"tag": ", ".join(sorted(blocked)).title()}
    return ""


def models_q_seva(seva: Seva) -> Any:
    from django.db.models import Q

    return Q(seva__isnull=True) | Q(seva=seva)


@dataclass(frozen=True)
class DayChoice:
    day: date
    reason: str
    remaining: int | None  # None = no limit

    @property
    def open(self) -> bool:
        return not self.reason and (self.remaining is None or self.remaining > 0)


def choices(
    seva: Seva, *, start: date | None = None, count: int = 14, staff: bool = False
) -> list[DayChoice]:
    """The next ``count`` days, each with whether it can be booked and places left."""
    start = start or timezone.localdate()
    days = [start + timedelta(days=i) for i in range(count)]
    with tenant_context(seva.tenant):
        booked = dict(
            SevaInstance.objects.filter(seva=seva, date__in=days).values_list("date", "booked")
        )
        result = []
        for d in days:
            reason = unavailable_reason(seva, d, staff=staff)
            remaining = None
            if seva.capacity_per_day is not None:
                remaining = max(seva.capacity_per_day - booked.get(d, 0), 0)
                if not reason and remaining == 0:
                    reason = _("Fully booked.")
            result.append(DayChoice(d, reason, remaining))
        return result


def fields_for(seva: Seva) -> list[SankalpaFieldDefinition]:
    from django.db.models import Q

    with tenant_context(seva.tenant):
        return list(
            SankalpaFieldDefinition.objects.filter(active=True)
            .filter(Q(seva__isnull=True) | Q(seva=seva))
            .order_by("position", "label")
        )


def _clean_sankalpa(
    seva: Seva, values: dict[str, str]
) -> list[tuple[SankalpaFieldDefinition, str]]:
    cleaned = []
    for f in fields_for(seva):
        value = (values.get(str(f.pk)) or "").strip()[:200]
        if f.required and not value:
            raise ValidationError(_("Please fill in: %(label)s.") % {"label": f.label})
        if value and f.kind == FieldKind.CHOICE and f.choice_list and value not in f.choice_list:
            raise ValidationError(_("Please choose a valid %(label)s.") % {"label": f.label})
        if value:
            cleaned.append((f, value))
    return cleaned


# --- Booking ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Payment:
    mode: str
    reference: str = ""


@transaction.atomic
def book(
    *,
    tenant: Tenant,
    seva: Seva,
    day: date,
    devotee: Any,
    channel: str,
    actor: Any = None,
    quantity: int = 1,
    performed_for: str = "",
    sankalpa: dict[str, str] | None = None,
    payment: Payment | None = None,
    postal_address: str = "",
) -> SevaBooking:
    """Create a booking.

    * COUNTER (``seva.operate``): paid now → CONFIRMED with a receipt.
    * PHONE (``seva.operate``): place held, RESERVED until paid at the counter.
    * WEBSITE (anyone): free sevas are confirmed at once; paid sevas are RESERVED for
      ``PAYMENT_HOLD_MINUTES`` while the devotee pays (``apps.payments``) – only when
      the mutt has a working payment method.
    """
    staff = channel in (BookingChannel.COUNTER, BookingChannel.PHONE)
    if staff:
        _require(actor, tenant, Capability.SEVA_OPERATE)
        if not seva.at_counter:
            raise ValidationError(_("This seva is not booked at the counter."))
    elif channel == BookingChannel.WEBSITE:
        if not seva.online:
            raise ValidationError(_("This seva cannot be booked online. Please visit the mutt."))
        if not seva.is_free:
            from apps.payments.services import online_payment_ready

            if not online_payment_ready(tenant):
                raise ValidationError(
                    _("Online payment is not available. Please book this seva at the mutt.")
                )
    else:
        raise ValidationError(_("Unknown booking channel."))
    if seva.tenant_id != tenant.pk:
        raise PermissionDenied("seva of another mutt")
    if not 1 <= int(quantity) <= MAX_QUANTITY:
        raise ValidationError(_("Choose between 1 and %(n)s.") % {"n": MAX_QUANTITY})
    values = _clean_sankalpa(seva, sankalpa or {})

    with tenant_context(tenant):
        reason = unavailable_reason(seva, day, staff=staff)
        if reason:
            raise ValidationError(reason)
        instance, _created = SevaInstance.objects.get_or_create(
            seva=seva, date=day, defaults={"capacity": seva.capacity_per_day}
        )
        instance = SevaInstance.objects.select_for_update().get(pk=instance.pk)
        if instance.capacity is not None and instance.booked + quantity > instance.capacity:
            left = instance.capacity - instance.booked
            raise ValidationError(
                _("Only %(n)s place(s) left on this day.") % {"n": left}
                if left > 0
                else _("This day is fully booked.")
            )
        instance.booked += quantity
        instance.save(update_fields=["booked"])

        amount = seva.amount_paise * quantity
        hold_until = None
        if amount == 0:
            status, mode, paid_at = BookingStatus.CONFIRMED, str(PaymentMode.FREE), timezone.now()
        elif channel == BookingChannel.PHONE:
            status, mode, paid_at = BookingStatus.RESERVED, "", None
        elif channel == BookingChannel.WEBSITE:
            from django.conf import settings

            status, mode, paid_at = BookingStatus.RESERVED, "", None
            hold_until = timezone.now() + timedelta(minutes=settings.PAYMENT_HOLD_MINUTES)
        else:
            if payment is None or payment.mode not in COUNTER_MODES:
                raise ValidationError(_("Choose how the devotee paid."))
            status, mode, paid_at = BookingStatus.CONFIRMED, payment.mode, timezone.now()
        booking = SevaBooking.objects.create(
            seva=seva,
            instance=instance,
            devotee=devotee,
            seva_name=seva.name,
            devotee_name=devotee.name,
            performed_for=performed_for.strip()[:150],
            quantity=quantity,
            amount_paise=amount,
            status=status,
            channel=channel,
            payment_mode=mode,
            payment_reference=(payment.reference.strip()[:80] if payment else ""),
            paid_at=paid_at,
            hold_expires_at=hold_until,
            postal_address=postal_address.strip()[:500] if seva.prasada_by_post else "",
            created_by=actor if getattr(actor, "pk", None) else None,
        )
        SankalpaValue.objects.bulk_create(  # bulk_create skips save(): set the tenant
            [
                SankalpaValue(tenant=tenant, booking=booking, field=f, label=f.label, value=v)
                for f, v in values
            ]
        )
        if status == BookingStatus.CONFIRMED:
            from apps.receipts.services import issue_for_booking

            issue_for_booking(booking)
    audit.record(
        "seva.booked",
        tenant=tenant,
        actor=actor,
        obj=booking,
        metadata={
            "status": status,
            "channel": channel,
            "quantity": quantity,
            "amount_paise": amount,
        },
    )
    return booking


def _locked(tenant: Tenant, booking_id: Any) -> SevaBooking:
    booking = (
        SevaBooking.objects.select_for_update()
        .select_related("instance", "seva")
        .filter(pk=as_uuid(booking_id))
        .first()
    )
    if booking is None:
        raise ValidationError(_("That booking was not found."))
    return booking


@transaction.atomic
def record_payment(*, actor: Any, tenant: Tenant, booking_id: Any, payment: Payment) -> SevaBooking:
    """A reserved (phone) booking is paid at the counter → CONFIRMED + receipt."""
    _require(actor, tenant, Capability.SEVA_OPERATE)
    if payment.mode not in COUNTER_MODES:
        raise ValidationError(_("Choose how the devotee paid."))
    with tenant_context(tenant):
        booking = _locked(tenant, booking_id)
        _move(booking, BookingStatus.CONFIRMED)
        _confirm(booking, mode=payment.mode, reference=payment.reference, paid_at=timezone.now())
    audit.record(
        "seva.paid", tenant=tenant, actor=actor, obj=booking, metadata={"mode": payment.mode}
    )
    return booking


def _confirm(booking: SevaBooking, *, mode: str, reference: str, paid_at: Any) -> None:
    booking.payment_mode = mode
    booking.payment_reference = reference.strip()[:80]
    booking.paid_at = paid_at
    booking.hold_expires_at = None
    booking.save(
        update_fields=[
            "status",
            "payment_mode",
            "payment_reference",
            "paid_at",
            "hold_expires_at",
            "updated_at",
        ]
    )
    from apps.receipts.services import issue_for_booking

    issue_for_booking(booking)


def confirm_paid(
    *, tenant: Tenant, booking_id: Any, mode: str, reference: str, paid_at: Any
) -> bool:
    """Called ONLY by the payment service once money is verified (a signed gateway
    event / API fetch, or the accounts team checking the bank). Returns False when the
    booking is no longer waiting for payment (it lapsed or was cancelled)."""
    with tenant_context(tenant):
        booking = _locked(tenant, booking_id)
        if booking.status != BookingStatus.RESERVED:
            return False
        _move(booking, BookingStatus.CONFIRMED)
        _confirm(booking, mode=mode, reference=reference, paid_at=paid_at)
    audit.record("seva.paid", tenant=tenant, obj=booking, metadata={"mode": mode})
    return True


def reinstate_paid(
    *, actor: Any, tenant: Tenant, booking_id: Any, mode: str, reference: str, paid_at: Any
) -> SevaBooking:
    """Money for a lapsed booking arrived late: put it back if a place is still free."""
    _require(actor, tenant, Capability.FINANCE_APPROVE)
    with tenant_context(tenant):
        booking = _locked(tenant, booking_id)
        _move(booking, BookingStatus.CONFIRMED, REINSTATE)
        instance = SevaInstance.objects.select_for_update().get(pk=booking.instance_id)
        if instance.capacity is not None and instance.booked + booking.quantity > instance.capacity:
            raise ValidationError(_("That day is now fully booked. Please refund instead."))
        if booking.instance.date < timezone.localdate():
            raise ValidationError(_("The seva date has passed. Please refund instead."))
        instance.booked += booking.quantity
        instance.save(update_fields=["booked"])
        _confirm(booking, mode=mode, reference=reference, paid_at=paid_at)
    audit.record("seva.reinstated", tenant=tenant, actor=actor, obj=booking, metadata={})
    return booking


def expire_hold(tenant: Tenant, booking_id: Any) -> bool:
    """An online booking whose payment time ran out → EXPIRED; the place is freed."""
    with transaction.atomic(), tenant_context(tenant):
        booking = _locked(tenant, booking_id)
        if booking.status != BookingStatus.RESERVED:
            return False
        _move(booking, BookingStatus.EXPIRED)
        booking.hold_expires_at = None
        booking.save(update_fields=["status", "hold_expires_at", "updated_at"])
        _release(booking)
        audit.record("seva.expired", tenant=tenant, obj=booking, metadata={"why": "payment_time"})
    return True


def clear_refund_due(tenant: Tenant, booking_id: Any) -> None:
    with tenant_context(tenant):
        SevaBooking.objects.filter(pk=as_uuid(booking_id)).update(refund_due=False)


@transaction.atomic
def complete(*, actor: Any, tenant: Tenant, booking_id: Any) -> SevaBooking:
    _require(actor, tenant, Capability.SEVA_OPERATE)
    with tenant_context(tenant):
        booking = _locked(tenant, booking_id)
        _move(booking, BookingStatus.COMPLETED)
        booking.save(update_fields=["status", "updated_at"])
    audit.record("seva.completed", tenant=tenant, actor=actor, obj=booking, metadata={})
    return booking


def _release(booking: SevaBooking) -> None:
    instance = SevaInstance.objects.select_for_update().get(pk=booking.instance_id)
    instance.booked = max(instance.booked - booking.quantity, 0)
    instance.save(update_fields=["booked"])


@transaction.atomic
def cancel(*, actor: Any, tenant: Tenant, booking_id: Any, reason: str) -> SevaBooking:
    """Cancel and free the place. Money already received is marked ``refund_due``;
    the refund itself is made by the accounts team (``apps.payments``). The receipt
    stays."""
    _require(actor, tenant, Capability.SEVA_MANAGE)
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError(_("Please give a reason for cancelling."))
    with tenant_context(tenant):
        booking = _locked(tenant, booking_id)
        was_paid = booking.status == BookingStatus.CONFIRMED and booking.amount_paise > 0
        _move(booking, BookingStatus.CANCELLED)
        booking.cancel_reason = reason[:200]
        booking.refund_due = was_paid
        booking.save(update_fields=["status", "cancel_reason", "refund_due", "updated_at"])
        _release(booking)
    audit.record(
        "seva.cancelled", tenant=tenant, actor=actor, obj=booking, metadata={"refund_due": was_paid}
    )
    return booking


def expire_unpaid(tenant: Tenant, *, today: date | None = None) -> int:
    """Reserved bookings still unpaid after their day → EXPIRED; places are freed."""
    today = today or timezone.localdate()
    count = 0
    with tenant_context(tenant):
        ids = list(
            SevaBooking.objects.filter(
                status=BookingStatus.RESERVED, instance__date__lt=today
            ).values_list("pk", flat=True)
        )
        for booking_id in ids:
            with transaction.atomic():
                booking = _locked(tenant, booking_id)
                if booking.status != BookingStatus.RESERVED:
                    continue
                _move(booking, BookingStatus.EXPIRED)
                booking.save(update_fields=["status", "updated_at"])
                _release(booking)
                audit.record("seva.expired", tenant=tenant, obj=booking, metadata={})
                count += 1
    return count


# --- Reading ---------------------------------------------------------------------------------


def holding_count(seva: Seva, day: date) -> int:
    with tenant_context(seva.tenant):
        return sum(
            SevaBooking.objects.filter(
                seva=seva, instance__date=day, status__in=HOLDING
            ).values_list("quantity", flat=True)
        )
