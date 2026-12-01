"""Public pages: seva catalogue and booking (paid sevas go on to the pay page), the
mutt's festival calendar, campaigns and the donate page (online giving). They reuse
the website design."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from django import forms
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy
from django.views.decorators.http import require_http_methods

from apps.core.ratelimit import client_ip
from apps.identity.permissions import tenant_capabilities
from apps.identity.roles import Capability
from apps.payments.services import online_payment_ready
from apps.tenants.context import tenant_context

from . import services
from .catalogue import translated
from .models import BookingChannel, Seva


def _site(request: HttpRequest, title: str) -> dict[str, Any]:
    """The website view-model for a non-Wagtail public page (same header, footer and
    design). Unpublished mutts are visible only to their staff (preview)."""
    from apps.cms.models import TenantSite
    from apps.cms.sitevm import build_from_home

    tenant = getattr(request, "tenant", None)
    if tenant is None:
        raise Http404
    preview = False
    if not tenant.is_public:
        if Capability.TENANT_VIEW_DASHBOARD not in tenant_capabilities(request.user, tenant):
            raise Http404
        preview = True
    request.tenant_preview = preview  # type: ignore[attr-defined]
    site_row = TenantSite.objects.select_related("home_page").filter(tenant=tenant).first()
    if site_row is None:
        raise Http404
    home = site_row.home_page.specific
    site = build_from_home(home, request)
    return {"site": site, "page": SimpleNamespace(title=title, seo_title=""), "tenant": tenant}


def _seva_cards(tenant: Any, lang: str) -> list[dict[str, Any]]:
    with tenant_context(tenant):
        sevas = list(Seva.objects.filter(active=True).order_by("position", "name"))
    cards = []
    for seva in sevas:
        name, description = translated(seva, lang)
        cards.append({"seva": seva, "name": name, "description": description})
    return cards


def seva_list(request: HttpRequest) -> HttpResponse:
    context = _site(request, _("Sevas"))
    context["cards"] = _seva_cards(context["tenant"], context["site"]["lang"])
    return render(request, "sites/sevas.html", context)


class PublicBookingForm(forms.Form):
    day = forms.DateField(widget=forms.HiddenInput)
    name = forms.CharField(label=_lazy("Your name"), max_length=150)
    phone = forms.CharField(label=_lazy("Mobile number"), max_length=20)
    email = forms.EmailField(label=_lazy("Email (for the receipt, optional)"), required=False)
    performed_for = forms.CharField(
        label=_lazy("Seva in the name of (if not yourself)"), max_length=150, required=False
    )
    quantity = forms.IntegerField(label=_lazy("How many"), min_value=1, max_value=10, initial=1)


@require_http_methods(["GET", "POST"])
def seva_book(request: HttpRequest, seva_id: Any) -> HttpResponse:
    from apps.core.ratelimit import hit

    context = _site(request, _("Book a seva"))
    tenant = context["tenant"]
    with tenant_context(tenant):
        seva = Seva.objects.filter(pk=seva_id, active=True).first()
    if seva is None:
        raise Http404
    name, description = translated(seva, context["site"]["lang"])
    days = services.choices(seva, count=21)
    fields = services.fields_for(seva)
    form = PublicBookingForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if not hit("seva-book", client_ip(request), limit=10, window_seconds=3600):
            form.add_error(None, _("Too many bookings from this connection. Please try later."))
        else:
            from django.db import transaction

            from apps.devotees.services import find_or_create
            from apps.payments.services import open_seva_order

            data = form.cleaned_data
            try:
                with transaction.atomic():
                    devotee = find_or_create(
                        tenant=tenant,
                        name=data["name"],
                        phone=data["phone"],
                        email=data["email"] or "",
                    )
                    booking = services.book(
                        tenant=tenant,
                        seva=seva,
                        day=data["day"],
                        devotee=devotee,
                        channel=BookingChannel.WEBSITE,
                        quantity=data["quantity"],
                        performed_for=data["performed_for"],
                        sankalpa={str(f.pk): request.POST.get(f"field_{f.pk}", "") for f in fields},
                    )
                    order = open_seva_order(booking) if booking.status == "RESERVED" else None
            except ValidationError as exc:
                for message in exc.messages:
                    form.add_error(None, message)
            else:
                if order is not None:  # paid seva: the place is held while they pay
                    return HttpResponseRedirect(f"../../pay/{order.public_token}/")
                receipt = booking.receipt
                messages.success(request, _("Your seva is booked."))
                return HttpResponseRedirect(f"/r/{receipt.public_token}/")
    context.update(
        {
            "seva": seva,
            "seva_name": name,
            "seva_description": description,
            "days": days,
            "fields": fields,
            "form": form,
            "chosen": request.POST.get("day", ""),
            "can_book_online": seva.online and (seva.is_free or online_payment_ready(tenant)),
        }
    )
    context["page"].title = name
    return render(request, "sites/seva_book.html", context)


def festival_calendar(request: HttpRequest) -> HttpResponse:
    from apps.calendars.services import upcoming

    context = _site(request, _("Festivals & calendar"))
    entries = upcoming(context["tenant"], within_days=120)
    months: dict[str, list[Any]] = {}
    for entry in entries:
        months.setdefault(f"{entry.date:%B %Y}", []).append(entry)
    context.update({"months": months, "today": timezone.localdate()})
    return render(request, "sites/calendar.html", context)


PRESET_AMOUNTS = (501, 1001, 2501, 5001, 10001)


class DonateForm(forms.Form):
    key = forms.CharField(widget=forms.HiddenInput, max_length=40)
    purpose = forms.ChoiceField(label=_lazy("Give towards"))
    preset = forms.TypedChoiceField(
        label=_lazy("Amount"),
        coerce=int,
        required=False,
        widget=forms.RadioSelect,
        choices=[(a, f"₹{a:,}") for a in PRESET_AMOUNTS],
    )
    amount = forms.DecimalField(
        label=_lazy("Or another amount (₹)"),
        required=False,
        min_value=1,
        max_value=1000000,
        decimal_places=2,
    )
    name = forms.CharField(label=_lazy("Your name"), max_length=150)
    phone = forms.CharField(label=_lazy("Mobile number"), max_length=20)
    email = forms.EmailField(label=_lazy("Email (for the receipt)"), required=False)
    pan = forms.CharField(
        label=_lazy("PAN (optional – printed on the receipt)"), max_length=10, required=False
    )
    show_name = forms.BooleanField(label=_lazy("Show my name among the supporters"), required=False)
    indian_source = forms.BooleanField(
        label=_lazy(
            "I confirm this offering is from my own funds in India (not a foreign contribution)."
        )
    )

    def __init__(self, *args: Any, purposes: list[tuple[str, str]], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["purpose"].choices = purposes  # type: ignore[attr-defined]

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        if not data.get("amount") and not data.get("preset"):
            raise forms.ValidationError(_("Please choose or enter an amount."))
        return data


@require_http_methods(["GET", "POST"])
def donate(request: HttpRequest) -> HttpResponse:
    import secrets

    from apps.campaigns.models import Campaign, Fund
    from apps.campaigns.services import progress, public_campaigns
    from apps.core.money import rupees_to_paise
    from apps.core.ratelimit import hit
    from apps.payments.services import open_donation_order

    context = _site(request, _("Donate"))
    tenant = context["tenant"]
    campaigns = [{"c": c, **progress(c)} for c in public_campaigns(tenant)]
    with tenant_context(tenant):
        funds = list(Fund.objects.filter(active=True))
    open_campaigns = [c["c"] for c in campaigns if c["c"].status == "ACTIVE"]
    purposes = [(f"campaign:{c.pk}", c.title) for c in open_campaigns] + [
        (f"fund:{f.pk}", f.name) for f in funds
    ]
    online = online_payment_ready(tenant) and bool(purposes)
    chosen = request.GET.get("campaign", "")
    initial_purpose = next(
        (f"campaign:{c.pk}" for c in open_campaigns if c.slug == chosen),
        next((f"fund:{f.pk}" for f in funds if f.is_general), purposes[0][0] if purposes else ""),
    )
    form = DonateForm(
        request.POST or None,
        purposes=purposes,
        initial={"key": secrets.token_urlsafe(18), "purpose": initial_purpose, "preset": 1001},
    )
    if online and request.method == "POST" and form.is_valid():
        if not hit("donate", client_ip(request), limit=20, window_seconds=3600):
            form.add_error(None, _("Too many tries from this connection. Please try later."))
        else:
            data = form.cleaned_data
            kind, _sep, ident = data["purpose"].partition(":")
            with tenant_context(tenant):
                campaign = (
                    Campaign.objects.filter(pk=ident).select_related("fund").first()
                    if kind == "campaign"
                    else None
                )
                fund = campaign.fund if campaign else Fund.objects.filter(pk=ident).first()
            amount = rupees_to_paise(data["amount"]) if data.get("amount") else data["preset"] * 100
            try:
                order = open_donation_order(
                    tenant=tenant,
                    idempotency_key=f"web:{data['key']}",
                    amount_paise=amount,
                    fund=fund,
                    campaign=campaign,
                    name=data["name"],
                    phone=data["phone"],
                    email=data["email"] or "",
                    pan=data["pan"],
                    show_name=data["show_name"],
                )
            except ValidationError as exc:
                for message in exc.messages:
                    form.add_error(None, message)
            else:
                return HttpResponseRedirect(f"../pay/{order.public_token}/")
    context.update({"campaigns": campaigns, "funds": funds, "form": form, "online": online})
    return render(request, "sites/donate.html", context)


def campaign_detail(request: HttpRequest, slug: str) -> HttpResponse:
    from apps.campaigns.models import Campaign, CampaignStatus
    from apps.campaigns.services import progress

    context = _site(request, _("Campaign"))
    tenant = context["tenant"]
    with tenant_context(tenant):
        campaign = (
            Campaign.objects.filter(slug=slug)
            .exclude(status=CampaignStatus.DRAFT)
            .select_related("fund", "cover")
            .first()
        )
        if campaign is None:
            raise Http404
        names = campaign.donations.filter(status="RECORDED", show_name_publicly=True)
        latest = names.order_by("-received_at").values_list("donor_name", flat=True)[:100]
        supporters = list(dict.fromkeys(latest))[:20]  # each name once
    context.update(
        {
            "campaign": campaign,
            "supporters": supporters,
            "online": online_payment_ready(tenant),
            **progress(campaign),
        }
    )
    context["page"].title = campaign.title
    return render(request, "sites/campaign.html", context)
