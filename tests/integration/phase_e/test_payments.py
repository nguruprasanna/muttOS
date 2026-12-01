"""Phase E: payments are confirmed only from verified sources, every event is
idempotent, out-of-order events never corrupt state, and refunds never double."""

import json

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction

from apps.payments import services
from apps.payments.models import (
    AttemptStatus,
    ExceptionKind,
    OrderStatus,
    Payment,
    PaymentStatus,
    PaymentWebhook,
    Provider,
    ReconciliationException,
    Refund,
    RefundStatus,
)
from apps.receipts.models import Receipt
from apps.sevas.models import BookingStatus, SevaBooking, SevaInstance
from apps.tenants.context import tenant_context

from .conftest import UTR, checkout, deliver, gateway, make_seva, past, web_booking

pytestmark = pytest.mark.django_db


def _reload(tenant, obj):  # type: ignore[no-untyped-def]
    with tenant_context(tenant):
        obj.refresh_from_db()
    return obj


def _count(tenant, model, **filters):  # type: ignore[no-untyped-def]
    with tenant_context(tenant):
        return model.objects.filter(**filters).count()


# --- Website booking needs a payment method ---------------------------------------------------


def test_paid_seva_cannot_be_booked_online_without_a_payment_method(mutt, devotee) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    seva = make_seva(tenant)
    with pytest.raises(ValidationError, match="Online payment is not available"):
        web_booking(tenant, seva, devotee)


def test_website_booking_holds_the_place_while_paying(mutt, devotee, upi) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    seva = make_seva(tenant, capacity_per_day=1)
    booking, order = web_booking(tenant, seva, devotee)
    assert booking.status == BookingStatus.RESERVED and booking.hold_expires_at is not None
    assert order.amount_paise == 10_000 and order.currency == "INR" and len(order.reference) == 8
    assert services.open_seva_order(booking).pk == order.pk  # idempotent
    with pytest.raises(ValidationError, match="fully booked"):  # the place is held
        web_booking(tenant, seva, devotee)


# --- Direct UPI: claim → verify --------------------------------------------------------------


def test_upi_claim_then_accounts_verify_confirms_with_receipt(mutt, staff, devotee, upi) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    booking, order = web_booking(tenant, make_seva(tenant), devotee)
    attempt = services.claim_upi(tenant=tenant, order_id=order.pk, utr="4123 4567 8901")
    assert attempt.status == AttemptStatus.CLAIMED and attempt.claimed_utr == UTR
    assert _reload(tenant, order).status == OrderStatus.PENDING
    assert _reload(tenant, booking).hold_expires_at is None  # kept while the bank is checked
    assert _reload(tenant, booking).status == BookingStatus.RESERVED  # NOT confirmed by a claim

    payment = services.verify_claim(actor=staff["finance"], tenant=tenant, attempt_id=attempt.pk)
    assert payment.status == PaymentStatus.CAPTURED and payment.fulfilled
    assert payment.provider_payment_id == f"UTR:{UTR}" and payment.verified_by == staff["finance"]
    booking = _reload(tenant, booking)
    assert booking.status == BookingStatus.CONFIRMED and booking.payment_mode == "UPI"
    with tenant_context(tenant):
        receipt = Receipt.objects.get(booking=booking)
    assert UTR in receipt.payment_reference
    assert _reload(tenant, order).status == OrderStatus.PAID
    # Clicking again changes nothing.
    again = services.verify_claim(actor=staff["finance"], tenant=tenant, attempt_id=attempt.pk)
    assert again.pk == payment.pk and _count(tenant, Receipt) == 1


