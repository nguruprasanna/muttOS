"""Mutt console: donations list (and voids), funds & campaigns, tax & receipt settings,
and the religious calendar."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Sum
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy
from django.views.decorators.http import require_http_methods

from apps.core.ids import as_uuid
from apps.core.money import rupees_to_paise
from apps.identity.decorators import tenant_capability_required
from apps.identity.permissions import tenant_capabilities
from apps.identity.roles import Capability
from apps.tenants.context import tenant_context
from apps.tenants.routing import request_tenant_reverse

from . import services
from .models import Donation, DonationStatus, TaxProfile

C = Capability


def _url(request: HttpRequest, name: str, **kwargs: Any) -> str:
    return request_tenant_reverse(request, f"tenant:{name}", **kwargs)


def _errors(request: HttpRequest, exc: ValidationError) -> None:
    for message in exc.messages:
        messages.error(request, message)


# --- Donations -------------------------------------------------------------------------------


@tenant_capability_required(C.DONATION_VIEW)
@require_http_methods(["GET", "POST"])
def donation_list(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    caps = tenant_capabilities(request.user, tenant)
    if request.method == "POST":
        try:
            services.void(
                actor=request.user,
                tenant=tenant,
                donation_id=request.POST.get("donation"),
                reason=request.POST.get("reason", ""),
            )
            messages.success(request, _("Donation cancelled and its receipt marked VOID."))
        except ValidationError as exc:
            _errors(request, exc)
        return HttpResponseRedirect(request.get_full_path())
    today = timezone.localdate()
    try:
        start = (
            date.fromisoformat(request.GET.get("from", ""))
            if request.GET.get("from")
            else today - timedelta(days=30)
        )
        end = date.fromisoformat(request.GET.get("to", "")) if request.GET.get("to") else today
    except ValueError:
        start, end = today - timedelta(days=30), today
    with tenant_context(tenant):
        rows = (
            Donation.objects.filter(received_at__date__gte=start, received_at__date__lte=end)
            .select_related("fund", "campaign", "receipt")
            .order_by("-received_at")
        )
        total = (
            rows.filter(status=DonationStatus.RECORDED).aggregate(t=Sum("amount_paise"))["t"] or 0
        )
        latest = list(rows[:300])
    return render(
        request,
        "console/donations.html",
        {
            "nav": "donations",
            "rows": latest,
            "total": total,
            "start": start,
            "end": end,
            "can_void": C.FINANCE_APPROVE in caps,
            "can_record": C.DONATION_RECORD in caps,
        },
    )


# --- Funds & campaigns -------------------------------------------------------------------------


class FundForm(forms.ModelForm):
    class Meta:
        from apps.campaigns.models import Fund

        model = Fund
        fields = ["name", "purpose", "restricted", "eligible_80g", "active"]


class CampaignForm(forms.ModelForm):
    target = forms.CharField(label=_lazy("Target in ₹ (optional)"), required=False)
    # The queryset is set per request (tenant-scoped managers need a tenant context).
    fund: forms.ModelChoiceField = forms.ModelChoiceField(label=_lazy("Fund"), queryset=None)

    class Meta:
        from apps.campaigns.models import Campaign

        model = Campaign
        fields = ["title", "fund", "summary", "story", "starts_on", "ends_on", "status"]
        widgets = {
            "story": forms.Textarea(attrs={"rows": 6}),
            "starts_on": forms.DateInput(attrs={"type": "date"}),
            "ends_on": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args: Any, tenant: Any = None, **kwargs: Any) -> None:
        from apps.campaigns.models import Fund
        from apps.core.templatetags.money import rupees

        super().__init__(*args, **kwargs)
        with tenant_context(tenant):
            self.fields["fund"].queryset = Fund.all_tenants.filter(  # type: ignore[attr-defined]
                tenant=tenant, active=True
            )
        if self.instance.pk and self.instance.target_paise:
            self.fields["target"].initial = rupees(self.instance.target_paise)

    def clean_target(self) -> int | None:
        value = (self.cleaned_data.get("target") or "").strip()
        return rupees_to_paise(value) if value else None


@tenant_capability_required(C.CAMPAIGN_MANAGE)
@require_http_methods(["GET", "POST"])
def campaigns_page(request: HttpRequest) -> HttpResponse:
    from apps.campaigns import services as campaigns
    from apps.campaigns.models import Campaign, Fund

    tenant = request.tenant  # type: ignore[attr-defined]
    campaigns.general_fund(tenant)
    caps = tenant_capabilities(request.user, tenant)
    fund_form = FundForm(prefix="fund")
    if request.method == "POST" and request.POST.get("action") == "fund":
        fund_id = request.POST.get("fund_id")
        with tenant_context(tenant):
            existing = Fund.objects.filter(pk=as_uuid(fund_id)).first() if fund_id else None
        before = existing.eligible_80g if existing else None
        fund_form = FundForm(request.POST, prefix="fund", instance=existing)
        if fund_form.is_valid():
            try:
                campaigns.save_fund(
                    actor=request.user,
                    tenant=tenant,
                    fund=fund_form.save(commit=False),
                    eligible_80g_before=before,
                )
                messages.success(request, _("Fund saved."))
                return HttpResponseRedirect(_url(request, "campaigns"))
            except PermissionDenied:
                fund_form.add_error(
                    "eligible_80g",
                    _("Only the accountant or the owner can change the 80G setting."),
                )
            except ValidationError as exc:
                _errors(request, exc)
    with tenant_context(tenant):
        funds = list(Fund.objects.all())
        rows = list(Campaign.objects.select_related("fund"))
    return render(
        request,
        "console/campaigns.html",
        {
            "nav": "campaigns",
            "funds": funds,
            "campaigns": [{"c": c, **campaigns.progress(c)} for c in rows],
            "fund_form": fund_form,
            "can_tax": C.TAX_CONFIGURE in caps,
        },
    )


@tenant_capability_required(C.CAMPAIGN_MANAGE)
@require_http_methods(["GET", "POST"])
def campaign_edit(request: HttpRequest, campaign_id: Any = None) -> HttpResponse:
    from apps.campaigns import services as campaigns
    from apps.campaigns.models import Campaign

    tenant = request.tenant  # type: ignore[attr-defined]
    campaign = None
    if campaign_id:
        with tenant_context(tenant):
            campaign = Campaign.objects.filter(pk=as_uuid(campaign_id)).first()
        if campaign is None:
            raise Http404
    form = CampaignForm(request.POST or None, instance=campaign, tenant=tenant)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        obj.target_paise = form.cleaned_data["target"]
        try:
            campaigns.save_campaign(actor=request.user, tenant=tenant, campaign=obj)
        except ValidationError as exc:
            for message in exc.messages:
                form.add_error(None, message)
        else:
            messages.success(request, _("Campaign saved."))
            return HttpResponseRedirect(_url(request, "campaigns"))
    return render(
        request,
        "console/campaign_edit.html",
        {"nav": "campaigns", "form": form, "campaign": campaign},
    )


# --- Tax & receipts ----------------------------------------------------------------------------


class TaxForm(forms.ModelForm):
    class Meta:
        model = TaxProfile
        fields = [
            "legal_name",
            "legal_entity_type",
            "pan",
            "registration_authority",
            "registration_number",
            "g80_status",
            "g80_urn",
            "g80_valid_from",
            "g80_valid_to",
            "fcra_status",
            "fcra_number",
            "fcra_valid_to",
            "foreign_contributions_enabled",
            "receipt_footer",
        ]
        widgets = {
            "g80_valid_from": forms.DateInput(attrs={"type": "date"}),
            "g80_valid_to": forms.DateInput(attrs={"type": "date"}),
            "fcra_valid_to": forms.DateInput(attrs={"type": "date"}),
        }


@tenant_capability_required(C.TAX_CONFIGURE)
@require_http_methods(["GET", "POST"])
def tax_page(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    from apps.campaigns import services as campaigns
    from apps.campaigns.models import Fund

    profile = services.tax_profile(tenant)
    if request.method == "POST" and request.POST.get("action") == "funds":
        campaigns.set_80g_funds(
            actor=request.user, tenant=tenant, eligible_ids=set(request.POST.getlist("eligible"))
        )
        messages.success(request, _("80G settings for funds saved."))
        return HttpResponseRedirect(_url(request, "tax"))
    form = TaxForm(request.POST or None, instance=profile)
    if request.method == "POST" and form.is_valid():
        try:
            services.save_tax_profile(
                actor=request.user, tenant=tenant, profile=form.save(commit=False)
            )
        except ValidationError as exc:
            for message in exc.messages:
                form.add_error(None, message)
        else:
            messages.success(request, _("Receipt and tax settings saved."))
            return HttpResponseRedirect(_url(request, "tax"))
    campaigns.general_fund(tenant)
    with tenant_context(tenant):
        funds = list(Fund.objects.all())
    return render(
        request,
        "console/tax.html",
        {"nav": "tax", "form": form, "profile": profile, "funds": funds},
    )


# --- Calendar ----------------------------------------------------------------------------------


@tenant_capability_required(C.CALENDAR_MANAGE)
@require_http_methods(["GET", "POST"])
def calendar_page(request: HttpRequest) -> HttpResponse:
    from apps.calendars import services as cal
    from apps.calendars.models import BlackoutRule, CalendarSource, SourceKind
    from apps.sevas.models import Seva

    tenant = request.tenant  # type: ignore[attr-defined]
    cal.manual_source(tenant)
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "entry":
                allowed = request.POST.get("seva_allowed", "")
                cal.add_entry(
                    actor=request.user,
                    tenant=tenant,
                    on=date.fromisoformat(request.POST.get("date", "")),
                    festival_name=request.POST.get("festival_name", ""),
                    tithi=request.POST.get("tithi", ""),
                    nakshatra=request.POST.get("nakshatra", ""),
                    tags=request.POST.get("tags", ""),
                    seva_allowed=None if allowed == "" else allowed == "yes",
                    notes=request.POST.get("notes", ""),
                    show_publicly=request.POST.get("show_publicly") == "1",
                )
                messages.success(request, _("Saved in the mutt calendar."))
            elif action == "delete":
                cal.delete_entry(
                    actor=request.user, tenant=tenant, entry_id=request.POST.get("entry")
                )
                messages.success(request, _("Entry removed."))
            elif action == "import":
                upload = request.FILES.get("file")
                if upload is None or (upload.size or 0) > 2 * 1024 * 1024:
                    raise ValidationError(_("Choose a CSV or ICS file (at most 2 MB)."))
                kind = (
                    SourceKind.ICS
                    if (upload.name or "").lower().endswith(".ics")
                    else SourceKind.CSV
                )
                source, count = cal.import_file(
                    actor=request.user,
                    tenant=tenant,
                    name=request.POST.get("name", ""),
                    kind=kind,
                    content=upload.read(),
                    version=request.POST.get("version", ""),
                )
                messages.success(
                    request,
                    _("Imported %(n)s dates into “%(s)s”.") % {"n": count, "s": source.name},
                )
            elif action == "toggle":
                cal.toggle_source(
                    actor=request.user, tenant=tenant, source_id=request.POST.get("source")
                )
            elif action == "blackout":
                seva = None
                if request.POST.get("seva"):
                    with tenant_context(tenant):
                        seva = Seva.objects.filter(pk=as_uuid(request.POST["seva"])).first()
                cal.add_blackout(
                    actor=request.user,
                    tenant=tenant,
                    start=date.fromisoformat(request.POST.get("start", "")),
                    end=date.fromisoformat(
                        request.POST.get("end", "") or request.POST.get("start", "")
                    ),
                    reason=request.POST.get("reason", ""),
                    seva=seva,
                )
                messages.success(request, _("No bookings will be taken on those days."))
            elif action == "unblackout":
                cal.delete_blackout(
                    actor=request.user, tenant=tenant, rule_id=request.POST.get("rule")
                )
            else:
                raise ValidationError(_("Unknown action."))
        except ValueError:
            messages.error(request, _("Please enter a valid date."))
        except ValidationError as exc:
            _errors(request, exc)
        return HttpResponseRedirect(_url(request, "calendar"))

    today = timezone.localdate()
    upcoming = cal.days(tenant, today, today + timedelta(days=90))
    with tenant_context(tenant):
        sources = list(CalendarSource.objects.all())
        blackouts = list(BlackoutRule.objects.filter(end_date__gte=today).select_related("seva"))
        sevas = list(Seva.objects.filter(active=True))
    return render(
        request,
        "console/calendar.html",
        {
            "nav": "calendar",
            "days": sorted(upcoming.values(), key=lambda d: d.day),
            "sources": sources,
            "blackouts": blackouts,
            "sevas": sevas,
            "today": today,
            "columns": ", ".join(cal.CSV_COLUMNS),
        },
    )
