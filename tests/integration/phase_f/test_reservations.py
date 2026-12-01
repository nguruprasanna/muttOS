"""ReservationService: availability rules, holds, payment (office, UPI, gateway),
cancellation with the resource's policy, refunds, the deposit, plan limit,
permissions and tenant isolation."""

import json
from datetime import time, timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.backends.postgresql.psycopg_any import DateTimeTZRange
from django.utils import timezone

from apps.payments import services as payments
from apps.payments.models import (
    ExceptionKind,
    OrderStatus,
    Payment,
    PaymentOrder,
    ReconciliationException,
    Refund,
)
from apps.receipts.models import Receipt
from apps.reservations import services
from apps.reservations.models import (
    DepositStatus,
    Reservation,
    ReservationChannel,
    ReservationStatus,
    Resource,
    ResourceBlackout,
)
from apps.tenants.context import tenant_context
from tests.integration.phase_e.conftest import UTR, checkout, deliver, gateway

from .conftest import in_days, make_hall, make_room, make_slot, policy

pytestmark = pytest.mark.django_db
S = ReservationStatus


def office(tenant, actor, resource, day, slot=None, **kw):  # type: ignore[no-untyped-def]
    return services.reserve(
        tenant=tenant,
        resource=resource,
        day=day,
        slot=slot,
        channel=ReservationChannel.OFFICE,
        actor=actor,
        contact_name=kw.pop("contact_name", "Sharma family"),
        payment=services.Payment("CASH"),
        **kw,
    )


def web(tenant, resource, day, slot=None, devotee=None, **kw):  # type: ignore[no-untyped-def]
    reservation = services.reserve(
        tenant=tenant,
        resource=resource,
        day=day,
        slot=slot,
        channel=ReservationChannel.WEBSITE,
        devotee=devotee,
        contact_name="Ramesh",
        **kw,
    )
    return reservation, services.open_order(reservation)


def reload(tenant, obj):  # type: ignore[no-untyped-def]
    with tenant_context(tenant):
        obj.refresh_from_db()
    return obj


def move_to_past(tenant, reservation, days=1):  # type: ignore[no-untyped-def]
    """The booking took place (tests cannot book in the past through the service)."""
    shift = timedelta(days=(reservation.start_date - timezone.localdate()).days + days)
    with tenant_context(tenant):
        Reservation.objects.filter(pk=reservation.pk).update(
            period=DateTimeTZRange(
                reservation.period.lower - shift, reservation.period.upper - shift, "[)"
            ),
            start_date=reservation.start_date - shift,
        )
    return reload(tenant, reservation)


# --- Booking at the office ----------------------------------------------------------------------


def test_office_booking_is_confirmed_with_rent_plus_deposit_on_the_receipt(mutt, hall) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    resource, slots = hall
    r = office(tenant, owner, resource, in_days(20), slots["morning"], occasion="Upanayana")
    assert r.status == S.CONFIRMED and r.amount_paise == 7_000_00
    assert r.rent_paise == 5_000_00 and r.deposit_paise == 2_000_00
    assert r.deposit_status == DepositStatus.HELD
    with tenant_context(tenant):
        receipt = Receipt.objects.get(reservation=r)
    assert receipt.amount_paise == 7_000_00 and receipt.kind == "RESOURCE"
    assert "refundable deposit ₹2,000" in receipt.description and "Upanayana" in receipt.description


def test_overlapping_sessions_clash_but_back_to_back_ones_do_not(mutt, hall) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    resource, slots = hall
    day = in_days(15)
    office(tenant, owner, resource, day, slots["morning"])
    office(tenant, owner, resource, day, slots["evening"])  # 15:00 after 14:00: fine
    with pytest.raises(ValidationError, match="just been booked"):
        office(tenant, owner, resource, day, slots["full"])  # 6–23 overlaps both
    office(tenant, owner, resource, day + timedelta(days=1), slots["full"])
    other_hall = make_hall(tenant, name="Small hall")
    office(tenant, owner, other_hall, day, make_slot(other_hall, "Full day", 6, 23))


@pytest.mark.parametrize(
    ("days", "fields", "message"),
    [
        (-1, {}, "passed"),
        (200, {}, "days ahead"),
        (5, {"guests": 500}, "holds at most 300"),
    ],
)
def test_booking_rules(mutt, hall, days, fields, message) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    resource, slots = hall
    with pytest.raises(ValidationError, match=message):
        office(tenant, owner, resource, in_days(days), slots["morning"], **fields)


