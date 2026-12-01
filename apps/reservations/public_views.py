"""Public pages: the mutt's halls and rooms, their free dates, and online booking
(the time is held while the devotee pays on the pay page). Booked times show only as
"booked" – never who booked them."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from django import forms
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy
from django.views.decorators.http import require_http_methods

from apps.core.ids import as_uuid
from apps.core.ratelimit import client_ip, hit
from apps.payments.services import online_payment_ready
from apps.sevas.public_views import _site
from apps.tenants.context import tenant_context

from . import services
from .models import ReservationChannel, Resource


def halls(request: HttpRequest) -> HttpResponse:
    context = _site(request, _("Halls & rooms"))
    with tenant_context(context["tenant"]):
        context["resources"] = list(
            Resource.objects.filter(active=True)
            .prefetch_related("slots")
            .order_by("position", "name")
        )
    return render(request, "sites/halls.html", context)


class HallBookingForm(forms.Form):
    # "YYYY-MM-DD" (rooms) or "YYYY-MM-DD|<session id>" (halls), from the radio grid.
    pick = forms.CharField(
        max_length=60, error_messages={"required": _lazy("Choose a free date first.")}
    )
    nights = forms.IntegerField(
        label=_lazy("Nights"), min_value=1, max_value=30, initial=1, required=False
    )
    name = forms.CharField(label=_lazy("Your name"), max_length=150)
    phone = forms.CharField(label=_lazy("Mobile number"), max_length=20)
    email = forms.EmailField(label=_lazy("Email (for the receipt, optional)"), required=False)
    occasion = forms.CharField(
        label=_lazy("Occasion (e.g. upanayana, wedding)"), max_length=120, required=False
    )
    guests = forms.IntegerField(label=_lazy("Number of guests"), min_value=1, required=False)
    accept = forms.BooleanField(label=_lazy("I have read the rules and the cancellation policy."))

    def clean_pick(self) -> tuple[date, str]:
        day, _sep, slot = self.cleaned_data["pick"].partition("|")
        try:
            return date.fromisoformat(day), slot
        except ValueError as exc:
            raise forms.ValidationError(_("Choose a free date first.")) from exc


@require_http_methods(["GET", "POST"])
def hall_book(request: HttpRequest, resource_id: Any) -> HttpResponse:
    from apps.devotees.services import find_or_create
    from apps.reservations.services import open_order

    context = _site(request, _("Book"))
    tenant = context["tenant"]
    with tenant_context(tenant):
        resource = Resource.objects.filter(pk=as_uuid(resource_id), active=True).first()
    if resource is None:
        raise Http404
    try:
        start = date.fromisoformat(request.GET.get("from", "")) if request.GET.get("from") else None
    except ValueError:
        start = None
    today = timezone.localdate()
    start = max(start or today, today)
    form = HallBookingForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if not hit("hall-book", client_ip(request), limit=10, window_seconds=3600):
            form.add_error(None, _("Too many bookings from this connection. Please try later."))
        else:
            data = form.cleaned_data
            day, slot_id = data["pick"]
            slot = None
            if not resource.by_night:
                with tenant_context(tenant):
                    slot = resource.slots.filter(pk=as_uuid(slot_id), active=True).first()
            try:
                with transaction.atomic():
                    devotee = find_or_create(
                        tenant=tenant,
                        name=data["name"],
                        phone=data["phone"],
                        email=data["email"] or "",
                    )
                    reservation = services.reserve(
                        tenant=tenant,
                        resource=resource,
                        day=day,
                        slot=slot,
                        nights=data["nights"] or 1,
                        channel=ReservationChannel.WEBSITE,
                        devotee=devotee,
                        contact_name=data["name"],
                        occasion=data["occasion"],
                        guests=data["guests"],
                    )
                    order = open_order(reservation) if reservation.status == "RESERVED" else None
            except ValidationError as exc:
                for message in exc.messages:
                    form.add_error(None, message)
            else:
                if order is not None:  # the time is held while they pay
                    return HttpResponseRedirect(f"../../pay/{order.public_token}/")
                receipt = getattr(reservation, "receipt", None)
                if receipt is not None:
                    return HttpResponseRedirect(f"/r/{receipt.public_token}/")
                context["booked"] = reservation
    days = 21 if resource.by_night else 14
    grid: Any = (
        services.night_grid(resource, start=start, days=days)
        if resource.by_night
        else services.slot_grid(resource, start=start, days=days)
    )
    context.update(
        {
            "resource": resource,
            "grid": grid,
            "slots": services.active_slots(resource),
            "form": form,
            "chosen": request.POST.get("pick", ""),
            "policy": services.policy_lines(resource),
            "can_book_online": resource.online and online_payment_ready(tenant),
            "start": start,
            "later": start + timedelta(days=days),
            "earlier": start - timedelta(days=days) if start > today else None,
        }
    )
    context["page"].title = resource.name
    return render(request, "sites/hall_book.html", context)
