"""DonationService, tax/FCRA configuration, receipts (numbers, PDF, archive, email)
and reports."""

from datetime import date, timedelta

import pytest
from django.core import mail
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.campaigns import services as campaigns
from apps.campaigns.models import Campaign, CampaignStatus, Fund
from apps.donations import services as donations
from apps.donations.models import DonationStatus, TaxProfile
from apps.receipts import services as receipts
from apps.receipts.models import Receipt
from apps.tenants.context import tenant_context
from tests.factories import login


def record(tenant, actor, fund, amount=1001_00, **kw):  # type: ignore[no-untyped-def]
    return donations.record(
        actor=actor, tenant=tenant, amount_paise=amount, fund=fund, payment_mode="CASH", **kw
    )


@pytest.fixture
def fund(mutt):  # type: ignore[no-untyped-def]
    return campaigns.general_fund(mutt[0])


def approve_80g(tenant, actor, **extra):  # type: ignore[no-untyped-def]
    profile = donations.tax_profile(tenant)
    profile.g80_status, profile.g80_urn, profile.pan = "APPROVED", "AABTS1234F23AB01", "AABTS1234F"
    for key, value in extra.items():
        setattr(profile, key, value)
    return donations.save_tax_profile(actor=actor, tenant=tenant, profile=profile)


def test_donation_gets_a_receipt_without_any_tax_claim_by_default(
    mutt, staff, fund, devotee
) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    donation = record(tenant, staff["operator"], fund, devotee=devotee)
    assert donation.receipt.amount_paise == 1001_00 and donation.receipt.payer_name == "Ramesh"
    assert donation.receipt.tax_statement == ""  # nothing recorded → no 80G wording


def test_80g_statement_only_when_the_accountant_configured_it(mutt, staff, fund, devotee) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    approve_80g(tenant, staff["accounts"])
    assert (
        record(tenant, staff["operator"], fund, devotee=devotee).receipt.tax_statement == ""
    )  # fund not eligible
    fund.eligible_80g = True
    campaigns.save_fund(actor=owner, tenant=tenant, fund=fund, eligible_80g_before=False)
    statement = record(
        tenant, staff["operator"], fund, devotee=devotee, donor_pan="abcde1234f"
    ).receipt.tax_statement
    assert "AABTS1234F23AB01" in statement and "Donor PAN: ABCDE1234F" in statement
    # Approval no longer valid → no statement.
    approve_80g(tenant, staff["accounts"], g80_valid_to=timezone.localdate() - timedelta(days=1))
    assert record(tenant, staff["operator"], fund, devotee=devotee).receipt.tax_statement == ""


def test_only_accountant_or_owner_set_tax_and_80g_flags(mutt, staff, fund) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    for role in ("manager", "operator", "finance", "auditor"):
        with pytest.raises(PermissionDenied):
            approve_80g(tenant, staff[role])
    fund.eligible_80g = True
    with pytest.raises(PermissionDenied):
        campaigns.save_fund(
            actor=staff["manager"], tenant=tenant, fund=fund, eligible_80g_before=False
        )
    new = Fund(name="Goshala", eligible_80g=True)
    with pytest.raises(PermissionDenied):
        campaigns.save_fund(actor=staff["manager"], tenant=tenant, fund=new)


