"""Phase E: payment settings (who may change where money goes), plan gating,
gateway reconciliation and bank-statement matching for direct UPI."""

import io
from datetime import timedelta

import pytest
from django.core import mail
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.audit.models import AuditEvent
from apps.payments import reconciliation, services
from apps.payments.models import (
    AttemptStatus,
    BankCredit,
    ExceptionKind,
    Payment,
    PaymentAccount,
    Provider,
    ReconciliationException,
)
from apps.sevas.models import BookingStatus
from apps.tenants.context import tenant_context

from .conftest import UTR, checkout, deliver, gateway, make_seva, web_booking

pytestmark = pytest.mark.django_db


def _paid_plan(tenant):  # type: ignore[no-untyped-def]
    from apps.plans.models import StoragePlan, TenantPlan
    from apps.plans.services import ensure_default_plans

    ensure_default_plans()
    TenantPlan.objects.update_or_create(
        tenant=tenant, defaults={"plan": StoragePlan.objects.get(code="basic")}
    )


def _png() -> SimpleUploadedFile:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(buf, "PNG")
    return SimpleUploadedFile("qr.png", buf.getvalue(), content_type="image/png")


# --- Settings ---------------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["manager", "finance", "operator", "auditor"])
def test_only_owner_and_accounts_approver_set_where_money_goes(mutt, staff, who) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    with pytest.raises(PermissionDenied):
        services.save_upi(
            actor=staff[who], tenant=tenant, enabled=True, upi_id="x@ok", payee_name=""
        )
    with pytest.raises(PermissionDenied):
        services.save_gateway(
            actor=staff[who],
            tenant=tenant,
            provider=Provider.MOCK,
            enabled=True,
            mode="TEST",
            key_id="",
        )


