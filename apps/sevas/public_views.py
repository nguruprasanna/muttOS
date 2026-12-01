"""Public pages: seva catalogue and booking (free sevas until Phase E), the mutt's
festival calendar, campaigns and the donate page. They reuse the website design."""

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
            from apps.devotees.services import find_or_create

            data = form.cleaned_data
            try:
                devotee = find_or_create(
                    tenant=tenant, name=data["name"], phone=data["phone"], email=data["email"] or ""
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
            except ValidationError as exc:
                for message in exc.messages:
                    form.add_error(None, message)
            else:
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
            "can_book_online": seva.online and seva.is_free,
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


def donate(request: HttpRequest) -> HttpResponse:
    from apps.campaigns.models import Fund
    from apps.campaigns.services import progress, public_campaigns

    context = _site(request, _("Donate"))
    tenant = context["tenant"]
    campaigns = [{"c": c, **progress(c)} for c in public_campaigns(tenant)]
    with tenant_context(tenant):
        funds = list(Fund.objects.filter(active=True))
    context.update({"campaigns": campaigns, "funds": funds})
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
    context.update({"campaign": campaign, "supporters": supporters, **progress(campaign)})
    context["page"].title = campaign.title
    return render(request, "sites/campaign.html", context)