def test_utr_must_look_right_and_cannot_be_used_twice(mutt, devotee, upi, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    seva = make_seva(tenant)
    _b1, first = web_booking(tenant, seva, devotee)
    _b2, second = web_booking(tenant, seva, devotee)
    with pytest.raises(ValidationError, match="12-digit"):
        services.claim_upi(tenant=tenant, order_id=first.pk, utr="12345")
    services.claim_upi(tenant=tenant, order_id=first.pk, utr=UTR)
    with pytest.raises(ValidationError, match="already been used"):
        services.claim_upi(tenant=tenant, order_id=second.pk, utr=UTR)


def test_rejected_claim_lets_the_devotee_try_again(mutt, staff, devotee, upi) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    booking, order = web_booking(tenant, make_seva(tenant), devotee)
    attempt = services.claim_upi(tenant=tenant, order_id=order.pk, utr=UTR)
    with pytest.raises(ValidationError, match="say why"):
        services.reject_claim(
            actor=staff["accounts"], tenant=tenant, attempt_id=attempt.pk, note=""
        )
    services.reject_claim(
        actor=staff["accounts"], tenant=tenant, attempt_id=attempt.pk, note="Not in bank"
    )
    assert _reload(tenant, order).status == OrderStatus.CREATED
    assert _reload(tenant, booking).hold_expires_at is not None
    assert _count(tenant, Payment) == 0


@pytest.mark.parametrize("who", ["operator", "editor", "auditor"])
def test_only_accounts_roles_can_verify_upi(mutt, staff, devotee, upi, who) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    _booking, order = web_booking(tenant, make_seva(tenant), devotee)
    attempt = services.claim_upi(tenant=tenant, order_id=order.pk, utr=UTR)
    with pytest.raises(PermissionDenied):
        services.verify_claim(actor=staff[who], tenant=tenant, attempt_id=attempt.pk)
    with pytest.raises(PermissionDenied):
        services.reject_claim(actor=staff[who], tenant=tenant, attempt_id=attempt.pk, note="x")


def test_another_mutts_accountant_cannot_verify(mutt, other, devotee, upi) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    other_tenant, other_owner = other
    _booking, order = web_booking(tenant, make_seva(tenant), devotee)
    attempt = services.claim_upi(tenant=tenant, order_id=order.pk, utr=UTR)
    # Their owner has every capability in THEIR mutt; the claim is invisible there.
    with pytest.raises(ValidationError, match="not found"):
        services.verify_claim(actor=other_owner, tenant=other_tenant, attempt_id=attempt.pk)
    with pytest.raises(PermissionDenied):
        services.verify_claim(actor=other_owner, tenant=tenant, attempt_id=attempt.pk)


# --- Gateway webhooks: verified, stored first, idempotent ------------------------------------


def test_signed_webhook_confirms_booking_and_ten_duplicates_change_nothing(
    mutt, devotee, mock_gw
) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    booking, order = web_booking(tenant, make_seva(tenant), devotee)
    attempt = checkout(tenant, order)
    assert _reload(tenant, order).status == OrderStatus.PENDING
    body = gateway(mock_gw).simulate(attempt, outcome="captured")
    for _ in range(10):
        assert deliver(mock_gw, body) == 200
    assert _reload(tenant, booking).status == BookingStatus.CONFIRMED
    assert _count(tenant, Payment) == 1
    assert _count(tenant, Receipt) == 1
    assert _count(tenant, PaymentWebhook, verified=True) == 1
    with tenant_context(tenant):
        hook = PaymentWebhook.objects.get(verified=True)
    assert hook.processed_at is not None and hook.raw_body == body.decode()


def test_forged_webhook_is_stored_unverified_and_cannot_block_the_real_event(
    mutt, devotee, mock_gw
) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    booking, order = web_booking(tenant, make_seva(tenant), devotee)
    attempt = checkout(tenant, order)
    body = gateway(mock_gw).simulate(attempt, outcome="captured")
    assert deliver(mock_gw, body, signed=False) == 401  # same event id, bad signature
    assert _reload(tenant, booking).status == BookingStatus.RESERVED
    assert _count(tenant, PaymentWebhook, verified=False) == 1
    assert deliver(mock_gw, body) == 200  # the genuine event still goes through
    assert _reload(tenant, booking).status == BookingStatus.CONFIRMED


def test_unknown_account_is_404(mutt) -> None:  # type: ignore[no-untyped-def]
    import uuid

    status = services.receive_webhook(
        account_id=uuid.uuid4(), provider=Provider.MOCK, body=b"{}", headers={}
    )
    assert status == 404


def test_out_of_order_events_never_undo_a_success(mutt, devotee, mock_gw) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    booking, order = web_booking(tenant, make_seva(tenant), devotee)
    attempt = checkout(tenant, order)
    gw = gateway(mock_gw)
    captured = gw.simulate(attempt, outcome="captured")
    payment = json.loads(captured)["payment"]
    stale_pending = gw.event_body("payment.created", payment={**payment, "status": "created"})
    stale_failed = gw.event_body("payment.failed", payment={**payment, "status": "failed"})
    assert deliver(mock_gw, captured) == 200
    assert deliver(mock_gw, stale_failed) == 200
    assert deliver(mock_gw, stale_pending) == 200
    with tenant_context(tenant):
        row = Payment.objects.get()
    assert row.status == PaymentStatus.CAPTURED and row.fulfilled
    assert _reload(tenant, booking).status == BookingStatus.CONFIRMED
    assert _count(tenant, Receipt) == 1


def test_success_after_an_earlier_failure_still_confirms(mutt, devotee, mock_gw) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    booking, order = web_booking(tenant, make_seva(tenant), devotee)
    attempt = checkout(tenant, order)
    gw = gateway(mock_gw)
    failed = gw.simulate(attempt, outcome="failed")
    payment = json.loads(failed)["payment"]
    deliver(mock_gw, failed)
    assert _reload(tenant, booking).status == BookingStatus.RESERVED
    late = gw.event_body("payment.captured", payment={**payment, "status": "captured"})
    deliver(mock_gw, late)
    assert _reload(tenant, booking).status == BookingStatus.CONFIRMED


def test_refund_event_before_its_payment_waits_and_is_applied_later(
    mutt, devotee, mock_gw, staff
) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    _booking, order = web_booking(tenant, make_seva(tenant), devotee)
    attempt = checkout(tenant, order)
    gw = gateway(mock_gw)
    captured = gw.simulate(attempt, outcome="captured")
    pay_id = json.loads(captured)["payment"]["id"]
    refund_body = gw.event_body(
        "refund.processed",
        refund={"id": "rfnd_x", "payment_id": pay_id, "amount": 4000, "status": "processed"},
    )
    assert deliver(mock_gw, refund_body) == 200  # stored; cannot apply yet
    with tenant_context(tenant):
        hook = PaymentWebhook.objects.get(verified=True)
    assert hook.processed_at is None and "waiting" in hook.error
    deliver(mock_gw, captured)
    assert services.retry_webhooks(tenant) == 1
    with tenant_context(tenant):
        payment = Payment.objects.get()
        refund = Refund.objects.get()
    assert refund.status == RefundStatus.PROCESSED and refund.amount_paise == 4000
    assert payment.refunded_paise == 4000


# --- Discrepancies become exceptions, never forced through -----------------------------------


def test_wrong_amount_is_not_confirmed(mutt, devotee, mock_gw) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    booking, order = web_booking(tenant, make_seva(tenant), devotee)
    attempt = checkout(tenant, order)
    deliver(mock_gw, gateway(mock_gw).simulate(attempt, outcome="captured", amount_paise=100))
    assert _reload(tenant, booking).status == BookingStatus.RESERVED
    assert _count(tenant, ReconciliationException, kind=ExceptionKind.AMOUNT_MISMATCH) == 1
    assert _count(tenant, Receipt) == 0


def test_paying_twice_gives_one_receipt_and_a_refund_task(mutt, devotee, mock_gw) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    _booking, order = web_booking(tenant, make_seva(tenant), devotee)
    first, second = checkout(tenant, order), None
    deliver(mock_gw, gateway(mock_gw).simulate(first, outcome="captured"))
    # The devotee had a second tab open and paid again.
    with tenant_context(tenant):
        from apps.payments.models import PaymentAttempt

        second = PaymentAttempt.objects.create(order=order, provider=Provider.MOCK)
    gw = gateway(mock_gw)
    order_id = "order_mock_second"
    gw._put("order", order_id, {"amount": order.amount_paise, "currency": "INR", "receipt": "x"})
    with tenant_context(tenant):
        PaymentAttempt.objects.filter(pk=second.pk).update(provider_order_id=order_id)
        second.refresh_from_db()
    deliver(mock_gw, gw.simulate(second, outcome="captured"))
    assert _count(tenant, Receipt) == 1
    assert _count(tenant, ReconciliationException, kind=ExceptionKind.DUPLICATE_PAYMENT) == 1


def test_payment_after_the_hold_lapsed_can_be_confirmed_if_a_place_is_free(
    mutt, devotee, mock_gw, staff
) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    seva = make_seva(tenant, capacity_per_day=1)
    booking, order = web_booking(tenant, seva, devotee)
    attempt = checkout(tenant, order)
    with tenant_context(tenant):
        SevaBooking.objects.filter(pk=booking.pk).update(hold_expires_at=past())
    assert services.expire_holds(tenant) == 1  # the gateway had nothing yet
    assert _reload(tenant, booking).status == BookingStatus.EXPIRED
    assert _reload(tenant, order).status == OrderStatus.EXPIRED
    with tenant_context(tenant):
        assert SevaInstance.objects.get().booked == 0
    deliver(mock_gw, gateway(mock_gw).simulate(attempt, outcome="captured"))
    with tenant_context(tenant):
        exc = ReconciliationException.objects.get(kind=ExceptionKind.PAID_AFTER_EXPIRY)
    with pytest.raises(PermissionDenied):
        services.resolve_exception(
            actor=staff["finance"], tenant=tenant, exception_id=exc.pk, note="x", action="confirm"
        )
    services.resolve_exception(
        actor=staff["accounts"],
        tenant=tenant,
        exception_id=exc.pk,
        note="Place free",
        action="confirm",
    )
    assert _reload(tenant, booking).status == BookingStatus.CONFIRMED
    with tenant_context(tenant):
        assert SevaInstance.objects.get().booked == 1
    assert _reload(tenant, order).status == OrderStatus.PAID


def test_late_payment_cannot_take_a_place_that_was_rebooked(mutt, devotee, mock_gw, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    seva = make_seva(tenant, capacity_per_day=1)
    booking, order = web_booking(tenant, seva, devotee)
    attempt = checkout(tenant, order)
    with tenant_context(tenant):
        SevaBooking.objects.filter(pk=booking.pk).update(hold_expires_at=past())
    services.expire_holds(tenant)
    from apps.sevas.services import Payment as CounterPayment
    from apps.sevas.services import book

    book(  # someone else takes the place at the counter
        tenant=tenant,
        seva=seva,
        day=booking.instance.date,
        devotee=devotee,
        channel="COUNTER",
        actor=staff["operator"],
        payment=CounterPayment("CASH"),
    )
    deliver(mock_gw, gateway(mock_gw).simulate(attempt, outcome="captured"))
    with tenant_context(tenant):
        exc = ReconciliationException.objects.get(kind=ExceptionKind.PAID_AFTER_EXPIRY)
    with pytest.raises(ValidationError, match="fully booked"):
        services.resolve_exception(
            actor=staff["accounts"], tenant=tenant, exception_id=exc.pk, note="x", action="confirm"
        )


def test_hold_is_not_expired_while_a_upi_claim_is_being_checked(mutt, devotee, upi) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    booking, order = web_booking(tenant, make_seva(tenant), devotee)
    services.claim_upi(tenant=tenant, order_id=order.pk, utr=UTR)
    with tenant_context(tenant):
        SevaBooking.objects.filter(pk=booking.pk).update(hold_expires_at=past())
    assert services.expire_holds(tenant) == 0
    assert _reload(tenant, booking).status == BookingStatus.RESERVED


def test_missed_webhook_is_recovered_by_asking_the_gateway(mutt, devotee, mock_gw) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    booking, order = web_booking(tenant, make_seva(tenant), devotee)
    attempt = checkout(tenant, order)
    gateway(mock_gw).simulate(attempt, outcome="captured")  # webhook never arrives
    services.sync_order(tenant, order)  # e.g. the devotee's return, or the nightly run
    assert _reload(tenant, booking).status == BookingStatus.CONFIRMED


# --- Refunds ---------------------------------------------------------------------------------


def _paid_gateway_booking(tenant, devotee, mock_gw):  # type: ignore[no-untyped-def]
    booking, order = web_booking(tenant, make_seva(tenant), devotee)
    deliver(mock_gw, gateway(mock_gw).simulate(checkout(tenant, order), outcome="captured"))
    with tenant_context(tenant):
        return booking, Payment.objects.get(order=order)


def _cancel(tenant, staff, booking):  # type: ignore[no-untyped-def]
    from apps.sevas.services import cancel

    return cancel(
        actor=staff["owner"], tenant=tenant, booking_id=booking.pk, reason="Devotee asked"
    )


def test_refund_needs_the_booking_cancelled_first(mutt, devotee, mock_gw, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    _booking, payment = _paid_gateway_booking(tenant, devotee, mock_gw)
    with pytest.raises(ValidationError, match="Cancel the booking first"):
        services.refund(
            actor=staff["accounts"],
            tenant=tenant,
            payment_id=payment.pk,
            amount_paise=10_000,
            reason="x",
            idempotency_key="key-0000000001",
        )


def test_partial_then_full_refund_and_retries_never_double(mutt, devotee, mock_gw, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    booking, payment = _paid_gateway_booking(tenant, devotee, mock_gw)
    assert _cancel(tenant, staff, booking).refund_due
    args = {
        "actor": staff["accounts"],
        "tenant": tenant,
        "payment_id": payment.pk,
        "reason": "Cancelled",
    }
    first = services.refund(amount_paise=3_000, idempotency_key="key-partial-001", **args)
    assert first.status == RefundStatus.PROCESSED and first.provider_refund_id
    assert not _reload(tenant, booking).refund_due
    again = services.refund(amount_paise=3_000, idempotency_key="key-partial-001", **args)
    assert again.pk == first.pk  # same key → same refund
    assert _reload(tenant, payment).refunded_paise == 3_000
    with pytest.raises(ValidationError, match="at most"):
        services.refund(amount_paise=8_000, idempotency_key="key-too-much-01", **args)
    services.refund(amount_paise=7_000, idempotency_key="key-the-rest-01", **args)
    assert _reload(tenant, payment).refunded_paise == 10_000
    # The gateway's own refund webhooks arriving afterwards change nothing.
    gw = gateway(mock_gw)
    with tenant_context(tenant):
        for r in Refund.objects.all():
            body = gw.event_body(
                "refund.processed",
                refund={
                    "id": r.provider_refund_id,
                    "payment_id": payment.provider_payment_id,
                    "amount": r.amount_paise,
                    "status": "processed",
                },
            )
            deliver(mock_gw, body)
            deliver(mock_gw, body)
    assert _count(tenant, Refund) == 2
    assert _reload(tenant, payment).refunded_paise == 10_000


@pytest.mark.parametrize("who", ["operator", "finance", "manager", "auditor"])
def test_only_the_accounts_approval_role_refunds(mutt, devotee, mock_gw, staff, who) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    booking, payment = _paid_gateway_booking(tenant, devotee, mock_gw)
    _cancel(tenant, staff, booking)
    with pytest.raises(PermissionDenied):
        services.refund(
            actor=staff[who],
            tenant=tenant,
            payment_id=payment.pk,
            amount_paise=100,
            reason="x",
            idempotency_key="key-not-allowed",
        )


def test_direct_upi_refund_is_recorded_with_its_utr(mutt, devotee, upi, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    booking, order = web_booking(tenant, make_seva(tenant), devotee)
    attempt = services.claim_upi(tenant=tenant, order_id=order.pk, utr=UTR)
    payment = services.verify_claim(actor=staff["accounts"], tenant=tenant, attempt_id=attempt.pk)
    _cancel(tenant, staff, booking)
    args = {
        "actor": staff["accounts"],
        "tenant": tenant,
        "payment_id": payment.pk,
        "amount_paise": 10_000,
        "reason": "Cancelled",
    }
    with pytest.raises(ValidationError, match="enter its UTR"):
        services.refund(idempotency_key="key-upi-refund-1", **args)
    row = services.refund(idempotency_key="key-upi-refund-1", reference="998877665544", **args)
    assert row.status == RefundStatus.PROCESSED and row.reference == "998877665544"


def test_failed_gateway_refund_releases_the_amount_and_raises_a_task(
    mutt, devotee, mock_gw, staff
) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    booking, payment = _paid_gateway_booking(tenant, devotee, mock_gw)
    _cancel(tenant, staff, booking)
    row = services.refund(
        actor=staff["accounts"],
        tenant=tenant,
        payment_id=payment.pk,
        amount_paise=10_000,
        reason="Cancelled",
        idempotency_key="key-will-fail-1",
    )
    # Suppose the gateway later reports it failed (before it was processed).
    with tenant_context(tenant):
        Refund.objects.filter(pk=row.pk).update(status=RefundStatus.PENDING)
    gw = gateway(mock_gw)
    deliver(
        mock_gw,
        gw.event_body(
            "refund.failed",
            refund={
                "id": row.provider_refund_id,
                "payment_id": payment.provider_payment_id,
                "amount": 10_000,
                "status": "failed",
            },
        ),
    )
    assert _reload(tenant, row).status == RefundStatus.FAILED
    assert _reload(tenant, payment).refunded_paise == 0
    assert _count(tenant, ReconciliationException, kind=ExceptionKind.REFUND_FAILED) == 1


# --- Online donations ------------------------------------------------------------------------


def test_online_donation_is_recorded_only_when_paid_and_refund_voids_it(
    mutt, mock_gw, staff
) -> None:  # type: ignore[no-untyped-def]
    from apps.campaigns.services import general_fund
    from apps.donations.models import Donation, DonationStatus

    tenant, _ = mutt
    fund = general_fund(tenant)
    order = services.open_donation_order(
        tenant=tenant,
        idempotency_key="web:abc",
        amount_paise=50_100,
        fund=fund,
        name="Sita",
        phone="9876501234",
        email="sita@example.test",
        pan="abcde1234f",
    )
    assert (
        services.open_donation_order(  # the same form posted twice
            tenant=tenant,
            idempotency_key="web:abc",
            amount_paise=50_100,
            fund=fund,
            name="Sita",
        ).pk
        == order.pk
    )
    assert _count(tenant, Donation) == 0
    deliver(mock_gw, gateway(mock_gw).simulate(checkout(tenant, order), outcome="captured"))
    with tenant_context(tenant):
        donation = Donation.objects.get()
        payment = Payment.objects.get()
    assert donation.amount_paise == 50_100 and donation.donor_pan == "ABCDE1234F"
    assert donation.payment_mode == "UPI" and not donation.is_foreign_contribution
    assert _reload(tenant, order).donation_id == donation.pk
    args = {
        "actor": staff["accounts"],
        "tenant": tenant,
        "payment_id": payment.pk,
        "reason": "Asked",
    }
    with pytest.raises(ValidationError, match="in full"):
        services.refund(amount_paise=100, idempotency_key="key-donation-p1", **args)
    services.refund(amount_paise=50_100, idempotency_key="key-donation-f1", **args)
    assert _reload(tenant, donation).status == DonationStatus.VOIDED


def test_donation_order_validation(mutt, other, mock_gw) -> None:  # type: ignore[no-untyped-def]
    from apps.campaigns.services import general_fund

    tenant, _ = mutt
    fund = general_fund(tenant)
    base = {"tenant": tenant, "fund": fund, "name": "X"}
    with pytest.raises(ValidationError, match="smallest"):
        services.open_donation_order(idempotency_key="k1", amount_paise=50, **base)
    with pytest.raises(ValidationError, match="PAN"):
        services.open_donation_order(idempotency_key="k2", amount_paise=10_000, pan="bad", **base)
    other_fund = general_fund(other[0])
    with pytest.raises(ValidationError, match="this mutt's funds"):
        services.open_donation_order(
            tenant=tenant, fund=other_fund, name="X", idempotency_key="k3", amount_paise=10_000
        )


# --- Raw events are evidence -----------------------------------------------------------------


def test_stored_webhooks_cannot_be_altered_or_deleted(mutt, devotee, mock_gw) -> None:  # type: ignore[no-untyped-def]
    from django.db import DatabaseError

    tenant, _ = mutt
    _booking, order = web_booking(tenant, make_seva(tenant), devotee)
    deliver(mock_gw, gateway(mock_gw).simulate(checkout(tenant, order), outcome="captured"))
    with tenant_context(tenant):
        hook = PaymentWebhook.objects.get()
        with pytest.raises(DatabaseError, match="cannot be changed"), transaction.atomic():
            PaymentWebhook.objects.filter(pk=hook.pk).update(raw_body="{}")
        with pytest.raises(DatabaseError, match="cannot be deleted"), transaction.atomic():
            PaymentWebhook.objects.filter(pk=hook.pk).delete()


def test_database_refuses_refunding_more_than_was_paid(mutt, devotee, mock_gw) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    _booking, payment = _paid_gateway_booking(tenant, devotee, mock_gw)
    with tenant_context(tenant), pytest.raises(IntegrityError), transaction.atomic():
        Payment.objects.filter(pk=payment.pk).update(refunded_paise=payment.amount_paise + 1)
