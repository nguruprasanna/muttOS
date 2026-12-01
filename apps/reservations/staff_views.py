"""Mutt console: hall / room bookings (week board, new booking, a booking's page with
payment, cancellation, refund and deposit) and the halls & rooms set-up. Views are
thin; ``apps.reservations.services`` does the work."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy
from django.views.decorators.http import require_http_methods

from apps.core.ids import as_uuid
from apps.core.money import rupees_to_paise
from apps.identity.decorators import tenant_any_capability_required, tenant_capability_required
from apps.identity.permissions import tenant_capabilities
from apps.identity.roles import Capability
from apps.tenants.context import tenant_context
from apps.tenants.routing import request_tenant_reverse

from . import services
from .models import (
    OCCUPYING,
    BookingUnit,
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
VIEW_CAPS = (C.RESERVATION_OPERATE, C.RESERVATION_MANAGE, C.FINANCE_APPROVE)
MODES = [
    ("CASH", _lazy("Cash")),
    ("UPI", _lazy("UPI")),
    ("CARD", _lazy("Card")),
    ("CHEQUE", _lazy("Cheque")),
    ("BANK_TRANSFER", _lazy("Bank transfer")),
]
WEEKDAYS = [
    (0, _lazy("Mon")),
    (1, _lazy("Tue")),
    (2, _lazy("Wed")),
    (3, _lazy("Thu")),
    (4, _lazy("Fri")),
    (5, _lazy("Sat")),
    (6, _lazy("Sun")),
]


def _url(request: HttpRequest, name: str, **kwargs: Any) -> str:
    return request_tenant_reverse(request, f"tenant:{name}", **kwargs)


def _errors(request: HttpRequest, exc: ValidationError) -> None:
    for message in exc.messages:
        messages.error(request, message)


def _day(value: str | None, default: date) -> date:
    try:
        return date.fromisoformat(value) if value else default
    except ValueError:
        return default


def _paise(value: str | None, *, allow_zero: bool = True) -> int:
    return rupees_to_paise(value or "0", allow_zero=allow_zero)


# --- Board and list ------------------------------------------------------------------------------


def _board(tenant: Any, start: date, days: int = 7) -> list[dict[str, Any]]:
    """One row per hall session (or per room); one cell per day."""
    from django.db.backends.postgresql.psycopg_any import DateTimeTZRange

    dates = [start + timedelta(days=i) for i in range(days)]
    window = DateTimeTZRange(
        timezone.make_aware(datetime.combine(start, time(0))),
        timezone.make_aware(datetime.combine(start + timedelta(days=days + 1), time(0))),
        "[)",
    )
    with tenant_context(tenant):
        resources = list(Resource.objects.filter(active=True).prefetch_related("slots"))
        taken = list(
            Reservation.objects.filter(status__in=OCCUPYING, period__overlap=window).order_by(
                "period"
            )
        )
    rows = []
    for resource in resources:
        mine = [r for r in taken if r.resource_id == resource.pk]
        cells: list[dict[str, Any]]
        if resource.by_night:
            cells = []
            for d in dates:
                s, e = services.night_period(resource, d, 1)
                hit = next((r for r in mine if r.period.lower < e and s < r.period.upper), None)
                cells.append({"day": d, "r": hit, "slot": None})
            rows.append({"resource": resource, "label": _("Nights"), "cells": cells})
            continue
        for slot in [s for s in resource.slots.all() if s.active]:
            cells = []
            for d in dates:
                s, e = services.slot_period(slot, d)
                hit = next((r for r in mine if r.period.lower < e and s < r.period.upper), None)
                closed = bool(slot.weekdays) and d.weekday() not in slot.weekdays
                cells.append({"day": d, "r": hit, "slot": slot, "closed": closed})
            rows.append({"resource": resource, "label": slot.name, "cells": cells})
    return rows


@tenant_any_capability_required(*VIEW_CAPS)
def reservations_page(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    today = timezone.localdate()
    start = _day(request.GET.get("start"), today)
    status = request.GET.get("status", "")
    with tenant_context(tenant):
        upcoming = Reservation.objects.filter(start_date__gte=today - timedelta(days=1))
        if status in ReservationStatus.values:
            upcoming = Reservation.objects.filter(status=status)
        rows = list(upcoming.select_related("receipt").order_by("period")[:200])
        held = Reservation.objects.filter(status=ReservationStatus.RESERVED).count()
        refunds = Reservation.objects.filter(
            status=ReservationStatus.CANCELLED, refund_due_paise__gt=0
        ).count()
        deposits = Reservation.objects.filter(
            status=ReservationStatus.COMPLETED, deposit_status=DepositStatus.HELD
        ).count()
        has_resources = Resource.objects.exists()
    caps = tenant_capabilities(request.user, tenant)
    return render(
        request,
        "console/reservations.html",
        {
            "nav": "reservations",
            "board": _board(tenant, start),
            "dates": [start + timedelta(days=i) for i in range(7)],
            "start": start,
            "prev": start - timedelta(days=7),
            "next": start + timedelta(days=7),
            "rows": rows,
            "status": status,
            "statuses": ReservationStatus.choices,
            "held": held,
            "refunds": refunds,
            "deposits": deposits,
            "has_resources": has_resources,
            "can_book": C.RESERVATION_OPERATE in caps,
            "can_manage": C.RESERVATION_MANAGE in caps,
        },
    )


# --- New booking -------------------------------------------------------------------------------


@tenant_capability_required(C.RESERVATION_OPERATE)
@require_http_methods(["GET", "POST"])
def reservation_new(request: HttpRequest) -> HttpResponse:
    from apps.devotees.services import find_or_create

    tenant = request.tenant  # type: ignore[attr-defined]
    caps = tenant_capabilities(request.user, tenant)
    data = request.POST if request.method == "POST" else request.GET
    with tenant_context(tenant):
        resources = list(Resource.objects.filter(active=True, at_counter=True))
        resource = next((r for r in resources if str(r.pk) == data.get("resource")), None)
        if resource is None and resources:
            resource = resources[0]
        slots = list(resource.slots.filter(active=True)) if resource else []
    day = _day(data.get("day"), timezone.localdate() + timedelta(days=1))
    if request.method == "POST" and resource is not None:
        how = request.POST.get("how", "paid")
        try:
            slot = next((s for s in slots if str(s.pk) == request.POST.get("slot")), None)
            guests = int(request.POST["guests"]) if request.POST.get("guests") else None
            nights = int(request.POST.get("nights") or 1)
            devotee = None
            if how != "mutt" and request.POST.get("phone", "").strip():
                devotee = find_or_create(
                    tenant=tenant,
                    name=request.POST.get("name", ""),
                    phone=request.POST.get("phone", ""),
                    email=request.POST.get("email", ""),
                    actor=request.user,
                    update_existing=True,
                )
            if how == "mutt":
                channel, payment, hold = ReservationChannel.MUTT_USE, None, None
            elif how == "hold":
                hold_day = _day(request.POST.get("hold_until"), timezone.localdate())
                channel, payment = ReservationChannel.PHONE, None
                hold = timezone.make_aware(datetime.combine(hold_day, time(20)))
            else:
                channel, hold = ReservationChannel.OFFICE, None
                payment = services.Payment(
                    request.POST.get("mode", ""), request.POST.get("reference", "")
                )
            reservation = services.reserve(
                tenant=tenant,
                resource=resource,
                day=day,
                slot=slot,
                nights=nights,
                channel=channel,
                actor=request.user,
                devotee=devotee,
                contact_name=request.POST.get("name", "")
                if how != "mutt"
                else (request.POST.get("name", "") or _("Mutt's own use")),
                occasion=request.POST.get("occasion", ""),
                guests=guests,
                payment=payment,
                hold_until=hold,
                notes=request.POST.get("notes", ""),
            )
        except ValueError:
            messages.error(request, _("Please check the numbers entered."))
        except ValidationError as exc:
            _errors(request, exc)
        except PermissionDenied:
            messages.error(request, _("Your role cannot do this."))
        else:
            if reservation.status == ReservationStatus.RESERVED:
                messages.success(
                    request, _("Held for payment. Send the payment link or take the money.")
                )
            else:
                messages.success(request, _("Booked."))
            return HttpResponseRedirect(_url(request, "reservation", reservation_id=reservation.pk))
    availability: Any = []
    if resource is not None:
        availability = (
            services.night_grid(resource, start=day, days=14, staff=True)
            if resource.by_night
            else services.slot_grid(resource, start=day, days=7, staff=True)
        )
    return render(
        request,
        "console/reservation_new.html",
        {
            "nav": "reservations",
            "resources": resources,
            "resource": resource,
            "slots": slots,
            "day": day,
            "availability": availability,
            "modes": MODES,
            "post": request.POST,
            "max_hold": timezone.localdate() + timedelta(days=services.MAX_PHONE_HOLD_DAYS),
            "can_block": C.RESERVATION_MANAGE in caps,
            "policy": services.policy_lines(resource) if resource else [],
        },
    )


# --- One booking -------------------------------------------------------------------------------


@tenant_any_capability_required(*VIEW_CAPS)
@require_http_methods(["GET", "POST"])
def reservation_detail(request: HttpRequest, reservation_id: Any) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    with tenant_context(tenant):
        reservation = (
            Reservation.objects.select_related("resource", "devotee", "receipt")
            .filter(pk=as_uuid(reservation_id))
            .first()
        )
    if reservation is None:
        raise Http404
    if request.method == "POST":
        action, kwargs = (
            request.POST.get("action", ""),
            {
                "actor": request.user,
                "tenant": tenant,
                "reservation_id": reservation.pk,
            },
        )
        try:
            if action == "pay":
                services.record_payment(
                    payment=services.Payment(
                        request.POST.get("mode", ""), request.POST.get("reference", "")
                    ),
                    **kwargs,
                )
                messages.success(request, _("Paid. The receipt has been issued."))
            elif action == "link":
                services.payment_link(**kwargs)
                messages.success(request, _("Payment link ready. Share it with the devotee."))
            elif action == "complete":
                services.complete(**kwargs)
                messages.success(request, _("Marked as completed."))
            elif action == "cancel":
                services.cancel(
                    reason=request.POST.get("reason", ""),
                    by_mutt=request.POST.get("by_mutt") == "1",
                    **kwargs,
                )
                messages.success(request, _("Cancelled; the time is free again."))
            elif action == "refund":
                services.refund_cancelled(
                    amount_paise=_paise(request.POST.get("amount"), allow_zero=False),
                    reference=request.POST.get("reference", ""),
                    **kwargs,
                )
                messages.success(request, _("Refund recorded."))
            elif action == "deposit":
                services.settle_deposit(
                    keep_paise=_paise(request.POST.get("keep")),
                    reason=request.POST.get("reason", ""),
                    reference=request.POST.get("reference", ""),
                    **kwargs,
                )
                messages.success(request, _("Deposit settled."))
            else:
                raise ValidationError(_("Unknown action."))
        except ValidationError as exc:
            _errors(request, exc)
        except PermissionDenied:
            messages.error(request, _("Your role cannot do this."))
        return HttpResponseRedirect(request.path)

    from apps.payments.models import PaymentOrder

    with tenant_context(tenant):
        order = PaymentOrder.objects.filter(reservation=reservation).first()
        claims = list(order.attempts.filter(status="CLAIMED")) if order else []
    payment = services.online_payment(reservation)
    caps = tenant_capabilities(request.user, tenant)
    pay_link = ""
    if order is not None:
        pay_link = request.build_absolute_uri(_url(request, "pay", token=order.public_token))
    return render(
        request,
        "console/reservation_detail.html",
        {
            "nav": "reservations",
            "r": reservation,
            "order": order,
            "pay_link": pay_link,
            "claims": claims,
            "payment": payment,
            "quote": services.refund_quote(reservation),
            "quote_by_mutt": services.refund_quote(reservation, by_mutt=True),
            "started": reservation.period.lower <= timezone.now(),
            "modes": MODES,
            "can_operate": C.RESERVATION_OPERATE in caps,
            "can_manage": C.RESERVATION_MANAGE in caps,
            "can_approve": C.FINANCE_APPROVE in caps,
            "online_ready": _online_ready(tenant),
            "policy": services.policy_lines(reservation.resource),
        },
    )


def _online_ready(tenant: Any) -> bool:
    from apps.payments.services import online_payment_ready

    return online_payment_ready(tenant)


# --- Set-up: halls and rooms --------------------------------------------------------------------


class ResourceForm(forms.ModelForm):
    rate = forms.CharField(label=_lazy("Rent per night in ₹ (rooms)"), required=False, initial="0")
    deposit = forms.CharField(label=_lazy("Refundable deposit in ₹"), required=False, initial="0")

    class Meta:
        model = Resource
        fields = [
            "name",
            "kind",
            "unit",
            "description",
            "facilities",
            "capacity",
            "check_in_time",
            "check_out_time",
            "max_nights",
            "advance_days",
            "notice_hours",
            "terms",
            "online",
            "at_counter",
            "active",
            "position",
        ]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "facilities": forms.Textarea(attrs={"rows": 3}),
            "terms": forms.Textarea(attrs={"rows": 4}),
            "check_in_time": forms.TimeInput(attrs={"type": "time"}),
            "check_out_time": forms.TimeInput(attrs={"type": "time"}),
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            from apps.core.templatetags.money import rupees

            self.fields["rate"].initial = rupees(self.instance.nightly_rate_paise)
            self.fields["deposit"].initial = rupees(self.instance.deposit_paise)

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        try:
            data["rate_paise"] = rupees_to_paise(data.get("rate") or "0", allow_zero=True)
            data["deposit_paise"] = rupees_to_paise(data.get("deposit") or "0", allow_zero=True)
        except ValidationError as exc:
            raise forms.ValidationError(exc.messages) from exc
        if data.get("unit") == BookingUnit.NIGHT:
            cin, cout = data.get("check_in_time"), data.get("check_out_time")
            if not cin or not cout:
                raise forms.ValidationError(_("Rooms need a check-in and a check-out time."))
            if cout > cin:
                raise forms.ValidationError(
                    _(
                        "Check-out must be no later than check-in "
                        "(e.g. out by 11:00, in from 12:00)."
                    )
                )
            if not data["rate_paise"]:
                raise forms.ValidationError(_("Give the rent per night."))
        return data

    def save(self, commit: bool = True) -> Resource:
        resource = super().save(commit=False)
        resource.nightly_rate_paise = self.cleaned_data["rate_paise"]
        resource.deposit_paise = self.cleaned_data["deposit_paise"]
        return resource


@tenant_capability_required(C.RESERVATION_MANAGE)
@require_http_methods(["GET", "POST"])
def resources_page(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    affected: list[Reservation] = []
    if request.method == "POST":
        action = request.POST.get("action", "")
        try:
            if action == "add_blackout":
                resource = None
                if request.POST.get("resource"):
                    with tenant_context(tenant):
                        resource = Resource.objects.filter(
                            pk=as_uuid(request.POST["resource"])
                        ).first()
                    if resource is None:
                        raise ValidationError(_("Choose a hall or room."))
                start = _day(request.POST.get("start_date"), timezone.localdate())
                row = services.add_blackout(
                    actor=request.user,
                    tenant=tenant,
                    resource=resource,
                    start_date=start,
                    end_date=_day(request.POST.get("end_date"), start),
                    reason=request.POST.get("reason", ""),
                )
                affected = services.bookings_during(tenant, row)
                messages.success(request, _("Those dates are now closed for booking."))
                if affected:
                    messages.warning(
                        request,
                        _(
                            "%(n)s booking(s) already made for those dates are NOT cancelled. "
                            "Contact the families, then cancel if needed."
                        )
                        % {"n": len(affected)},
                    )
            elif action == "remove_blackout":
                services.remove_blackout(
                    actor=request.user, tenant=tenant, blackout_id=request.POST.get("blackout")
                )
                messages.success(request, _("Dates opened again."))
            else:
                raise ValidationError(_("Unknown action."))
        except ValidationError as exc:
            _errors(request, exc)
        if not affected:
            return HttpResponseRedirect(request.path)
    with tenant_context(tenant):
        resources = list(Resource.objects.prefetch_related("slots"))
        blackouts = list(
            ResourceBlackout.objects.filter(end_date__gte=timezone.localdate()).select_related(
                "resource"
            )
        )
    return render(
        request,
        "console/resources.html",
        {
            "nav": "resources",
            "resources": resources,
            "blackouts": blackouts,
            "affected": affected,
            "limit": services.resource_limit(tenant),
        },
    )


@tenant_capability_required(C.RESERVATION_MANAGE)
@require_http_methods(["GET", "POST"])
def resource_edit(request: HttpRequest, resource_id: Any = None) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    resource = None
    if resource_id:
        with tenant_context(tenant):
            resource = Resource.objects.filter(pk=as_uuid(resource_id)).first()
        if resource is None:
            raise Http404
    action = request.POST.get("action", "save")
    form = ResourceForm(
        request.POST if request.method == "POST" and action == "save" else None, instance=resource
    )
    if request.method == "POST":
        if action == "save":
            if form.is_valid():
                try:
                    saved = services.save_resource(
                        actor=request.user, tenant=tenant, resource=form.save(commit=False)
                    )
                except ValidationError as exc:
                    for message in exc.messages:
                        form.add_error(None, message)
                else:
                    messages.success(request, _("Saved."))
                    return HttpResponseRedirect(_url(request, "resource", resource_id=saved.pk))
        elif resource is not None:
            try:
                _setup_action(request, tenant, resource, action)
            except ValidationError as exc:
                _errors(request, exc)
            except ValueError:
                messages.error(request, _("Please check the numbers entered."))
            return HttpResponseRedirect(request.path)
    slots: list[ResourceSlot] = []
    rules: list[CancellationRule] = []
    if resource is not None:
        with tenant_context(tenant):
            slots = list(resource.slots.filter(active=True))
            rules = list(resource.cancellation_rules.all())
    return render(
        request,
        "console/resource_edit.html",
        {
            "nav": "resources",
            "form": form,
            "resource": resource,
            "slots": slots,
            "rules": rules,
            "weekdays": WEEKDAYS,
            "policy": services.policy_lines(resource) if resource else [],
        },
    )


def _setup_action(request: HttpRequest, tenant: Any, resource: Resource, action: str) -> None:
    post = request.POST
    if action == "add_slot":
        try:
            start = time.fromisoformat(post.get("start_time", ""))
            end = time.fromisoformat(post.get("end_time", ""))
        except ValueError as exc:
            raise ValidationError(_("Give the session's start and end time.")) from exc
        name = post.get("name", "").strip()[:60]
        if not name:
            raise ValidationError(_("Give the session a name (e.g. Morning)."))
        services.save_slot(
            actor=request.user,
            tenant=tenant,
            slot=ResourceSlot(
                resource=resource,
                name=name,
                start_time=start,
                end_time=end,
                weekdays=sorted({int(d) for d in post.getlist("weekdays") if d.isdigit()}),
                rent_paise=rupees_to_paise(post.get("rent") or "0", allow_zero=True),
                position=int(post.get("position") or 0),
            ),
        )
        messages.success(request, _("Session added."))
    elif action == "remove_slot":
        services.remove_slot(actor=request.user, tenant=tenant, slot_id=post.get("slot"))
        messages.success(request, _("Session removed."))
    elif action == "add_rule":
        services.save_rule(
            actor=request.user,
            tenant=tenant,
            resource=resource,
            days_before=int(post.get("days_before") or 0),
            refund_percent=int(post.get("refund_percent") or 0),
        )
        messages.success(request, _("Cancellation policy updated."))
    elif action == "remove_rule":
        services.remove_rule(actor=request.user, tenant=tenant, rule_id=post.get("rule"))
        messages.success(request, _("Cancellation policy updated."))
    else:
        raise ValidationError(_("Unknown action."))