def test_foreign_contributions_are_off_until_fcra_is_recorded(mutt, staff, fund, devotee) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    with pytest.raises(ValidationError, match="foreign"):
        record(tenant, staff["operator"], fund, devotee=devotee, foreign=True)
    profile = donations.tax_profile(tenant)
    profile.foreign_contributions_enabled = True
    with pytest.raises(ValidationError, match="FCRA"):
        donations.save_tax_profile(actor=staff["accounts"], tenant=tenant, profile=profile)
    with tenant_context(tenant), pytest.raises(IntegrityError), transaction.atomic():
        TaxProfile.objects.filter(pk=profile.pk).update(foreign_contributions_enabled=True)
    profile.fcra_status, profile.fcra_number = "REGISTERED", "123456789"
    donations.save_tax_profile(actor=staff["accounts"], tenant=tenant, profile=profile)
    fund.eligible_80g = True
    campaigns.save_fund(
        actor=staff["accounts"], tenant=tenant, fund=fund, eligible_80g_before=False
    )
    approve_80g(tenant, staff["accounts"])
    foreign = record(tenant, staff["operator"], fund, devotee=devotee, foreign=True)
    assert foreign.is_foreign_contribution and foreign.receipt.tax_statement == ""  # never 80G


def test_void_needs_accounts_approval_and_voids_the_receipt(mutt, staff, fund, devotee) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    donation = record(tenant, staff["operator"], fund, devotee=devotee)
    for role in ("operator", "manager", "finance"):
        with pytest.raises(PermissionDenied):
            donations.void(actor=staff[role], tenant=tenant, donation_id=donation.pk, reason="typo")
    donations.void(
        actor=staff["accounts"], tenant=tenant, donation_id=donation.pk, reason="Entered twice"
    )
    with tenant_context(tenant):
        donation.refresh_from_db()
        receipt = Receipt.objects.get(donation=donation)
    assert (
        donation.status == DonationStatus.VOIDED
        and receipt.void
        and receipt.void_reason == "Entered twice"
    )
    with pytest.raises(ValidationError, match="already"):
        donations.void(
            actor=staff["accounts"], tenant=tenant, donation_id=donation.pk, reason="again"
        )


def test_amount_pan_and_payment_checks(mutt, staff, fund) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    with pytest.raises(ValidationError):
        record(tenant, staff["operator"], fund, amount=0)
    with pytest.raises(ValidationError, match="PAN"):
        record(tenant, staff["operator"], fund, donor_pan="123")
    with pytest.raises(ValidationError, match="how the donation was paid"):
        donations.record(
            actor=staff["operator"], tenant=tenant, amount_paise=100, fund=fund, payment_mode="FREE"
        )
    with pytest.raises(PermissionDenied):
        record(tenant, staff["editor"], fund)
    anonymous = record(tenant, staff["operator"], fund)
    assert anonymous.donor_name == "Anonymous"


def test_campaign_progress_counts_only_valid_donations(mutt, staff, fund) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    with tenant_context(tenant):
        restricted = Fund.objects.create(name="Renovation", restricted=True)
    campaign = campaigns.save_campaign(
        actor=owner,
        tenant=tenant,
        campaign=Campaign(
            fund=restricted, title="New roof", target_paise=10_000_00, status=CampaignStatus.ACTIVE
        ),
    )
    assert campaign.slug == "new-roof"
    record(tenant, staff["operator"], restricted, amount=2_500_00, campaign=campaign)
    wrong = record(tenant, staff["operator"], restricted, amount=1_000_00, campaign=campaign)
    donations.void(actor=staff["accounts"], tenant=tenant, donation_id=wrong.pk, reason="wrong")
    assert campaigns.progress(campaign) == {"raised": 2_500_00, "target": 10_000_00, "percent": 25}
    with pytest.raises(ValidationError, match="another fund"):
        record(tenant, staff["operator"], fund, campaign=campaign)


def test_receipt_numbers_restart_each_financial_year(mutt, staff, fund, devotee) -> None:  # type: ignore[no-untyped-def]
    from apps.donations.models import Donation

    tenant, _ = mutt
    first = record(tenant, staff["operator"], fund, devotee=devotee).receipt
    assert first.sequence == 1
    with tenant_context(tenant):
        april = Donation.objects.create(
            donor_name="X",
            fund=fund,
            amount_paise=100,
            payment_mode="CASH",
            received_at=timezone.make_aware(timezone.datetime(2031, 4, 1, 10)),
        )
        receipt = receipts.issue_for_donation(april, None)
    assert receipt.number == "2031-32/00001"