def test_weekdays_blackouts_and_switched_off_sessions(mutt, hall) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    resource, slots = hall
    day = in_days(10)
    slot = slots["evening"]
    with tenant_context(tenant):
        slot.weekdays = [(day.weekday() + 1) % 7]
        slot.save()
    with pytest.raises(ValidationError, match="day of the week"):
        office(tenant, owner, resource, day, slot)
    services.add_blackout(
        actor=owner, tenant=tenant, resource=None, start_date=day, end_date=day, reason="Aradhane"
    )
    with pytest.raises(ValidationError, match="Aradhane"):
        office(tenant, owner, resource, day, slots["morning"])
    services.remove_slot(actor=owner, tenant=tenant, slot_id=slots["full"].pk)
    with tenant_context(tenant):
        slots["full"].refresh_from_db()
    with pytest.raises(ValidationError, match="Choose a session"):
        office(tenant, owner, resource, in_days(11), slots["full"])


def test_online_notice_period_applies_to_the_website_not_the_office(mutt, hall, upi) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    resource, _ = hall
    tomorrow_slot = make_slot(resource, "Late", 22, 23, 1_000_00)
    with tenant_context(tenant):
        Resource.objects.filter(pk=resource.pk).update(notice_hours=72)
        resource.refresh_from_db()
    with pytest.raises(ValidationError, match="closes 72 hours before"):
        web(tenant, resource, in_days(1), tomorrow_slot)
    assert office(tenant, owner, resource, in_days(1), tomorrow_slot).status == S.CONFIRMED


def test_blackout_lists_existing_bookings_without_cancelling_them(mutt, hall) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    resource, slots = hall
    r = office(tenant, owner, resource, in_days(9), slots["morning"])
    row = services.add_blackout(
        actor=owner, tenant=tenant, resource=resource, start_date=in_days(8), end_date=in_days(10)
    )
    assert services.bookings_during(tenant, row) == [r]
    assert reload(tenant, r).status == S.CONFIRMED


# --- Rooms by the night -------------------------------------------------------------------------


def test_rooms_are_booked_by_the_night(mutt, devotee) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    room = make_room(tenant)
    r = office(tenant, owner, room, in_days(5), nights=2, devotee=devotee)
    assert r.rent_paise == 1_600_00 and r.amount_paise == 2_100_00 and r.nights == 2
    assert timezone.localtime(r.period.lower).time() == time(12)
    assert timezone.localtime(r.period.upper).date() == in_days(7)
    with pytest.raises(ValidationError, match="just been booked"):
        office(tenant, owner, room, in_days(6), nights=1)  # the second night is taken
    # check-out 11:00 on day 7, the next guest checks in at 12:00 the same day
    office(tenant, owner, room, in_days(7), nights=1)
    with pytest.raises(ValidationError, match="between 1 and 3 nights"):
        office(tenant, owner, room, in_days(20), nights=4)
    assert [n.booked for n in services.night_grid(room, start=in_days(5), days=4)] == [
        True,
        True,
        True,
        False,
    ]


# --- Phone holds --------------------------------------------------------------------------------


