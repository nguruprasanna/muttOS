"""Mutt console: the counter (phone → devotee → seva/donation → pay → receipt),
bookings, and the seva catalogue. Views are thin; services do the work."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy
from django.views.decorators.http import require_http_methods, require_POST

from apps.core.ids import as_uuid
from apps.core.money import rupees_to_paise
from apps.identity.decorators import tenant_any_capability_required, tenant_capability_required
from apps.identity.permissions import tenant_capabilities
from apps.identity.roles import Capability
from apps.tenants.context import tenant_context
from apps.tenants.routing import request_tenant_reverse

from . import catalogue, services
from .models import (
    BookingChannel,
    BookingStatus,
    FieldKind,
    PaymentMode,
    SankalpaFieldDefinition,
    Seva,
    SevaBooking,
    SevaInstance,
)

C = Capability
COUNTER_KEY = "muttos_counter_devotee"
MODES = [(m.value, m.label) for m in PaymentMode if m not in (PaymentMode.FREE, PaymentMode.ONLINE)]


def _url(request: HttpRequest, name: str, **kwargs: Any) -> str:
    return request_tenant_reverse(request, f"tenant:{name}", **kwargs)


def _errors(request: HttpRequest, exc: ValidationError) -> None:
    for message in exc.messages:
        messages.error(request, message)


# --- Counter ---------------------------------------------------------------------------------


def _counter_devotee(request: HttpRequest) -> Any:
    from apps.devotees.models import Devotee

    data = request.session.get(COUNTER_KEY) or {}
    if data.get("tenant") != str(request.tenant.pk):  # type: ignore[attr-defined]
        return None
    with tenant_context(request.tenant):  # type: ignore[attr-defined]
        return (
            Devotee.objects.filter(pk=as_uuid(str(data.get("devotee") or ""))).first()
            if data.get("devotee")
            else None
        )


def _set_counter_devotee(request: HttpRequest, devotee: Any) -> None:
    request.session[COUNTER_KEY] = (
        {"tenant": str(request.tenant.pk), "devotee": str(devotee.pk)} if devotee else None  # type: ignore[attr-defined]
    )


@tenant_any_capability_required(C.SEVA_OPERATE, C.DONATION_RECORD)
@require_http_methods(["GET", "POST"])
def counter(request: HttpRequest) -> HttpResponse:
    from apps.devotees import services as devotees

    tenant = request.tenant  # type: ignore[attr-defined]
    caps = tenant_capabilities(request.user, tenant)
    action = request.POST.get("action", "")
    if action == "reset":
        _set_counter_devotee(request, None)
        return HttpResponseRedirect(_url(request, "counter"))
    if action == "find":
        phone = request.POST.get("phone", "")
        try:
            devotee = devotees.find_by_phone(tenant, phone)
        except ValidationError as exc:
            _errors(request, exc)
            return HttpResponseRedirect(_url(request, "counter"))
        if devotee is not None:
            _set_counter_devotee(request, devotee)
            return HttpResponseRedirect(_url(request, "counter"))
        return render(
            request,
            "console/counter.html",
            {"nav": "counter", "step": "new", "phone": devotees.clean_phone(phone), "caps": caps},
        )
    if action == "new":
        try:
            devotee = devotees.find_or_create(
                tenant=tenant,
                name=request.POST.get("name", ""),
                phone=request.POST.get("phone", ""),
                email=request.POST.get("email", ""),
                gotra=request.POST.get("gotra", ""),
                nakshatra=request.POST.get("nakshatra", ""),
                actor=request.user,
                update_existing=True,
            )
        except ValidationError as exc:
            _errors(request, exc)
            return render(
                request,
                "console/counter.html",
                {
                    "nav": "counter",
                    "step": "new",
                    "phone": request.POST.get("phone", ""),
                    "caps": caps,
                },
            )
        _set_counter_devotee(request, devotee)
        return HttpResponseRedirect(_url(request, "counter"))

    devotee = _counter_devotee(request)
    context: dict[str, Any] = {"nav": "counter", "devotee": devotee, "caps": caps, "modes": MODES}
    if devotee is None:
        context["step"] = "find"
        return render(request, "console/counter.html", context)

    seva_id, give = request.GET.get("seva"), request.GET.get("donation")
    if seva_id and C.SEVA_OPERATE in caps:
        with tenant_context(tenant):
            seva = Seva.objects.filter(pk=as_uuid(seva_id), active=True, at_counter=True).first()
        if seva is None:
            raise Http404
        context.update(
            {
                "step": "seva",
                "seva": seva,
                "days": services.choices(seva, count=10, staff=True),
                "fields": services.fields_for(seva),
                "today": timezone.localdate(),
            }
        )
        return render(request, "console/counter.html", context)
    if give and C.DONATION_RECORD in caps:
        from apps.campaigns.models import Campaign, CampaignStatus, Fund
        from apps.campaigns.services import general_fund

        general_fund(tenant)
        with tenant_context(tenant):
            context["funds"] = list(Fund.objects.filter(active=True))
            context["campaigns"] = list(
                Campaign.objects.filter(status=CampaignStatus.ACTIVE).select_related("fund")
            )
        from apps.donations.services import tax_profile

        context.update({"step": "donation", "profile": tax_profile(tenant)})
        return render(request, "console/counter.html", context)

    with tenant_context(tenant):
        context["sevas"] = list(Seva.objects.filter(active=True, at_counter=True))
        context["recent"] = list(
            SevaBooking.objects.filter(devotee=devotee)
            .select_related("receipt")
            .order_by("-created_at")[:5]
        )
    context["step"] = "what"
    return render(request, "console/counter.html", context)


@tenant_capability_required(C.SEVA_OPERATE)
@require_POST
def counter_book(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    devotee = _counter_devotee(request)
    if devotee is None:
        return HttpResponseRedirect(_url(request, "counter"))
    with tenant_context(tenant):
        seva = Seva.objects.filter(pk=as_uuid(request.POST.get("seva")), active=True).first()
    if seva is None:
        raise Http404
    back = f"{_url(request, 'counter')}?seva={seva.pk}"
    try:
        day = date.fromisoformat(request.POST.get("day", ""))
        quantity = int(request.POST.get("quantity") or 1)
    except ValueError:
        messages.error(request, _("Choose the day."))
        return HttpResponseRedirect(back)
    reserve = request.POST.get("pay_later") == "1"
    try:
        booking = services.book(
            tenant=tenant,
            seva=seva,
            day=day,
            devotee=devotee,
            channel=BookingChannel.PHONE if reserve else BookingChannel.COUNTER,
            actor=request.user,
            quantity=quantity,
            performed_for=request.POST.get("performed_for", ""),
            sankalpa={k[6:]: str(v) for k, v in request.POST.items() if k.startswith("field_")},
            payment=None
            if reserve
            else services.Payment(request.POST.get("mode", ""), request.POST.get("reference", "")),
            postal_address=request.POST.get("postal_address", ""),
        )
    except ValidationError as exc:
        _errors(request, exc)
        return HttpResponseRedirect(back)
    if booking.status == BookingStatus.RESERVED:
        messages.success(request, _("Reserved. Take the payment when the devotee comes."))
        return HttpResponseRedirect(_url(request, "bookings"))
    messages.success(request, _("Booked and paid. Receipt %(n)s.") % {"n": booking.receipt.number})
    return HttpResponseRedirect(_url(request, "staff_receipt", receipt_id=booking.receipt.pk))


@tenant_capability_required(C.DONATION_RECORD)
@require_POST
def counter_donate(request: HttpRequest) -> HttpResponse:
    from apps.campaigns.models import Campaign, Fund
    from apps.donations import services as donations

    tenant = request.tenant  # type: ignore[attr-defined]
    devotee = _counter_devotee(request)
    if devotee is None:
        return HttpResponseRedirect(_url(request, "counter"))
    back = f"{_url(request, 'counter')}?donation=1"
    with tenant_context(tenant):
        campaign = Campaign.objects.filter(pk=as_uuid(request.POST.get("campaign") or None)).first()
        fund = (
            campaign.fund
            if campaign
            else Fund.objects.filter(pk=as_uuid(request.POST.get("fund") or None)).first()
        )
    try:
        donation = donations.record(
            actor=request.user,
            tenant=tenant,
            amount_paise=rupees_to_paise(request.POST.get("amount", "")),
            fund=fund,
            campaign=campaign,
            payment_mode=request.POST.get("mode", ""),
            payment_reference=request.POST.get("reference", ""),
            devotee=devotee,
            donor_pan=request.POST.get("pan", ""),
            foreign=request.POST.get("foreign") == "1",
            show_name_publicly=request.POST.get("show_name") == "1",
        )
    except ValidationError as exc:
        _errors(request, exc)
        return HttpResponseRedirect(back)
    messages.success(
        request, _("Donation recorded. Receipt %(n)s.") % {"n": donation.receipt.number}
    )
    return HttpResponseRedirect(_url(request, "staff_receipt", receipt_id=donation.receipt.pk))


# --- Bookings --------------------------------------------------------------------------------


@tenant_any_capability_required(C.SEVA_OPERATE, C.SEVA_MANAGE)
@require_http_methods(["GET", "POST"])
def bookings(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    if request.method == "POST":
        action, booking_id = request.POST.get("action"), request.POST.get("booking")
        try:
            if action == "complete":
                services.complete(actor=request.user, tenant=tenant, booking_id=booking_id)
                messages.success(request, _("Marked as performed."))
            elif action == "pay":
                booking = services.record_payment(
                    actor=request.user,
                    tenant=tenant,
                    booking_id=booking_id,
                    payment=services.Payment(
                        request.POST.get("mode", ""), request.POST.get("reference", "")
                    ),
                )
                messages.success(request, _("Paid. Receipt %(n)s.") % {"n": booking.receipt.number})
            elif action == "cancel":
                services.cancel(
                    actor=request.user,
                    tenant=tenant,
                    booking_id=booking_id,
                    reason=request.POST.get("reason", ""),
                )
                messages.success(request, _("Booking cancelled; the place is free again."))
            else:
                raise ValidationError(_("Unknown action."))
        except ValidationError as exc:
            _errors(request, exc)
        return HttpResponseRedirect(request.get_full_path())

    try:
        day = (
            date.fromisoformat(request.GET.get("day", ""))
            if request.GET.get("day")
            else timezone.localdate()
        )
    except ValueError:
        day = timezone.localdate()
    status = request.GET.get("status", "")
    with tenant_context(tenant):
        rows = (
            SevaBooking.objects.filter(instance__date=day)
            .select_related("instance", "receipt")
            .prefetch_related("sankalpa")
            .order_by("seva_name", "created_at")
        )
        if status in BookingStatus.values:
            rows = rows.filter(status=status)
        reserved = SevaBooking.objects.filter(status=BookingStatus.RESERVED).count()
        instances = list(
            SevaInstance.objects.filter(date=day).select_related("seva").order_by("seva__name")
        )
    return render(
        request,
        "console/bookings.html",
        {
            "nav": "bookings",
            "day": day,
            "prev": day - timedelta(days=1),
            "next": day + timedelta(days=1),
            "rows": list(rows),
            "instances": instances,
            "status": status,
            "statuses": BookingStatus.choices,
            "reserved": reserved,
            "modes": MODES,
            "can_cancel": C.SEVA_MANAGE in tenant_capabilities(request.user, tenant),
        },
    )


# --- Catalogue -------------------------------------------------------------------------------


WEEKDAYS = [
    (0, _lazy("Mon")),
    (1, _lazy("Tue")),
    (2, _lazy("Wed")),
    (3, _lazy("Thu")),
    (4, _lazy("Fri")),
    (5, _lazy("Sat")),
    (6, _lazy("Sun")),
]


class SevaForm(forms.ModelForm):
    amount = forms.CharField(label=_lazy("Amount in ₹ (0 for a free seva)"), initial="0")
    weekday_list = forms.TypedMultipleChoiceField(
        label=_lazy("Days offered (none ticked = every day)"),
        choices=WEEKDAYS,
        coerce=int,
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )
    blocked = forms.CharField(
        label=_lazy("Not on days the calendar tags as (comma separated, e.g. Ekadashi)"),
        required=False,
    )

    class Meta:
        model = Seva
        fields = [
            "name",
            "description",
            "kind",
            "time_of_day",
            "capacity_per_day",
            "advance_days",
            "cutoff_hours",
            "available_from",
            "available_until",
            "follows_calendar",
            "presence_required",
            "prasada_by_post",
            "receipt_note",
            "online",
            "at_counter",
            "active",
            "position",
        ]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3}),
            "time_of_day": forms.TimeInput(attrs={"type": "time"}),
            "available_from": forms.DateInput(attrs={"type": "date"}),
            "available_until": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            from apps.core.templatetags.money import rupees

            self.fields["amount"].initial = rupees(self.instance.amount_paise)
            self.fields["weekday_list"].initial = self.instance.weekdays
            self.fields["blocked"].initial = ", ".join(self.instance.blocked_tags)

    def clean_amount(self) -> int:
        return rupees_to_paise(self.cleaned_data["amount"], allow_zero=True)

    def save(self, commit: bool = True) -> Seva:
        seva = super().save(commit=False)
        seva.amount_paise = self.cleaned_data["amount"]
        seva.weekdays = sorted(self.cleaned_data["weekday_list"])
        seva.blocked_tags = [
            t.strip()[:40] for t in self.cleaned_data["blocked"].split(",") if t.strip()
        ]
        return seva


@tenant_capability_required(C.SEVA_MANAGE)
def seva_list(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    catalogue.ensure_default_fields(tenant)
    with tenant_context(tenant):
        sevas = list(Seva.objects.all())
        fields = list(SankalpaFieldDefinition.objects.filter(active=True).select_related("seva"))
    return render(
        request,
        "console/sevas.html",
        {"nav": "sevas", "sevas": sevas, "fields": fields, "kinds": FieldKind.choices},
    )


@tenant_capability_required(C.SEVA_MANAGE)
@require_http_methods(["GET", "POST"])
def seva_edit(request: HttpRequest, seva_id: Any = None) -> HttpResponse:
    from django.conf import settings

    from .models import SevaTranslation

    tenant = request.tenant  # type: ignore[attr-defined]
    seva = None
    if seva_id:
        with tenant_context(tenant):
            seva = Seva.objects.filter(pk=as_uuid(seva_id)).first()
        if seva is None:
            raise Http404
    form = SevaForm(request.POST or None, instance=seva)
    if request.method == "POST" and form.is_valid():
        try:
            saved = catalogue.save_seva(
                actor=request.user, tenant=tenant, seva=form.save(commit=False)
            )
            for code, _name in settings.LANGUAGES:
                if code == "en" or f"tr_name_{code}" not in request.POST:
                    continue
                catalogue.save_translation(
                    actor=request.user,
                    tenant=tenant,
                    seva=saved,
                    language=code,
                    name=request.POST.get(f"tr_name_{code}", ""),
                    description=request.POST.get(f"tr_desc_{code}", ""),
                )
        except ValidationError as exc:
            for message in exc.messages:
                form.add_error(None, message)
        else:
            messages.success(request, _("Seva saved."))
            return HttpResponseRedirect(_url(request, "sevas"))
    translations = {}
    if seva is not None:
        with tenant_context(tenant):
            translations = {t.language: t for t in SevaTranslation.objects.filter(seva=seva)}
    languages = [
        {"code": code, "name": name, "t": translations.get(code)}
        for code, name in settings.LANGUAGES
        if code != "en"
    ]
    return render(
        request,
        "console/seva_edit.html",
        {"nav": "sevas", "form": form, "seva": seva, "languages": languages},
    )


@tenant_capability_required(C.SEVA_MANAGE)
@require_POST
def seva_fields(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    try:
        if request.POST.get("action") == "remove":
            catalogue.delete_field(
                actor=request.user, tenant=tenant, field_id=request.POST.get("field")
            )
        else:
            seva = None
            if request.POST.get("seva"):
                with tenant_context(tenant):
                    seva = Seva.objects.filter(pk=as_uuid(request.POST["seva"])).first()
            label = request.POST.get("label", "").strip()
            if not label:
                raise ValidationError(_("Give the field a label."))
            kind = request.POST.get("kind", FieldKind.TEXT)
            catalogue.save_field(
                actor=request.user,
                tenant=tenant,
                field=SankalpaFieldDefinition(
                    seva=seva,
                    label=label[:80],
                    kind=kind if kind in FieldKind.values else FieldKind.TEXT,
                    choices=request.POST.get("choices", ""),
                    required=request.POST.get("required") == "1",
                    position=50,
                ),
            )
        messages.success(request, _("Booking details updated."))
    except ValidationError as exc:
        _errors(request, exc)
    return HttpResponseRedirect(_url(request, "sevas"))
