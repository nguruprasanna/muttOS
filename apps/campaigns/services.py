"""Funds and campaigns: maintenance (``campaign.manage``) and progress figures."""

from __future__ import annotations

from typing import Any

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils.text import slugify
from django.utils.translation import gettext as _

from apps.audit import service as audit
from apps.identity.permissions import has_capability, require_capability
from apps.identity.roles import Capability
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant

from .models import Campaign, CampaignStatus, Fund


def general_fund(tenant: Tenant) -> Fund:
    with tenant_context(tenant):
        fund, _created = Fund.objects.get_or_create(
            is_general=True,
            defaults={"name": "General fund", "purpose": "Day-to-day running of the mutt"},
        )
        return fund


@transaction.atomic
def save_fund(
    *, actor: Any, tenant: Tenant, fund: Fund, eligible_80g_before: bool | None = None
) -> Fund:
    """Save a fund from a form. Changing the 80G flag needs ``tax.configure``."""
    if not (
        has_capability(actor, tenant, Capability.CAMPAIGN_MANAGE)
        or has_capability(actor, tenant, Capability.TAX_CONFIGURE)
    ):
        raise PermissionDenied("campaign.manage")
    before = bool(eligible_80g_before)  # a new fund starts as not eligible
    if fund.eligible_80g != before and not has_capability(actor, tenant, Capability.TAX_CONFIGURE):
        raise PermissionDenied("tax.configure")
    with tenant_context(tenant):
        fund.save()
    audit.record(
        "fund.saved",
        tenant=tenant,
        actor=actor,
        obj=fund,
        metadata={"eligible_80g": fund.eligible_80g},
    )
    return fund


@transaction.atomic
def save_campaign(*, actor: Any, tenant: Tenant, campaign: Campaign) -> Campaign:
    require_capability(actor, tenant, Capability.CAMPAIGN_MANAGE)
    with tenant_context(tenant):
        if not campaign.slug:
            base = slugify(campaign.title)[:70] or "campaign"
            slug, n = base, 2
            while Campaign.objects.filter(slug=slug).exclude(pk=campaign.pk).exists():
                slug, n = f"{base}-{n}", n + 1
            campaign.slug = slug
        if campaign.fund.tenant_id != tenant.pk:
            raise ValidationError(_("Choose one of this mutt's funds."))
        campaign.save()
    audit.record(
        "campaign.saved",
        tenant=tenant,
        actor=actor,
        obj=campaign,
        metadata={"status": campaign.status},
    )
    return campaign


def raised_paise(campaign: Campaign) -> int:
    from apps.donations.models import DonationStatus

    with tenant_context(campaign.tenant):
        total = campaign.donations.filter(status=DonationStatus.RECORDED).aggregate(
            t=Sum("amount_paise")
        )["t"]
    return int(total or 0)


def progress(campaign: Campaign) -> dict[str, Any]:
    raised = raised_paise(campaign)
    target = campaign.target_paise or 0
    percent = min(int(raised * 100 / target), 100) if target else None
    return {"raised": raised, "target": target or None, "percent": percent}


def public_campaigns(tenant: Tenant) -> list[Campaign]:
    with tenant_context(tenant):
        return list(
            Campaign.objects.filter(status=CampaignStatus.ACTIVE).select_related("fund", "cover")
        )


@transaction.atomic
def set_80g_funds(*, actor: Any, tenant: Tenant, eligible_ids: set[str]) -> None:
    """The accountant marks which funds may receive 80G receipts (``tax.configure``)."""
    require_capability(actor, tenant, Capability.TAX_CONFIGURE)
    with tenant_context(tenant):
        for fund in Fund.objects.all():
            wanted = str(fund.pk) in eligible_ids
            if fund.eligible_80g != wanted:
                fund.eligible_80g = wanted
                fund.save(update_fields=["eligible_80g"])
                audit.record(
                    "fund.saved",
                    tenant=tenant,
                    actor=actor,
                    obj=fund,
                    metadata={"eligible_80g": wanted},
                )