def test_phone_hold_lapses_and_frees_the_time(mutt, hall, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    resource, slots = hall
    hold = services.reserve(
        tenant=tenant,
        resource=resource,
        day=in_days(12),
        slot=slots["morning"],
        channel=ReservationChannel.PHONE,
        actor=staff["operator"],
        contact_name="Rao",
        hold_until=timezone.now() + timedelta(days=2),
    )
    assert hold.status == S.RESERVED
    with pytest.raises(ValidationError, match="just been booked"):
        office(tenant, staff["operator"], resource, in_days(12), slots["full"])
    with tenant_context(tenant):
        Reservation.objects.filter(pk=hold.pk).update(
            hold_expires_at=timezone.now() - timedelta(minutes=1)
        )
    assert services.expire_holds(tenant) == 1
    assert reload(tenant, hold).status == S.EXPIRED
    assert office(tenant, staff["operator"], resource, in_days(12), slots["full"]).status == (
        S.CONFIRMED
    )


def test_phone_hold_is_limited_and_paid_at_the_office(mutt, hall, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    resource, slots = hall
    kwargs = {
        "tenant": tenant,
        "resource": resource,
        "day": in_days(30),
        "slot": slots["evening"],
        "channel": ReservationChannel.PHONE,
        "actor": staff["operator"],
        "contact_name": "Rao",
    }
    with pytest.raises(ValidationError, match="at most 7 days"):
        services.reserve(hold_until=timezone.now() + timedelta(days=10), **kwargs)
    hold = services.reserve(hold_until=timezone.now() + timedelta(days=3), **kwargs)
    paid = services.record_payment(
        actor=staff["operator"],
        tenant=tenant,
        reservation_id=hold.pk,
        payment=services.Payment("UPI", "412300001111"),
    )
    assert paid.status == S.CONFIRMED and paid.hold_expires_at is None
    with tenant_context(tenant):
        assert Receipt.objects.filter(reservation=paid).exists()


def test_the_mutt_can_block_its_own_use_without_charge(mutt, hall, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    resource, slots = hall
    kwargs = {
        "tenant": tenant,
        "resource": resource,
        "day": in_days(3),
        "slot": slots["full"],
        "channel": ReservationChannel.MUTT_USE,
        "contact_name": "Aradhana prasada",
    }
    with pytest.raises(PermissionDenied):
        services.reserve(actor=staff["operator"], **kwargs)
    r = services.reserve(actor=owner, **kwargs)
    assert r.status == S.CONFIRMED and r.amount_paise == 0
    with tenant_context(tenant):
        assert not Receipt.objects.filter(reservation=r).exists()


# --- Online: UPI and gateway --------------------------------------------------------------------


def test_website_booking_needs_online_payment(mutt, hall) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    resource, slots = hall
    with pytest.raises(ValidationError, match="Online payment is not available"):
        web(tenant, resource, in_days(10), slots["morning"])


def test_website_upi_claim_keeps_the_hold_and_verification_confirms(
    mutt, hall, upi, staff, devotee
) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    resource, slots = hall
    r, order = web(tenant, resource, in_days(10), slots["morning"], devotee=devotee)
    assert r.status == S.RESERVED and r.hold_expires_at is not None
    assert order.purpose == "RESOURCE" and order.amount_paise == 7_000_00
    attempt = payments.claim_upi(tenant=tenant, order_id=order.pk, utr=UTR)
    assert reload(tenant, r).hold_expires_at is None
    with tenant_context(tenant):
        Reservation.objects.filter(pk=r.pk).update(hold_expires_at=None)
    assert services.expire_holds(tenant) == 0  # nothing to expire while being checked
    payments.verify_claim(actor=staff["accounts"], tenant=tenant, attempt_id=attempt.pk)
    r = reload(tenant, r)
    assert r.status == S.CONFIRMED and r.payment_mode == "UPI" and UTR in r.payment_reference
    assert reload(tenant, order).status == OrderStatus.PAID


def test_rejected_upi_claim_gives_the_hold_back(mutt, hall, upi, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    resource, slots = hall
    r, order = web(tenant, resource, in_days(10), slots["morning"])
    attempt = payments.claim_upi(tenant=tenant, order_id=order.pk, utr=UTR)
    payments.reject_claim(
        actor=staff["accounts"], tenant=tenant, attempt_id=attempt.pk, note="Not in bank"
    )
    assert reload(tenant, r).hold_expires_at is not None


def test_gateway_webhook_confirms_once_even_when_repeated(mutt, hall, mock_gw) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    resource, slots = hall
    r, order = web(tenant, resource, in_days(10), slots["evening"])
    attempt = checkout(tenant, order)
    body = gateway(mock_gw).simulate(attempt, outcome="captured")
    for _ in range(10):
        assert deliver(mock_gw, body) == 200
    r = reload(tenant, r)
    assert r.status == S.CONFIRMED and r.deposit_status == DepositStatus.HELD
    with tenant_context(tenant):
        assert Receipt.objects.filter(reservation=r).count() == 1
        assert Payment.objects.count() == 1


def test_lapsed_hold_is_asked_about_at_the_gateway_before_it_expires(mutt, hall, mock_gw) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    resource, slots = hall
    r, order = web(tenant, resource, in_days(10), slots["evening"])
    attempt = checkout(tenant, order)
    gateway(mock_gw).simulate(attempt, outcome="captured")  # the webhook never arrives
    with tenant_context(tenant):
        Reservation.objects.filter(pk=r.pk).update(
            hold_expires_at=timezone.now() - timedelta(minutes=1)
        )
    assert services.expire_holds(tenant) == 0
    assert reload(tenant, r).status == S.CONFIRMED


def test_paid_after_the_hold_lapsed_is_reinstated_only_if_still_free(
    mutt, hall, mock_gw, staff
) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    resource, slots = hall
    day = in_days(10)
    late, order = web(tenant, resource, day, slots["morning"])
    attempt = checkout(tenant, order)
    services.expire_hold(tenant, late.pk)
    office(tenant, owner, resource, day, slots["full"])  # someone else takes the day
    deliver(mock_gw, gateway(mock_gw).simulate(attempt, outcome="captured"))
    with tenant_context(tenant):
        exc = ReconciliationException.objects.get(kind=ExceptionKind.PAID_AFTER_EXPIRY)
    with pytest.raises(ValidationError, match="booked by someone else"):
        payments.resolve_exception(
            actor=staff["accounts"],
            tenant=tenant,
            exception_id=exc.pk,
            note="Try",
            action="confirm",
        )
    assert reload(tenant, late).status == S.EXPIRED


def test_late_payment_reinstated_when_the_time_is_free(mutt, hall, mock_gw, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    resource, slots = hall
    late, order = web(tenant, resource, in_days(10), slots["morning"])
    attempt = checkout(tenant, order)
    services.expire_hold(tenant, late.pk)
    deliver(mock_gw, gateway(mock_gw).simulate(attempt, outcome="captured"))
    with tenant_context(tenant):
        exc = ReconciliationException.objects.get(kind=ExceptionKind.PAID_AFTER_EXPIRY)
    payments.resolve_exception(
        actor=staff["accounts"], tenant=tenant, exception_id=exc.pk, note="Ok", action="confirm"
    )
    assert reload(tenant, late).status == S.CONFIRMED


def test_bank_credit_can_be_linked_to_a_held_hall_booking(mutt, hall, upi, staff) -> None:  # type: ignore[no-untyped-def]
    from apps.payments import reconciliation

    tenant, _ = mutt
    resource, slots = hall
    hold = services.reserve(
        tenant=tenant,
        resource=resource,
        day=in_days(14),
        slot=slots["morning"],
        channel=ReservationChannel.PHONE,
        actor=staff["operator"],
        contact_name="Rao",
        hold_until=timezone.now() + timedelta(days=2),
    )
    credit = reconciliation.add_credit(
        actor=staff["accounts"],
        tenant=tenant,
        credited_on=timezone.localdate(),
        amount_paise=7_000_00,
        utr=UTR,
        narration="UPI RAO",
    )
    reconciliation.link_credit(
        actor=staff["accounts"], tenant=tenant, credit_id=credit.pk, reservation_id=hold.pk
    )
    assert reload(tenant, hold).status == S.CONFIRMED


# --- Cancellation, refunds and the deposit -----------------------------------------------------


def test_cancellation_follows_the_resources_policy(mutt, hall) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    resource, slots = hall
    policy(resource, (30, 90), (7, 50))
    far = office(tenant, owner, resource, in_days(40), slots["morning"])
    near = office(tenant, owner, resource, in_days(10), slots["morning"])
    late = office(tenant, owner, resource, in_days(3), slots["morning"])
    q = services.refund_quote(far)
    assert (q.percent, q.rent_back, q.deposit_back) == (90, 4_500_00, 2_000_00)
    assert services.refund_quote(near).rent_back == 2_500_00
    assert services.refund_quote(late).rent_back == 0
    assert services.refund_quote(late, by_mutt=True).total == 7_000_00
    near = services.cancel(actor=owner, tenant=tenant, reservation_id=near.pk, reason="Postponed")
    assert near.status == S.CANCELLED and near.refund_due_paise == 4_500_00
    mutt_cancel = services.cancel(
        actor=owner, tenant=tenant, reservation_id=late.pk, reason="Mutt needs it", by_mutt=True
    )
    assert mutt_cancel.refund_due_paise == 7_000_00
    # The time is free again.
    office(tenant, owner, resource, in_days(10), slots["full"])


def test_cancelling_an_unpaid_hold_owes_nothing(mutt, hall, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    resource, slots = hall
    hold = services.reserve(
        tenant=tenant,
        resource=resource,
        day=in_days(14),
        slot=slots["morning"],
        channel=ReservationChannel.PHONE,
        actor=owner,
        contact_name="Rao",
        hold_until=timezone.now() + timedelta(days=2),
    )
    cancelled = services.cancel(actor=owner, tenant=tenant, reservation_id=hold.pk, reason="No")
    assert cancelled.refund_due_paise == 0


def test_online_refund_after_cancellation_is_idempotent(mutt, hall, mock_gw, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    resource, slots = hall
    policy(resource, (7, 50))
    r, order = web(tenant, resource, in_days(10), slots["morning"])
    deliver(mock_gw, gateway(mock_gw).simulate(checkout(tenant, order), outcome="captured"))
    with pytest.raises(ValidationError, match="Cancel the booking first"):
        payments.refund(
            actor=staff["accounts"],
            tenant=tenant,
            payment_id=services.online_payment(r).pk,
            amount_paise=100,
            reason="x",
            idempotency_key="early-refund-key",
        )
    services.cancel(actor=owner, tenant=tenant, reservation_id=r.pk, reason="Postponed")
    for _ in range(2):  # double click
        services.refund_cancelled(
            actor=staff["accounts"], tenant=tenant, reservation_id=r.pk, amount_paise=4_500_00
        )
    with tenant_context(tenant):
        assert Refund.objects.count() == 1 and Refund.objects.get().amount_paise == 4_500_00
    assert reload(tenant, r).refund_due_paise == 0


def test_office_paid_refund_is_recorded_by_hand(mutt, hall, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    resource, slots = hall
    r = office(tenant, owner, resource, in_days(10), slots["morning"])
    services.cancel(actor=owner, tenant=tenant, reservation_id=r.pk, reason="Postponed")
    with pytest.raises(PermissionDenied):
        services.refund_cancelled(
            actor=staff["manager"], tenant=tenant, reservation_id=r.pk, amount_paise=100
        )
    with pytest.raises(ValidationError, match="how the money was returned"):
        services.refund_cancelled(
            actor=staff["accounts"], tenant=tenant, reservation_id=r.pk, amount_paise=2_000_00
        )
    services.refund_cancelled(
        actor=staff["accounts"],
        tenant=tenant,
        reservation_id=r.pk,
        amount_paise=2_000_00,
        reference="Cash",
    )
    with pytest.raises(ValidationError, match="at most"):
        services.refund_cancelled(
            actor=staff["accounts"],
            tenant=tenant,
            reservation_id=r.pk,
            amount_paise=1,
            reference="Cash",
        )


def test_deposit_is_returned_after_the_booking_less_what_is_kept(
    mutt, hall, mock_gw, staff
) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    resource, slots = hall
    r, order = web(tenant, resource, in_days(10), slots["morning"])
    deliver(mock_gw, gateway(mock_gw).simulate(checkout(tenant, order), outcome="captured"))
    with pytest.raises(ValidationError, match="not started yet"):
        services.complete(actor=staff["operator"], tenant=tenant, reservation_id=r.pk)
    r = move_to_past(tenant, r)
    services.complete(actor=staff["operator"], tenant=tenant, reservation_id=r.pk)
    payment = services.online_payment(r)
    with pytest.raises(ValidationError, match="return the deposit from the booking"):
        payments.refund(
            actor=staff["accounts"],
            tenant=tenant,
            payment_id=payment.pk,
            amount_paise=100,
            reason="x",
            idempotency_key="generic-refund-key",
        )
    kwargs = {"tenant": tenant, "reservation_id": r.pk}
    with pytest.raises(PermissionDenied):
        services.settle_deposit(actor=staff["operator"], keep_paise=0, **kwargs)
    with pytest.raises(ValidationError, match="why part of the deposit"):
        services.settle_deposit(actor=staff["accounts"], keep_paise=500_00, **kwargs)
    services.settle_deposit(
        actor=staff["accounts"], keep_paise=500_00, reason="Broken chairs", **kwargs
    )
    r = reload(tenant, r)
    assert r.deposit_status == DepositStatus.PART_RETURNED and r.deposit_returned_paise == 1_500_00
    with tenant_context(tenant):
        refund = Refund.objects.get()
    assert refund.amount_paise == 1_500_00 and refund.idempotency_key == f"deposit-{r.pk}"
    with pytest.raises(ValidationError, match="already been dealt with"):
        services.settle_deposit(actor=staff["accounts"], keep_paise=0, **kwargs)


def test_cash_deposit_needs_a_note_of_how_it_was_returned(mutt, hall, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    resource, slots = hall
    r = move_to_past(tenant, office(tenant, owner, resource, in_days(4), slots["morning"]))
    services.complete(actor=owner, tenant=tenant, reservation_id=r.pk)
    kwargs = {"actor": staff["accounts"], "tenant": tenant, "reservation_id": r.pk}
    with pytest.raises(ValidationError, match="how the deposit was returned"):
        services.settle_deposit(keep_paise=0, **kwargs)
    services.settle_deposit(keep_paise=2_000_00, reason="Damage to the stage", **kwargs)
    assert reload(tenant, r).deposit_status == DepositStatus.KEPT


def test_state_machine_rejects_invalid_moves(mutt, hall) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    resource, slots = hall
    r = office(tenant, owner, resource, in_days(5), slots["morning"])
    services.cancel(actor=owner, tenant=tenant, reservation_id=r.pk, reason="x")
    with pytest.raises(services.InvalidTransition):
        services.complete(actor=owner, tenant=tenant, reservation_id=r.pk)
    with pytest.raises(services.InvalidTransition):
        services.record_payment(
            actor=owner, tenant=tenant, reservation_id=r.pk, payment=services.Payment("CASH")
        )
    assert (
        services.confirm_paid(
            tenant=tenant, reservation_id=r.pk, mode="UPI", reference="x", paid_at=timezone.now()
        )
        is False
    )


# --- Permissions, plan limit, isolation ---------------------------------------------------------


@pytest.mark.parametrize("role", ["editor", "auditor", "finance", "accounts"])
def test_roles_without_reservation_rights_cannot_book(mutt, hall, staff, role) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    resource, slots = hall
    with pytest.raises(PermissionDenied):
        office(tenant, staff[role], resource, in_days(5), slots["morning"])


def test_counter_staff_book_but_cannot_cancel_or_set_up(mutt, hall, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    resource, slots = hall
    r = office(tenant, staff["operator"], resource, in_days(5), slots["morning"])
    with pytest.raises(PermissionDenied):
        services.cancel(actor=staff["operator"], tenant=tenant, reservation_id=r.pk, reason="x")
    with pytest.raises(PermissionDenied):
        services.save_resource(actor=staff["operator"], tenant=tenant, resource=Resource(name="x"))
    with pytest.raises(PermissionDenied):
        services.save_rule(
            actor=staff["operator"],
            tenant=tenant,
            resource=resource,
            days_before=1,
            refund_percent=1,
        )
    with pytest.raises(PermissionDenied):
        services.add_blackout(
            actor=staff["operator"],
            tenant=tenant,
            resource=None,
            start_date=in_days(1),
            end_date=in_days(1),
        )
    services.cancel(actor=staff["manager"], tenant=tenant, reservation_id=r.pk, reason="ok")


def test_plan_limits_how_many_halls_are_offered(mutt) -> None:  # type: ignore[no-untyped-def]
    from apps.plans.services import plan_for

    tenant, owner = mutt
    limit = plan_for(tenant).max_resources
    assert limit == 1  # the free plan
    services.save_resource(actor=owner, tenant=tenant, resource=Resource(name="Hall"))
    with pytest.raises(ValidationError, match="plan allows 1"):
        services.save_resource(actor=owner, tenant=tenant, resource=Resource(name="Room"))
    services.save_resource(
        actor=owner, tenant=tenant, resource=Resource(name="Room (not offered)", active=False)
    )


def test_another_mutt_cannot_book_or_see_this_mutts_halls(mutt, other, hall) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    tenant_b, owner_b = other
    resource, slots = hall
    r = office(tenant, owner, resource, in_days(5), slots["morning"])
    with pytest.raises(PermissionDenied):
        office(tenant_b, owner_b, resource, in_days(6), slots["morning"])
    with tenant_context(tenant_b):
        assert not Reservation.objects.filter(pk=r.pk).exists()
        assert not Resource.objects.exists()
        assert not ResourceBlackout.objects.exists()
        assert not PaymentOrder.objects.exists()


def test_webhook_body_for_this_mutts_order_is_not_trusted_from_another_mutt(
    mutt, other, hall, mock_gw
) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    tenant_b, owner_b = other
    resource, slots = hall
    r, order = web(tenant, resource, in_days(10), slots["morning"])
    attempt = checkout(tenant, order)
    body = json.loads(gateway(mock_gw).simulate(attempt, outcome="captured"))
    account_b = payments.save_gateway(
        actor=owner_b, tenant=tenant_b, provider="MOCK", enabled=True, mode="TEST", key_id=""
    )
    deliver(account_b, json.dumps(body).encode())
    assert reload(tenant, r).status == S.RESERVED
