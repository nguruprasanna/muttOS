"""ReservationService: availability, holds, booking, payment, completion, cancellation
with the resource's refund policy, and the deposit.

Every state change goes through ``_move`` (explicit state machine). Double booking is
impossible: the database refuses an overlapping holding reservation of the same
resource (exclusion constraint ``reservation_no_overlap``). The checks here only give
a friendlier message first; the constraint is what guarantees it under concurrency.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.backends.postgresql.psycopg_any import DateTimeTZRange
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.audit import service as audit
from apps.core.ids import as_uuid
from apps.core.money import format_inr
from apps.identity.permissions import has_capability
from apps.identity.roles import Capability
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant

from .models import (
    OCCUPYING,
    CancellationRule,
    DepositStatus,
    Reservation,
    ReservationChannel,
    ReservationStatus,
    Resource,
    ResourceBlackout,
    ResourceSlot,
)

C = Capability
S = ReservationStatus

ALLOWED: dict[str, set[str]] = {
    S.RESERVED: {S.CONFIRMED, S.CANCELLED, S.EXPIRED},
    S.CONFIRMED: {S.COMPLETED, S.CANCELLED},
    S.COMPLETED: set(),
    S.CANCELLED: set(),
    S.EXPIRED: set(),
}
# A hold that lapsed unpaid may come back ONLY when its money arrived late and the time
# is still free (``reinstate_paid``); never by an ordinary transition.
REINSTATE: dict[str, set[str]] = {S.EXPIRED: {S.CONFIRMED}}

OFFICE_MODES = ("CASH", "UPI", "CARD", "CHEQUE", "BANK_TRANSFER")
MAX_PHONE_HOLD_DAYS = 7
NO_OVERLAP = "reservation_no_overlap"


class InvalidTransition(ValidationError):
    pass


def _move(reservation: Reservation, to: str, allowed: dict[str, set[str]] = ALLOWED) -> None:
    if to not in allowed.get(reservation.status, set()):
        raise InvalidTransition(
            _("A booking that is '%(from)s' cannot become '%(to)s'.")
            % {"from": reservation.get_status_display(), "to": S(to).label}
        )
    reservation.status = to


def _require(actor: Any, tenant: Tenant, capability: Capability) -> None:
    if not has_capability(actor, tenant, capability):
        raise PermissionDenied(capability)


def _taken_message() -> str:
    return _("Sorry, that time has just been booked. Please choose another.")


def _is_overlap(exc: IntegrityError) -> bool:
    return NO_OVERLAP in str(exc)


# --- Time ranges -------------------------------------------------------------------------------


def _at(day: date, at: time) -> datetime:
    return timezone.make_aware(datetime.combine(day, at))


def slot_period(slot: ResourceSlot, day: date) -> tuple[datetime, datetime]:
    return _at(day, slot.start_time), _at(day, slot.end_time)


def night_period(resource: Resource, day: date, nights: int) -> tuple[datetime, datetime]:
    assert resource.check_in_time is not None and resource.check_out_time is not None
    return (
        _at(day, resource.check_in_time),
        _at(day + timedelta(days=nights), resource.check_out_time),
    )


def quote(resource: Resource, *, slot: ResourceSlot | None = None, nights: int = 0) -> int:
    """The rent (paise) for one slot, or for ``nights`` nights."""
    if resource.by_night:
        return resource.nightly_rate_paise * nights
    return slot.rent_paise if slot is not None else 0


# --- Availability ------------------------------------------------------------------------------


def _blackout(resource: Resource, first: date, last: date) -> ResourceBlackout | None:
    return (
        ResourceBlackout.objects.filter(start_date__lte=last, end_date__gte=first)
        .filter(Q(resource__isnull=True) | Q(resource=resource))
        .first()
    )


def rule_reason(
    resource: Resource,
    day: date,
    *,
    slot: ResourceSlot | None = None,
    nights: int = 0,
    staff: bool = False,
    now: datetime | None = None,
) -> str:
    """Why this cannot be booked (ignoring other bookings); "" = it can. The office may
    book inside the online notice period."""
    now = now or timezone.now()
    today = timezone.localdate(now)
    if not resource.active:
        return _("Not offered now.")
    if day < today:
        return _("This date has passed.")
    if day > today + timedelta(days=resource.advance_days):
        return _("Bookings open %(n)s days ahead.") % {"n": resource.advance_days}
    if resource.by_night:
        if not 1 <= nights <= resource.max_nights:
            return _("Choose between 1 and %(n)s nights.") % {"n": resource.max_nights}
        start, _end = night_period(resource, day, nights)
        last = day + timedelta(days=nights - 1)
    else:
        if slot is None or slot.resource_id != resource.pk or not slot.active:
            return _("Choose a session.")
        if slot.weekdays and day.weekday() not in slot.weekdays:
            return _("Not let on this day of the week.")
        start, _end = slot_period(slot, day)
        last = day
    if start <= now:
        return _("This time has passed.")
    if not staff and start - timedelta(hours=resource.notice_hours) <= now:
        return _("Online booking closes %(n)s hours before. Please call the mutt.") % {
            "n": resource.notice_hours
        }
    with tenant_context(resource.tenant):
        blackout = _blackout(resource, day, last)
    if blackout is not None:
        return blackout.reason or _("Not available on these dates.")
    return ""


def _occupied(
    resource: Resource, start: datetime, end: datetime
) -> list[tuple[datetime, datetime]]:
    with tenant_context(resource.tenant):
        rows = Reservation.objects.filter(
            resource=resource,
            status__in=OCCUPYING,
            period__overlap=DateTimeTZRange(start, end, "[)"),
        ).values_list("period", flat=True)
        return [(r.lower, r.upper) for r in rows]


def _clashes(busy: list[tuple[datetime, datetime]], start: datetime, end: datetime) -> bool:
    return any(s < end and start < e for s, e in busy)


@dataclass(frozen=True)
class SlotChoice:
    slot: ResourceSlot
    day: date
    reason: str
    booked: bool

    @property
    def open(self) -> bool:
        return not self.reason and not self.booked

    @property
    def value(self) -> str:
        return f"{self.day:%Y-%m-%d}|{self.slot.pk}"


@dataclass(frozen=True)
class DayRow:
    day: date
    choices: list[SlotChoice]


def active_slots(resource: Resource) -> list[ResourceSlot]:
    with tenant_context(resource.tenant):
        return list(resource.slots.filter(active=True).order_by("position", "start_time"))


def slot_grid(
    resource: Resource, *, start: date | None = None, days: int = 14, staff: bool = False
) -> list[DayRow]:
    """Each day × each session: free, booked, or why not."""
    start = start or timezone.localdate()
    slots = active_slots(resource)
    if not slots:
        return []
    busy = _occupied(resource, _at(start, time(0)), _at(start + timedelta(days=days), time(0)))
    rows = []
    for i in range(days):
        day = start + timedelta(days=i)
        choices = []
        for slot in slots:
            s, e = slot_period(slot, day)
            choices.append(
                SlotChoice(
                    slot,
                    day,
                    rule_reason(resource, day, slot=slot, staff=staff),
                    _clashes(busy, s, e),
                )
            )
        rows.append(DayRow(day, choices))
    return rows


@dataclass(frozen=True)
class NightChoice:
    day: date
    reason: str
    booked: bool

    @property
    def open(self) -> bool:
        return not self.reason and not self.booked

    @property
    def value(self) -> str:
        return f"{self.day:%Y-%m-%d}"


def night_grid(
    resource: Resource, *, start: date | None = None, days: int = 21, staff: bool = False
) -> list[NightChoice]:
    """Each night: free to check in, booked, or why not."""
    start = start or timezone.localdate()
    busy = _occupied(
        resource, _at(start, time(0)), _at(start + timedelta(days=days + 1), time(23, 59))
    )
    result = []
    for i in range(days):
        day = start + timedelta(days=i)
        s, e = night_period(resource, day, 1)
        result.append(
            NightChoice(
                day, rule_reason(resource, day, nights=1, staff=staff), _clashes(busy, s, e)
            )
        )
    return result


def is_free(resource: Resource, start: datetime, end: datetime) -> bool:
    return not _occupied(resource, start, end)


# --- Booking -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Payment:
    mode: str
    reference: str = ""


def _resource_for(tenant: Tenant, resource: Resource) -> None:
    if resource.tenant_id != tenant.pk:
        raise PermissionDenied("resource of another mutt")


@transaction.atomic
def reserve(
    *,
    tenant: Tenant,
    resource: Resource,
    day: date,
    channel: str,
    contact_name: str,
    slot: ResourceSlot | None = None,
    nights: int = 0,
    devotee: Any = None,
    actor: Any = None,
    occasion: str = "",
    guests: int | None = None,
    payment: Payment | None = None,
    hold_until: datetime | None = None,
    notes: str = "",
) -> Reservation:
    """Book a resource.

    * OFFICE (``reservation.operate``): paid now → CONFIRMED with a receipt.
    * PHONE (``reservation.operate``): held until ``hold_until`` (at most
      ``MAX_PHONE_HOLD_DAYS``, never past the start) while the devotee pays.
    * WEBSITE (anyone): held for ``PAYMENT_HOLD_MINUTES`` while the devotee pays online
      (only when the mutt has a working payment method).
    * MUTT_USE (``reservation.manage``): the mutt blocks the time for itself; no money.
    """
    _resource_for(tenant, resource)
    staff = channel in (ReservationChannel.OFFICE, ReservationChannel.PHONE)
    if staff:
        _require(actor, tenant, C.RESERVATION_OPERATE)
        if not resource.at_counter:
            raise ValidationError(_("This is not booked at the office."))
    elif channel == ReservationChannel.MUTT_USE:
        _require(actor, tenant, C.RESERVATION_MANAGE)
        staff = True
    elif channel == ReservationChannel.WEBSITE:
        if not resource.online:
            raise ValidationError(_("This cannot be booked online. Please contact the mutt."))
    else:
        raise ValidationError(_("Unknown booking channel."))
    if slot is not None and slot.resource_id != resource.pk:
        raise ValidationError(_("Choose a session."))
    nights = int(nights or 0) if resource.by_night else 0
    if resource.by_night:
        slot = None
    reason = rule_reason(resource, day, slot=slot, nights=nights, staff=staff)
    if reason:
        raise ValidationError(reason)
    if guests is not None and resource.capacity and guests > resource.capacity:
        raise ValidationError(
            _("%(name)s holds at most %(n)s people.")
            % {"name": resource.name, "n": resource.capacity}
        )
    contact_name = (contact_name or "").strip()[:150]
    if not contact_name:
        raise ValidationError(_("Please give the name of the person booking."))

    start, end = (
        night_period(resource, day, nights) if resource.by_night else slot_period(slot, day)  # type: ignore[arg-type]
    )
    if channel == ReservationChannel.MUTT_USE:
        rent = deposit = 0
    else:
        rent, deposit = quote(resource, slot=slot, nights=nights), resource.deposit_paise
    amount = rent + deposit
    now = timezone.now()
    hold = None
    mode, reference, paid_at = "", "", None
    if amount == 0:  # the mutt's own use, or a free resource
        status = S.CONFIRMED
    elif channel == ReservationChannel.OFFICE:
        if payment is None or payment.mode not in OFFICE_MODES:
            raise ValidationError(_("Choose how the money was paid."))
        status, mode, reference, paid_at = S.CONFIRMED, payment.mode, payment.reference, now
    elif channel == ReservationChannel.PHONE:
        if hold_until is None:
            raise ValidationError(_("Say until when the booking is held for payment."))
        if hold_until <= now or hold_until > now + timedelta(days=MAX_PHONE_HOLD_DAYS):
            raise ValidationError(_("Hold it for at most %(n)s days.") % {"n": MAX_PHONE_HOLD_DAYS})
        status, hold = S.RESERVED, min(hold_until, start)
    else:  # WEBSITE, paid
        from apps.payments.services import online_payment_ready

        if not online_payment_ready(tenant):
            raise ValidationError(
                _("Online payment is not available. Please book with the mutt office.")
            )
        status, hold = S.RESERVED, now + timedelta(minutes=settings.PAYMENT_HOLD_MINUTES)

    with tenant_context(tenant):
        if not is_free(resource, start, end):
            raise ValidationError(_taken_message())
        try:
            with transaction.atomic():
                reservation = Reservation.objects.create(
                    resource=resource,
                    slot=slot,
                    period=DateTimeTZRange(start, end, "[)"),
                    start_date=day,
                    nights=nights,
                    resource_name=resource.name,
                    slot_name=slot.name if slot else "",
                    devotee=devotee,
                    contact_name=contact_name,
                    occasion=(occasion or "").strip()[:120],
                    guests=guests,
                    rent_paise=rent,
                    deposit_paise=deposit,
                    amount_paise=amount,
                    status=status,
                    channel=channel,
                    payment_mode=mode,
                    payment_reference=(reference or "").strip()[:80],
                    paid_at=paid_at,
                    hold_expires_at=hold,
                    deposit_status=DepositStatus.HELD
                    if status == S.CONFIRMED and deposit
                    else DepositStatus.NONE,
                    notes=(notes or "").strip()[:300],
                    created_by=actor if getattr(actor, "pk", None) else None,
                )
        except IntegrityError as exc:
            if _is_overlap(exc):
                raise ValidationError(_taken_message()) from exc
            raise
        if status == S.CONFIRMED and amount > 0:
            from apps.receipts.services import issue_for_reservation

            issue_for_reservation(reservation)
    audit.record(
        "reservation.created",
        tenant=tenant,
        actor=actor,
        obj=reservation,
        metadata={"status": status, "channel": channel, "amount_paise": amount},
    )
    return reservation


def _locked(reservation_id: Any) -> Reservation:
    reservation = (
        Reservation.objects.select_for_update(of=("self",))
        .select_related("resource")
        .filter(pk=as_uuid(reservation_id))
        .first()
    )
    if reservation is None:
        raise ValidationError(_("That booking was not found."))
    return reservation


def _confirm(reservation: Reservation, *, mode: str, reference: str, paid_at: Any) -> None:
    reservation.payment_mode = mode
    reservation.payment_reference = (reference or "").strip()[:80]
    reservation.paid_at = paid_at
    reservation.hold_expires_at = None
    if reservation.deposit_paise:
        reservation.deposit_status = DepositStatus.HELD
    reservation.save(
        update_fields=[
            "status",
            "payment_mode",
            "payment_reference",
            "paid_at",
            "hold_expires_at",
            "deposit_status",
            "updated_at",
        ]
    )
    if reservation.amount_paise:
        from apps.receipts.services import issue_for_reservation

        issue_for_reservation(reservation)


@transaction.atomic
def record_payment(
    *, actor: Any, tenant: Tenant, reservation_id: Any, payment: Payment
) -> Reservation:
    """A held (phone) booking is paid at the office → CONFIRMED + receipt."""
    _require(actor, tenant, C.RESERVATION_OPERATE)
    if payment.mode not in OFFICE_MODES:
        raise ValidationError(_("Choose how the money was paid."))
    with tenant_context(tenant):
        reservation = _locked(reservation_id)
        _move(reservation, S.CONFIRMED)
        _confirm(
            reservation, mode=payment.mode, reference=payment.reference, paid_at=timezone.now()
        )
    audit.record(
        "reservation.paid",
        tenant=tenant,
        actor=actor,
        obj=reservation,
        metadata={"mode": payment.mode},
    )
    return reservation


def confirm_paid(
    *, tenant: Tenant, reservation_id: Any, mode: str, reference: str, paid_at: Any
) -> bool:
    """Called ONLY by the payment service once money is verified. Returns False when the
    booking is no longer waiting for payment (it lapsed or was cancelled)."""
    with tenant_context(tenant):
        reservation = _locked(reservation_id)
        if reservation.status != S.RESERVED:
            return False
        _move(reservation, S.CONFIRMED)
        _confirm(reservation, mode=mode, reference=reference, paid_at=paid_at)
    audit.record("reservation.paid", tenant=tenant, obj=reservation, metadata={"mode": mode})
    return True


def reinstate_paid(
    *, actor: Any, tenant: Tenant, reservation_id: Any, mode: str, reference: str, paid_at: Any
) -> Reservation:
    """Money for a lapsed hold arrived late: put it back if the time is still free."""
    _require(actor, tenant, C.FINANCE_APPROVE)
    with tenant_context(tenant):
        reservation = _locked(reservation_id)
        _move(reservation, S.CONFIRMED, REINSTATE)
        if reservation.period.lower <= timezone.now():
            raise ValidationError(_("The booked time has passed. Please refund instead."))
        try:
            with transaction.atomic():
                _confirm(reservation, mode=mode, reference=reference, paid_at=paid_at)
        except IntegrityError as exc:
            if _is_overlap(exc):
                raise ValidationError(
                    _("That time has been booked by someone else. Please refund instead.")
                ) from exc
            raise
    audit.record("reservation.reinstated", tenant=tenant, actor=actor, obj=reservation, metadata={})
    return reservation


def expire_hold(tenant: Tenant, reservation_id: Any) -> bool:
    """A hold whose time to pay ran out → EXPIRED; the time is free again."""
    with transaction.atomic(), tenant_context(tenant):
        reservation = _locked(reservation_id)
        if reservation.status != S.RESERVED:
            return False
        _move(reservation, S.EXPIRED)
        reservation.hold_expires_at = None
        reservation.save(update_fields=["status", "hold_expires_at", "updated_at"])
    audit.record("reservation.expired", tenant=tenant, obj=reservation, metadata={})
    return True


def expire_holds(tenant: Tenant) -> int:
    """Holds whose time ran out. A gateway is asked first (the devotee may have paid
    while its webhook is still on the way); a UPI claim being checked keeps the hold."""
    from apps.payments.models import AttemptStatus, OrderStatus, PaymentOrder
    from apps.payments.services import sync_order

    now = timezone.now()
    with tenant_context(tenant):
        due = list(
            Reservation.objects.filter(status=S.RESERVED, hold_expires_at__lt=now).values_list(
                "pk", flat=True
            )
        )
    count = 0
    for reservation_id in due:
        with tenant_context(tenant):
            order = PaymentOrder.objects.filter(reservation_id=reservation_id).first()
        if order is not None:
            sync_order(tenant, order)
            with tenant_context(tenant):
                order.refresh_from_db()
                if (
                    order.status == OrderStatus.PAID
                    or order.attempts.filter(status=AttemptStatus.CLAIMED).exists()
                ):
                    continue
        if expire_hold(tenant, reservation_id):
            count += 1
            if order is not None:
                with transaction.atomic(), tenant_context(tenant):
                    PaymentOrder.objects.filter(pk=order.pk).exclude(
                        status=OrderStatus.PAID
                    ).update(status=OrderStatus.EXPIRED)
    return count


@transaction.atomic
def complete(*, actor: Any, tenant: Tenant, reservation_id: Any) -> Reservation:
    """The event or stay has happened. The deposit (if any) is then returned or kept."""
    _require(actor, tenant, C.RESERVATION_OPERATE)
    with tenant_context(tenant):
        reservation = _locked(reservation_id)
        if reservation.status == S.CONFIRMED and reservation.period.lower > timezone.now():
            raise ValidationError(_("This booking has not started yet."))
        _move(reservation, S.COMPLETED)
        reservation.save(update_fields=["status", "updated_at"])
    audit.record("reservation.completed", tenant=tenant, actor=actor, obj=reservation, metadata={})
    return reservation


# --- Cancellation and refunds ------------------------------------------------------------------


@dataclass(frozen=True)
class RefundQuote:
    rent_back: int
    deposit_back: int
    percent: int
    days_before: int

    @property
    def total(self) -> int:
        return self.rent_back + self.deposit_back


def refund_quote(
    reservation: Reservation, *, by_mutt: bool = False, now: datetime | None = None
) -> RefundQuote:
    """What the resource's policy gives back if cancelled now. The mutt cancelling
    gives everything back. Nothing is owed for money not received."""
    now = now or timezone.now()
    days = (timezone.localtime(reservation.period.lower).date() - timezone.localdate(now)).days
    if not reservation.paid_at or reservation.amount_paise == 0:
        return RefundQuote(0, 0, 0, days)
    if by_mutt:
        return RefundQuote(reservation.rent_paise, reservation.deposit_paise, 100, days)
    with tenant_context(reservation.tenant):
        rule = (
            CancellationRule.objects.filter(
                resource_id=reservation.resource_id, days_before__lte=max(days, 0)
            )
            .order_by("-days_before")
            .first()
        )
    percent = rule.refund_percent if rule else 0
    rent_back = reservation.rent_paise * percent // 100
    return RefundQuote(rent_back, reservation.deposit_paise, percent, days)


def policy_lines(resource: Resource) -> list[str]:
    """The cancellation policy in words, for the devotee and the receipt."""
    with tenant_context(resource.tenant):
        rules = list(CancellationRule.objects.filter(resource=resource).order_by("-days_before"))
    lines = [
        _("Cancelled %(d)s or more days before: %(p)s%% of the rent back.")
        % {"d": r.days_before, "p": r.refund_percent}
        if r.days_before
        else _("Cancelled on the day: %(p)s%% of the rent back.") % {"p": r.refund_percent}
        for r in rules
    ]
    if not rules:
        lines.append(_("The rent is not refunded on cancellation."))
    elif rules[-1].days_before > 0:
        lines.append(_("Later than that: no rent back."))
    if resource.deposit_paise:
        lines.append(
            _("The deposit of %(d)s is returned in full on cancellation, or after the booking.")
            % {"d": format_inr(resource.deposit_paise)}
        )
    return lines


@transaction.atomic
def cancel(
    *, actor: Any, tenant: Tenant, reservation_id: Any, reason: str, by_mutt: bool = False
) -> Reservation:
    """Cancel and free the time. Money received is owed back per the policy
    (``refund_due_paise``); the accounts team makes the refund. The receipt stays."""
    _require(actor, tenant, C.RESERVATION_MANAGE)
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError(_("Please give a reason for cancelling."))
    with tenant_context(tenant):
        reservation = _locked(reservation_id)
        due = refund_quote(reservation, by_mutt=by_mutt)
        _move(reservation, S.CANCELLED)
        reservation.cancel_reason = reason[:200]
        reservation.cancelled_by_mutt = by_mutt
        reservation.refund_due_paise = due.total
        reservation.hold_expires_at = None
        if reservation.deposit_status == DepositStatus.HELD:
            reservation.deposit_note = _("Returned with the cancellation refund.")
        reservation.save(
            update_fields=[
                "status",
                "cancel_reason",
                "cancelled_by_mutt",
                "refund_due_paise",
                "hold_expires_at",
                "deposit_note",
                "updated_at",
            ]
        )
    audit.record(
        "reservation.cancelled",
        tenant=tenant,
        actor=actor,
        obj=reservation,
        metadata={"refund_due_paise": due.total, "by_mutt": by_mutt, "percent": due.percent},
    )
    return reservation


def online_payment(reservation: Reservation) -> Any:
    """The verified online / UPI payment for this booking, if it was paid that way."""
    from apps.payments.models import Payment, PaymentStatus

    with tenant_context(reservation.tenant):
        return (
            Payment.objects.filter(
                order__reservation=reservation, fulfilled=True, status=PaymentStatus.CAPTURED
            )
            .order_by("created_at")
            .first()
        )


def refund_cancelled(
    *, actor: Any, tenant: Tenant, reservation_id: Any, amount_paise: int, reference: str = ""
) -> Any:
    """Accounts approval: pay back a cancelled booking. Online / UPI payments go back
    through the payment service (idempotent: one cancellation refund per booking);
    money taken at the office is recorded as returned by hand."""
    _require(actor, tenant, C.FINANCE_APPROVE)
    with tenant_context(tenant):
        reservation = Reservation.objects.filter(pk=as_uuid(reservation_id)).first()
    if reservation is None or reservation.status != S.CANCELLED:
        raise ValidationError(_("Only a cancelled booking can be refunded."))
    key = f"cancel-{reservation.pk}"
    from apps.payments.models import Refund

    with tenant_context(tenant):
        existing = Refund.objects.filter(idempotency_key=key).first()
    if existing is not None:  # a double click or a retry: the same refund
        return existing
    if amount_paise <= 0 or amount_paise > reservation.refund_due_paise:
        raise ValidationError(
            _("You can refund at most %(n)s.") % {"n": format_inr(reservation.refund_due_paise)}
        )
    payment = online_payment(reservation)
    if payment is not None:
        from apps.payments.services import refund

        return refund(
            actor=actor,
            tenant=tenant,
            payment_id=payment.pk,
            amount_paise=amount_paise,
            reason=_("Booking cancelled: %(r)s") % {"r": reservation.cancel_reason},
            idempotency_key=key,
            reference=reference,
        )
    if not (reference or "").strip():
        raise ValidationError(_("Say how the money was returned (cash, UPI reference…)."))
    with transaction.atomic(), tenant_context(tenant):
        locked = _locked(reservation.pk)
        if amount_paise > locked.refund_due_paise:
            raise ValidationError(_("This refund has already been recorded."))
        locked.refund_due_paise -= amount_paise
        locked.deposit_note = (
            _("Refunded %(a)s: %(r)s")
            % {
                "a": format_inr(amount_paise),
                "r": reference.strip(),
            }
        )[:200]
        locked.save(update_fields=["refund_due_paise", "deposit_note", "updated_at"])
    audit.record(
        "reservation.refunded_offline",
        tenant=tenant,
        actor=actor,
        obj=reservation,
        metadata={"amount_paise": amount_paise},
    )
    return None


def refund_requested(tenant: Tenant, reservation_id: Any, amount_paise: int) -> None:
    """The payment service started a refund for this booking: less is now owed."""
    with tenant_context(tenant):
        reservation = Reservation.objects.filter(pk=as_uuid(reservation_id)).first()
        if reservation is None or reservation.status != S.CANCELLED:
            return
        Reservation.objects.filter(pk=reservation.pk).update(
            refund_due_paise=max(reservation.refund_due_paise - amount_paise, 0)
        )


# --- Deposit -------------------------------------------------------------------------------------


def settle_deposit(
    *,
    actor: Any,
    tenant: Tenant,
    reservation_id: Any,
    keep_paise: int,
    reason: str = "",
    reference: str = "",
) -> Reservation:
    """After the booking: return the deposit, less anything kept (damage, extra hours…)
    with a reason. Online / UPI payments are refunded through the payment service with
    a fixed key, so a double click can never return it twice."""
    _require(actor, tenant, C.FINANCE_APPROVE)
    reason, reference = (reason or "").strip(), (reference or "").strip()
    payment = None
    with transaction.atomic(), tenant_context(tenant):
        reservation = _locked(reservation_id)
        if reservation.status != S.COMPLETED:
            raise ValidationError(_("Mark the booking completed first."))
        if reservation.deposit_status != DepositStatus.HELD:
            raise ValidationError(_("The deposit has already been dealt with."))
        if not 0 <= keep_paise <= reservation.deposit_paise:
            raise ValidationError(
                _("You can keep at most %(n)s.") % {"n": format_inr(reservation.deposit_paise)}
            )
        if keep_paise and not reason:
            raise ValidationError(_("Please say why part of the deposit is kept."))
        back = reservation.deposit_paise - keep_paise
        payment = online_payment(reservation) if back else None
        if payment is not None:
            from apps.payments.models import Provider

            if payment.provider == Provider.UPI_DIRECT and not reference:
                raise ValidationError(
                    _("Send the money back from the mutt's account first, then enter its UTR.")
                )
            if back > payment.refundable_paise:
                raise ValidationError(_("More than this payment can still refund."))
        elif back and not reference:
            raise ValidationError(_("Say how the deposit was returned (cash, UPI reference…)."))
        reservation.deposit_returned_paise = back
        reservation.deposit_status = (
            DepositStatus.KEPT
            if back == 0
            else DepositStatus.RETURNED
            if keep_paise == 0
            else DepositStatus.PART_RETURNED
        )
        note = reason or _("Deposit returned.")
        if reference:
            note += f" ({reference})"
        reservation.deposit_note = note[:200]
        reservation.save(
            update_fields=["deposit_returned_paise", "deposit_status", "deposit_note", "updated_at"]
        )
    audit.record(
        "reservation.deposit_settled",
        tenant=tenant,
        actor=actor,
        obj=reservation,
        metadata={"returned_paise": back, "kept_paise": keep_paise},
    )
    if payment is not None:  # outside the lock: the gateway may be slow
        from apps.payments.services import refund

        refund(
            actor=actor,
            tenant=tenant,
            payment_id=payment.pk,
            amount_paise=back,
            reason=_("Deposit returned"),
            idempotency_key=f"deposit-{reservation.pk}",
            reference=reference,
            deposit_return=True,
        )
    return reservation


# --- Website payment ---------------------------------------------------------------------------


def description(reservation: Reservation) -> str:
    return f"{reservation.resource_name} – {reservation.when}"[:200]


def open_order(reservation: Reservation) -> Any:
    """The payment order for a held booking (website checkout, or a payment link the
    office sends for a phone booking). One per booking."""
    from apps.payments.models import PaymentOrder, Purpose
    from apps.payments.services import _new_order

    tenant = reservation.tenant
    if reservation.status != S.RESERVED or reservation.amount_paise == 0:
        raise ValidationError(_("This booking is not waiting for payment."))
    with tenant_context(tenant):
        existing = PaymentOrder.objects.filter(reservation=reservation).first()
        if existing is not None:
            return existing
        devotee = reservation.devotee
        return _new_order(
            tenant,
            idempotency_key=f"reservation:{reservation.pk}",
            purpose=Purpose.RESOURCE,
            reservation=reservation,
            description=description(reservation),
            amount_paise=reservation.amount_paise,
            payer_name=reservation.contact_name,
            payer_phone=devotee.phone if devotee else "",
            payer_email=devotee.email if devotee else "",
            expires_at=reservation.hold_expires_at
            or timezone.now() + timedelta(minutes=settings.PAYMENT_HOLD_MINUTES),
        )


def payment_link(*, actor: Any, tenant: Tenant, reservation_id: Any) -> Any:
    """The office sends a phone booking a link to pay online before the hold ends."""
    _require(actor, tenant, C.RESERVATION_OPERATE)
    from apps.payments.services import online_payment_ready

    if not online_payment_ready(tenant):
        raise ValidationError(_("Online payment is not set up (Payments → Settings)."))
    with tenant_context(tenant):
        reservation = Reservation.objects.filter(pk=as_uuid(reservation_id)).first()
    if reservation is None:
        raise ValidationError(_("That booking was not found."))
    order = open_order(reservation)
    audit.record(
        "reservation.payment_link", tenant=tenant, actor=actor, obj=reservation, metadata={}
    )
    return order


# --- Plan limit ----------------------------------------------------------------------------------


def resource_limit(tenant: Tenant) -> int | None:
    from apps.plans.services import plan_for

    return plan_for(tenant).max_resources


def save_resource(*, actor: Any, tenant: Tenant, resource: Resource) -> Resource:
    _require(actor, tenant, C.RESERVATION_MANAGE)
    with transaction.atomic(), tenant_context(tenant):
        if resource.active:
            limit = resource_limit(tenant)
            others = Resource.objects.filter(active=True).exclude(pk=resource.pk).count()
            if limit is not None and others + 1 > limit:
                raise ValidationError(
                    _(
                        "Your plan allows %(n)s hall(s) or room(s) to be offered. "
                        "Turn one off, or ask the platform team about a bigger plan."
                    )
                    % {"n": limit}
                )
        resource.save()
    audit.record(
        "reservation.resource_saved", tenant=tenant, actor=actor, obj=resource, metadata={}
    )
    return resource


# --- Setup: sessions, cancellation rules, blackout dates ---------------------------------------


def _own(tenant: Tenant, model: Any, pk: Any) -> Any:
    with tenant_context(tenant):
        row = model.objects.filter(pk=as_uuid(pk) if model is not CancellationRule else pk).first()
    if row is None:
        raise ValidationError(_("That was not found."))
    return row


def save_slot(*, actor: Any, tenant: Tenant, slot: ResourceSlot) -> ResourceSlot:
    _require(actor, tenant, C.RESERVATION_MANAGE)
    if slot.resource.tenant_id != tenant.pk or slot.resource.by_night:
        raise ValidationError(_("Sessions are for halls let by session."))
    if slot.end_time <= slot.start_time:
        raise ValidationError(_("The session must end after it starts (same day)."))
    with transaction.atomic(), tenant_context(tenant):
        slot.save()
    audit.record("reservation.slot_saved", tenant=tenant, actor=actor, obj=slot, metadata={})
    return slot


def remove_slot(*, actor: Any, tenant: Tenant, slot_id: Any) -> None:
    """Sessions are switched off, not deleted: past bookings keep their snapshot."""
    _require(actor, tenant, C.RESERVATION_MANAGE)
    slot = _own(tenant, ResourceSlot, slot_id)
    with transaction.atomic(), tenant_context(tenant):
        ResourceSlot.objects.filter(pk=slot.pk).update(active=False)
    audit.record("reservation.slot_removed", tenant=tenant, actor=actor, obj=slot, metadata={})


def save_rule(
    *, actor: Any, tenant: Tenant, resource: Resource, days_before: int, refund_percent: int
) -> CancellationRule:
    _require(actor, tenant, C.RESERVATION_MANAGE)
    if resource.tenant_id != tenant.pk:
        raise PermissionDenied("resource of another mutt")
    if not 0 <= days_before <= 365 or not 0 <= refund_percent <= 100:
        raise ValidationError(_("Days 0–365 and a refund of 0–100 %."))
    with transaction.atomic(), tenant_context(tenant):
        rule, _created = CancellationRule.objects.update_or_create(
            resource=resource, days_before=days_before, defaults={"refund_percent": refund_percent}
        )
    audit.record(
        "reservation.policy_saved",
        tenant=tenant,
        actor=actor,
        obj=resource,
        metadata={"days_before": days_before, "refund_percent": refund_percent},
    )
    return rule


def remove_rule(*, actor: Any, tenant: Tenant, rule_id: Any) -> None:
    _require(actor, tenant, C.RESERVATION_MANAGE)
    try:
        pk = int(rule_id)
    except (TypeError, ValueError) as exc:
        raise ValidationError(_("That was not found.")) from exc
    rule = _own(tenant, CancellationRule, pk)
    with transaction.atomic(), tenant_context(tenant):
        CancellationRule.objects.filter(pk=rule.pk).delete()
    audit.record(
        "reservation.policy_removed",
        tenant=tenant,
        actor=actor,
        obj=rule.resource,
        metadata={"days_before": rule.days_before},
    )


def add_blackout(
    *,
    actor: Any,
    tenant: Tenant,
    resource: Resource | None,
    start_date: date,
    end_date: date,
    reason: str = "",
) -> ResourceBlackout:
    """Close dates for booking. Existing bookings are NOT cancelled; they are listed so
    the office can contact the families."""
    _require(actor, tenant, C.RESERVATION_MANAGE)
    if resource is not None and resource.tenant_id != tenant.pk:
        raise PermissionDenied("resource of another mutt")
    if end_date < start_date:
        raise ValidationError(_("The end date is before the start date."))
    with transaction.atomic(), tenant_context(tenant):
        row = ResourceBlackout.objects.create(
            resource=resource, start_date=start_date, end_date=end_date, reason=reason.strip()[:120]
        )
    audit.record("reservation.blackout_added", tenant=tenant, actor=actor, obj=row, metadata={})
    return row


def remove_blackout(*, actor: Any, tenant: Tenant, blackout_id: Any) -> None:
    _require(actor, tenant, C.RESERVATION_MANAGE)
    try:
        pk = int(blackout_id)
    except (TypeError, ValueError) as exc:
        raise ValidationError(_("That was not found.")) from exc
    with transaction.atomic(), tenant_context(tenant):
        deleted, _rows = ResourceBlackout.objects.filter(pk=pk).delete()
    if not deleted:
        raise ValidationError(_("That was not found."))
    audit.record("reservation.blackout_removed", tenant=tenant, actor=actor, metadata={"id": pk})


def bookings_during(tenant: Tenant, blackout: ResourceBlackout) -> list[Reservation]:
    """Bookings already made for dates that are now closed."""
    with tenant_context(tenant):
        query = Reservation.objects.filter(
            status__in=OCCUPYING,
            start_date__gte=blackout.start_date,
            start_date__lte=blackout.end_date,
        )
        if blackout.resource_id:
            query = query.filter(resource_id=blackout.resource_id)
        return list(query)
