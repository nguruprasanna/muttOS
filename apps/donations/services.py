"""DonationService: record and void donations; the mutt's tax/FCRA settings."""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.audit import service as audit
from apps.core.ids import as_uuid
from apps.identity.permissions import require_capability
from apps.identity.roles import Capability
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant

from .models import Donation, DonationStatus, FCRAStatus, TaxProfile

COUNTER_MODES = {"CASH", "UPI", "CARD", "CHEQUE", "BANK_TRANSFER"}
PAN_RE = r"^[A-Z]{5}[0-9]{4}[A-Z]$"


def tax_profile(tenant: Tenant) -> TaxProfile:
    with tenant_context(tenant):
        profile, _created = TaxProfile.objects.get_or_create()
        return profile


@transaction.atomic
def save_tax_profile(*, actor: Any, tenant: Tenant, profile: TaxProfile) -> TaxProfile:
    """Only the accountant role or the owner (``tax.configure``)."""
    require_capability(actor, tenant, Capability.TAX_CONFIGURE)
    if profile.foreign_contributions_enabled and (
        profile.fcra_status == FCRAStatus.NOT_REGISTERED or not profile.fcra_number.strip()
    ):
        raise ValidationError(
            _(
                "Foreign contributions can be enabled only after the FCRA registration or prior "
                "permission number is recorded."
            )
        )
    if (
        profile.g80_valid_from
        and profile.g80_valid_to
        and profile.g80_valid_to < profile.g80_valid_from
    ):
        raise ValidationError(_("The 80G validity end date is before its start date."))
    profile.pan = profile.pan.strip().upper()
    profile.updated_by = actor
    with tenant_context(tenant):
        profile.save()
    audit.record(
        "tax_profile.saved",
        tenant=tenant,
        actor=actor,
        obj=profile,
        metadata={
            "g80_status": profile.g80_status,
            "fcra_status": profile.fcra_status,
            "foreign_enabled": profile.foreign_contributions_enabled,
        },
    )
    return profile


@transaction.atomic
def record(
    *,
    actor: Any,
    tenant: Tenant,
    amount_paise: int,
    fund: Any,
    payment_mode: str,
    devotee: Any = None,
    donor_name: str = "",
    campaign: Any = None,
    payment_reference: str = "",
    donor_pan: str = "",
    foreign: bool = False,
    note: str = "",
    show_name_publicly: bool = False,
) -> Donation:
    """Record a donation received at the mutt and issue its receipt."""
    require_capability(actor, tenant, Capability.DONATION_RECORD)
    if payment_mode not in COUNTER_MODES:
        raise ValidationError(_("Choose how the donation was paid."))
    return _create(
        actor=actor,
        tenant=tenant,
        amount_paise=amount_paise,
        fund=fund,
        payment_mode=payment_mode,
        devotee=devotee,
        donor_name=donor_name,
        campaign=campaign,
        payment_reference=payment_reference,
        donor_pan=donor_pan,
        foreign=foreign,
        note=note,
        show_name_publicly=show_name_publicly,
    )


def record_online(*, tenant: Tenant, **fields: Any) -> Donation:
    """Called ONLY by the payment service after the money is verified (signed gateway
    event / API fetch, or the accounts team checking the bank). Online donations are
    domestic: the donor declares an Indian source on the donate form."""
    with transaction.atomic():
        return _create(actor=None, tenant=tenant, foreign=False, **fields)


def _create(
    *,
    actor: Any,
    tenant: Tenant,
    amount_paise: int,
    fund: Any,
    payment_mode: str,
    devotee: Any = None,
    donor_name: str = "",
    campaign: Any = None,
    payment_reference: str = "",
    donor_pan: str = "",
    foreign: bool = False,
    note: str = "",
    show_name_publicly: bool = False,
    received_at: Any = None,
) -> Donation:
    import re

    if amount_paise <= 0:
        raise ValidationError(_("The amount must be more than zero."))
    if fund is None or fund.tenant_id != tenant.pk or not fund.active:
        raise ValidationError(_("Choose one of this mutt's funds."))
    if campaign is not None and (campaign.tenant_id != tenant.pk or campaign.fund_id != fund.pk):
        raise ValidationError(_("This campaign belongs to another fund."))
    profile = tax_profile(tenant)
    if foreign and not profile.foreign_contributions_enabled:
        raise ValidationError(
            _(
                "This mutt cannot accept foreign contributions. Its FCRA details have not been "
                "recorded."
            )
        )
    donor_pan = (donor_pan or "").strip().upper()
    if donor_pan and not re.match(PAN_RE, donor_pan):
        raise ValidationError(_("That PAN does not look right (e.g. ABCDE1234F)."))
    name = (devotee.name if devotee is not None else donor_name).strip()[:150] or _("Anonymous")
    with tenant_context(tenant):
        donation = Donation.objects.create(
            devotee=devotee,
            donor_name=name,
            donor_pan=donor_pan,
            fund=fund,
            campaign=campaign,
            amount_paise=amount_paise,
            is_foreign_contribution=foreign,
            payment_mode=payment_mode,
            payment_reference=payment_reference.strip()[:80],
            received_at=received_at or timezone.now(),
            note=note.strip()[:200],
            show_name_publicly=show_name_publicly,
            recorded_by=actor if getattr(actor, "pk", None) else None,
        )
        from apps.receipts.services import issue_for_donation

        issue_for_donation(donation, profile)
    audit.record(
        "donation.recorded",
        tenant=tenant,
        actor=actor,
        obj=donation,
        metadata={"amount_paise": amount_paise, "mode": payment_mode, "fund": str(fund.pk)},
    )
    return donation


@transaction.atomic
def void(*, actor: Any, tenant: Tenant, donation_id: Any, reason: str) -> Donation:
    """Corrections need the accounts-approval role (entry and approval are separate)."""
    require_capability(actor, tenant, Capability.FINANCE_APPROVE)
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError(_("Please give a reason."))
    with tenant_context(tenant):
        donation = Donation.objects.select_for_update().filter(pk=as_uuid(donation_id)).first()
        if donation is None:
            raise ValidationError(_("That donation was not found."))
        if donation.status == DonationStatus.VOIDED:
            raise ValidationError(_("This donation is already cancelled."))
        donation.status = DonationStatus.VOIDED
        donation.void_reason, donation.voided_by, donation.voided_at = (
            reason[:200],
            actor,
            timezone.now(),
        )
        donation.save()
        receipt = getattr(donation, "receipt", None)
        if receipt is not None:
            from apps.receipts.services import void as void_receipt

            void_receipt(receipt, reason=reason, actor=actor)
    audit.record("donation.voided", tenant=tenant, actor=actor, obj=donation, metadata={})
    return donation