def test_upi_settings_validate_and_notify_owners(mutt, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    with pytest.raises(ValidationError, match="does not look right"):
        services.save_upi(
            actor=staff["accounts"], tenant=tenant, enabled=True, upi_id="nope", payee_name=""
        )
    with pytest.raises(ValidationError, match="before switching UPI on"):
        services.save_upi(
            actor=staff["accounts"], tenant=tenant, enabled=True, upi_id="", payee_name=""
        )
    from django.test import TestCase

    with TestCase.captureOnCommitCallbacks(execute=True):
        account = services.save_upi(
            actor=staff["accounts"],
            tenant=tenant,
            enabled=True,
            upi_id="",
            payee_name="Temple A",
            qr_upload=_png(),
        )
    assert account.has_qr and account.qr_content_type == "image/png"
    assert services.online_payment_ready(tenant)
    assert mail.outbox and "Payment settings changed" in mail.outbox[-1].subject
    assert {"owner@a.example.test", "accounts@a.example.test"} <= set(mail.outbox[-1].to)


def test_a_non_image_qr_is_refused(mutt, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    fake = SimpleUploadedFile("qr.png", b"<script>alert(1)</script>", content_type="image/png")
    with pytest.raises(ValidationError):
        services.save_upi(
            actor=staff["owner"],
            tenant=tenant,
            enabled=True,
            upi_id="",
            payee_name="",
            qr_upload=fake,
        )


def test_gateways_need_a_paid_plan(mutt, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    args = {
        "actor": owner,
        "tenant": tenant,
        "provider": Provider.RAZORPAY,
        "mode": "TEST",
        "key_id": "rzp_test_abc",
        "secret": "s3cret-value",
        "webhook_secret": "wh-secret",
    }
    with pytest.raises(ValidationError, match="paid plans"):
        services.save_gateway(enabled=True, **args)
    _paid_plan(tenant)
    with pytest.raises(ValidationError, match="starts with rzp_live_"):
        services.save_gateway(enabled=True, **{**args, "mode": "LIVE"})
    account = services.save_gateway(enabled=True, **args)
    assert account.enabled and account.has_secret
    assert services.usable(account, gateways_ok=True)


def test_gateway_secrets_are_encrypted_and_never_audited(mutt, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    _paid_plan(tenant)
    account = services.save_gateway(
        actor=owner,
        tenant=tenant,
        provider=Provider.CASHFREE,
        enabled=True,
        mode="TEST",
        key_id="cf-client",
        secret="very-secret-value",
    )
    with tenant_context(tenant):
        row = PaymentAccount.objects.get(pk=account.pk)
        events = list(AuditEvent.objects.filter(action="payment.gateway_saved"))
    assert b"very-secret-value" not in bytes(row.secret_enc)
    assert events and "very-secret-value" not in str(events[0].safe_metadata)
    # The ciphertext is bound to this row: copied elsewhere it does not decrypt.
    from apps.core.crypto import DecryptionError, decrypt

    with pytest.raises(DecryptionError):
        decrypt(row.secret_enc, context="tenant:other:payment:x:secret")


def test_plan_lapse_switches_gateways_off_but_not_upi(mutt, staff, upi) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    _paid_plan(tenant)
    services.save_gateway(
        actor=owner,
        tenant=tenant,
        provider=Provider.RAZORPAY,
        enabled=True,
        mode="TEST",
        key_id="rzp_test_abc",
        secret="s",
        webhook_secret="w",
    )
    assert [m.provider for m in services.methods(tenant)] == [
        Provider.UPI_DIRECT,
        Provider.RAZORPAY,
    ]
    from apps.plans.models import TenantPlan

    TenantPlan.objects.filter(tenant=tenant).update(
        valid_until=timezone.localdate() - timedelta(days=1)
    )
    assert [m.provider for m in services.methods(tenant)] == [Provider.UPI_DIRECT]


# --- Gateway reconciliation ------------------------------------------------------------------


def _captured(tenant, devotee, mock_gw):  # type: ignore[no-untyped-def]
    _booking, order = web_booking(tenant, make_seva(tenant), devotee)
    attempt = checkout(tenant, order)
    deliver(mock_gw, gateway(mock_gw).simulate(attempt, outcome="captured"))
    with tenant_context(tenant):
        return Payment.objects.get(order=order)


def test_payouts_mark_payments_settled(mutt, devotee, mock_gw) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    payment = _captured(tenant, devotee, mock_gw)
    day = timezone.localdate() - timedelta(days=1)
    gateway(mock_gw).settle(day, [payment.provider_payment_id], fee_paise=236)
    reconciliation.reconcile(tenant, day=day)
    reconciliation.reconcile(tenant, day=day)  # twice: nothing doubles
    with tenant_context(tenant):
        payment.refresh_from_db()
        assert payment.settled_at is not None and payment.settlement.fees_paise == 236
        assert payment.settlement.items.count() == 1
        assert not ReconciliationException.objects.exists()


def test_payout_that_does_not_add_up_is_flagged(mutt, devotee, mock_gw) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    payment = _captured(tenant, devotee, mock_gw)
    day = timezone.localdate() - timedelta(days=1)
    gateway(mock_gw).settle(day, [payment.provider_payment_id], short_by=500)
    reconciliation.reconcile(tenant, day=day)
    with tenant_context(tenant):
        assert (
            ReconciliationException.objects.filter(kind=ExceptionKind.SETTLEMENT_MISMATCH).count()
            == 1
        )


def test_payout_of_a_payment_we_never_recorded_is_flagged(mutt, devotee, mock_gw) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    gw = gateway(mock_gw)
    gw._put(
        "payment",
        "pay_mock_stranger",
        {"id": "pay_mock_stranger", "order_id": "order_x", "amount": 999, "status": "captured"},
    )
    day = timezone.localdate() - timedelta(days=1)
    gw.settle(day, ["pay_mock_stranger"])
    reconciliation.reconcile(tenant, day=day)
    with tenant_context(tenant):
        assert (
            ReconciliationException.objects.filter(kind=ExceptionKind.MISSING_INTERNAL).count() == 1
        )


def test_received_but_never_paid_out_is_flagged_after_the_grace_period(
    mutt, devotee, mock_gw, settings
) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    payment = _captured(tenant, devotee, mock_gw)
    with tenant_context(tenant):
        Payment.objects.filter(pk=payment.pk).update(
            captured_at=timezone.now() - timedelta(days=settings.PAYMENT_SETTLEMENT_GRACE_DAYS + 1)
        )
    reconciliation.reconcile(tenant)
    with tenant_context(tenant):
        assert ReconciliationException.objects.filter(kind=ExceptionKind.NOT_SETTLED).count() == 1


def test_nightly_run_recovers_a_missed_webhook(mutt, devotee, mock_gw) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    booking, order = web_booking(tenant, make_seva(tenant), devotee)
    gateway(mock_gw).simulate(checkout(tenant, order), outcome="captured")
    reconciliation.reconcile(tenant)
    with tenant_context(tenant):
        booking.refresh_from_db()
    assert booking.status == BookingStatus.CONFIRMED


def test_tasks_run_for_every_mutt(mutt, devotee, mock_gw) -> None:  # type: ignore[no-untyped-def]
    from apps.payments.tasks import expire_holds_all, reconcile_all

    assert reconcile_all() == 1
    assert expire_holds_all() == 0


# --- Bank statement (direct UPI) -------------------------------------------------------------

STATEMENT = """Account Statement,,,,,
Account No,XXXX1234,,,,
,,,,,
Txn Date,Narration,Chq/Ref No,Withdrawal Amt,Deposit Amt,Balance
{d},UPI/{utr}/Ramesh/okaxis,{utr},,100.00,"1,000.00"
{d},UPI/555566667777/Sita/ybl,555566667777,,"1,001.00","2,001.00"
{d},NEFT-RENT,N123,500.00,,"1,501.00"
,Closing balance,,,,
"""


def _statement(utr: str = UTR) -> SimpleUploadedFile:
    text = STATEMENT.format(d=timezone.localdate().strftime("%d/%m/%Y"), utr=utr)
    return SimpleUploadedFile("statement.csv", text.encode(), content_type="text/csv")


def test_statement_import_confirms_matching_claims_and_is_safe_to_repeat(
    mutt, staff, devotee, upi
) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    booking, order = web_booking(tenant, make_seva(tenant), devotee)
    services.claim_upi(tenant=tenant, order_id=order.pk, utr=UTR)
    result = reconciliation.import_statement(
        actor=staff["finance"], tenant=tenant, upload=_statement()
    )
    assert (result.added, result.matched) == (2, 1)  # the debit is skipped
    with tenant_context(tenant):
        booking.refresh_from_db()
        payment = Payment.objects.get()
        assert BankCredit.objects.get(utr=UTR).payment_id == payment.pk
    assert booking.status == BookingStatus.CONFIRMED and payment.settled_at is not None
    again = reconciliation.import_statement(
        actor=staff["finance"], tenant=tenant, upload=_statement()
    )
    assert (again.added, again.duplicates, again.matched) == (0, 2, 0)


def test_unclaimed_credit_is_linked_to_a_phone_booking_or_recorded_as_donation(
    mutt, staff, devotee
) -> None:  # type: ignore[no-untyped-def]
    from apps.campaigns.services import general_fund
    from apps.donations.models import Donation
    from apps.sevas.services import book

    tenant, _ = mutt
    seva = make_seva(tenant, amount_paise=100_00)
    phone = book(
        tenant=tenant,
        seva=seva,
        day=timezone.localdate() + timedelta(days=2),
        devotee=devotee,
        channel="PHONE",
        actor=staff["operator"],
    )
    reconciliation.import_statement(actor=staff["finance"], tenant=tenant, upload=_statement())
    with tenant_context(tenant):
        mine = BankCredit.objects.get(utr=UTR)
        sita = BankCredit.objects.get(utr="555566667777")
    reconciliation.link_credit(
        actor=staff["finance"], tenant=tenant, credit_id=mine.pk, booking_id=phone.pk
    )
    reconciliation.link_credit(
        actor=staff["finance"],
        tenant=tenant,
        credit_id=sita.pk,
        fund=general_fund(tenant),
        donor_name="Sita",
    )
    with tenant_context(tenant):
        phone.refresh_from_db()
        donation = Donation.objects.get()
    assert phone.status == BookingStatus.CONFIRMED and UTR in phone.payment_reference
    assert donation.amount_paise == 1_001_00 and donation.donor_name == "Sita"
    with pytest.raises(ValidationError, match="already dealt with"):
        reconciliation.link_credit(
            actor=staff["finance"], tenant=tenant, credit_id=mine.pk, fund=general_fund(tenant)
        )


@pytest.mark.parametrize("who", ["operator", "editor", "auditor"])
def test_bank_work_needs_payment_verify(mutt, staff, who) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    with pytest.raises(PermissionDenied):
        reconciliation.import_statement(actor=staff[who], tenant=tenant, upload=_statement())
    with pytest.raises(PermissionDenied):
        reconciliation.add_credit(
            actor=staff[who],
            tenant=tenant,
            credited_on=timezone.localdate(),
            amount_paise=100,
            utr="1",
        )


def test_verified_upi_missing_from_the_statement_is_flagged(mutt, staff, devotee, upi) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    _booking, order = web_booking(tenant, make_seva(tenant), devotee)
    attempt = services.claim_upi(tenant=tenant, order_id=order.pk, utr="111122223333")
    payment = services.verify_claim(actor=staff["accounts"], tenant=tenant, attempt_id=attempt.pk)
    with tenant_context(tenant):
        Payment.objects.filter(pk=payment.pk).update(captured_at=timezone.now() - timedelta(days=2))
    old = (timezone.localdate() - timedelta(days=3)).strftime("%d/%m/%Y")
    text = STATEMENT.format(d=old, utr=UTR).replace(
        old, timezone.localdate().strftime("%d/%m/%Y"), 1
    )
    reconciliation.import_statement(
        actor=staff["accounts"],
        tenant=tenant,
        upload=SimpleUploadedFile("s.csv", text.encode(), content_type="text/csv"),
    )
    with tenant_context(tenant):
        assert ReconciliationException.objects.filter(kind=ExceptionKind.NOT_IN_BANK).count() == 1


def test_statement_parser_handles_amount_and_type_columns() -> None:
    text = (
        "Date,Description,Ref No,Amount,Type\n"
        "02-12-2026,UPI/987654321098/x,,250.50,CR\n"
        "02-12-2026,ATM,,100,DR\n"
    )
    credits, _problems = reconciliation.parse_statement(text.encode())
    assert (
        len(credits) == 1 and credits[0]["amount"] == 25_050 and credits[0]["utr"] == "987654321098"
    )
    with pytest.raises(ValidationError, match="column headings"):
        reconciliation.parse_statement(b"a,b,c\n1,2,3\n")


def test_claimed_attempt_states(mutt, devotee, upi) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    _booking, order = web_booking(tenant, make_seva(tenant), devotee)
    attempt = services.claim_upi(tenant=tenant, order_id=order.pk, utr=UTR)
    assert attempt.status == AttemptStatus.CLAIMED
    assert services.claim_upi(tenant=tenant, order_id=order.pk, utr=UTR).pk == attempt.pk