def test_pdf_renders_even_for_names_in_indian_scripts(mutt, staff, fund) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    donation = record(tenant, staff["operator"], fund, donor_name="ರಮೇಶ್ Ramesh")
    pdf = receipts.pdf_for(donation.receipt)
    assert pdf.startswith(b"%PDF") and len(pdf) > 1000
    donations.void(actor=staff["accounts"], tenant=tenant, donation_id=donation.pk, reason="x")
    with tenant_context(tenant):
        assert receipts.pdf_for(Receipt.objects.get(pk=donation.receipt.pk)).startswith(b"%PDF")


def test_archive_and_email_after_issue(
    mutt, staff, fund, devotee, django_capture_on_commit_callbacks, settings
) -> None:  # type: ignore[no-untyped-def]
    settings.CELERY_TASK_ALWAYS_EAGER = True
    tenant, _ = mutt
    with django_capture_on_commit_callbacks(execute=True):
        donation = record(tenant, staff["operator"], fund, devotee=devotee)
    with tenant_context(tenant):
        receipt = Receipt.objects.select_related("stored_file").get(pk=donation.receipt.pk)
    assert receipt.stored_file is not None and receipt.stored_file.folder_path.endswith("/Receipts")
    assert receipt.email_status == "SENT"
    message = mail.outbox[-1]
    assert message.to == ["ramesh@example.test"] and receipt.number in message.subject
    assert message.attachments[0][2] == "application/pdf"
    assert str(receipt.public_token) in message.body


def test_receipt_pages_public_link_and_staff_access(
    client, mutt, other, staff, fund, devotee
) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    donation = record(tenant, staff["operator"], fund, devotee=devotee)
    receipt = donation.receipt
    page = client.get(f"/r/{receipt.public_token}/")
    assert page.status_code == 200 and receipt.number in page.content.decode()
    assert page["X-Robots-Tag"] == "noindex"
    assert client.get(f"/r/{receipt.public_token}/pdf/")["Content-Type"] == "application/pdf"
    assert client.get("/r/00000000-0000-0000-0000-000000000000/").status_code == 404
    staff_url = f"/temple-a/manage/receipts/{receipt.pk}/"
    login(client, staff["editor"])
    assert client.get(staff_url).status_code == 403
    login(client, staff["auditor"])
    assert client.get(staff_url).status_code == 200
    login(client, other[1])  # another mutt's owner
    assert client.get(staff_url).status_code == 403
    assert client.get(f"/temple-b/manage/receipts/{receipt.pk}/").status_code == 404


def test_reports_csv_is_safe_and_audited(client, mutt, staff, fund) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    record(tenant, staff["operator"], fund, donor_name="=HYPERLINK(evil)")
    login(client, staff["operator"])
    assert client.get("/temple-a/manage/reports/").status_code == 403
    login(client, staff["auditor"])
    page = client.get("/temple-a/manage/reports/")
    assert page.status_code == 200
    for kind in ("collection", "sevas", "donations", "campaigns"):
        response = client.get(f"/temple-a/manage/reports/{kind}.csv")
        assert response.status_code == 200 and response["Content-Type"].startswith("text/csv")
    body = client.get("/temple-a/manage/reports/donations.csv").content.decode("utf-8-sig")
    assert "'=HYPERLINK(evil)" in body and "\n=HYPERLINK" not in body
    with tenant_context(tenant):
        assert AuditEvent.objects.filter(action="report.exported").count() == 5
    assert client.get("/temple-a/manage/reports/secrets.csv").status_code == 404


def test_tax_profile_validation(mutt, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    with pytest.raises(ValidationError, match="before its start"):
        approve_80g(
            tenant,
            staff["accounts"],
            g80_valid_from=date(2027, 1, 1),
            g80_valid_to=date(2026, 1, 1),
        )
