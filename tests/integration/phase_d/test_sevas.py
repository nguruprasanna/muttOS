"""SevaBookingService: availability rules, capacity, the booking state machine."""

from datetime import date, time, timedelta

import pytest
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.calendars import services as calendar
from apps.receipts.models import Receipt
from apps.sevas import services
from apps.sevas.models import BookingStatus, SankalpaFieldDefinition, SevaBooking, SevaInstance
from apps.tenants.context import tenant_context

from .conftest import make_seva, tomorrow

CASH = services.Payment("CASH")


def book(tenant, seva, devotee, actor, *, day=None, channel="COUNTER", **kw):  # type: ignore[no-untyped-def]
    return services.book(
        tenant=tenant,
        seva=seva,
        day=day or tomorrow(),
        devotee=devotee,
        channel=channel,
        actor=actor,
        payment=kw.pop("payment", CASH if channel == "COUNTER" else None),
        **kw,
    )


def test_counter_booking_is_confirmed_with_a_gapless_receipt(mutt, staff, devotee) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    seva = make_seva(tenant)
    first = book(tenant, seva, devotee, staff["operator"], quantity=2, performed_for="Family")
    book(tenant, seva, devotee, staff["operator"])
    assert first.status == BookingStatus.CONFIRMED and first.amount_paise == 20_000
    with tenant_context(tenant):
        numbers = list(Receipt.objects.order_by("sequence").values_list("number", flat=True))
        instance = SevaInstance.objects.get(seva=seva, date=tomorrow())
    fy = numbers[0].split("/")[0]
    assert numbers == [f"{fy}/00001", f"{fy}/00002"]
    assert instance.booked == 3
    assert first.receipt.payer_name == "Ramesh" and "Family" in first.receipt.description
    assert first.receipt.tax_statement == ""  # seva payments never carry an 80G statement


def test_capacity_is_never_exceeded(mutt, staff, devotee) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    seva = make_seva(tenant, capacity_per_day=3)
    book(tenant, seva, devotee, staff["operator"], quantity=2)
    with pytest.raises(ValidationError, match="Only 1 place"):
        book(tenant, seva, devotee, staff["operator"], quantity=2)
    book(tenant, seva, devotee, staff["operator"])
    with pytest.raises(ValidationError, match="fully booked"):
        book(tenant, seva, devotee, staff["operator"])
    assert [c.open for c in services.choices(seva, start=tomorrow(), count=1, staff=True)] == [
        False
    ]


def test_database_refuses_overbooking_even_without_the_service(mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    seva = make_seva(tenant, capacity_per_day=1)
    with tenant_context(tenant):
        instance = SevaInstance.objects.create(seva=seva, date=tomorrow(), capacity=1, booked=1)
        with pytest.raises(IntegrityError), transaction.atomic():
            SevaInstance.objects.filter(pk=instance.pk).update(booked=2)


def test_phone_reservation_then_payment_then_completion(mutt, staff, devotee) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    seva = make_seva(tenant)
    booking = book(tenant, seva, devotee, staff["operator"], channel="PHONE")
    assert booking.status == BookingStatus.RESERVED and not hasattr_receipt(booking)
    with pytest.raises(ValidationError):  # a reserved booking cannot be "performed"
        services.complete(actor=staff["operator"], tenant=tenant, booking_id=booking.pk)
    paid = services.record_payment(
        actor=staff["operator"],
        tenant=tenant,
        booking_id=booking.pk,
        payment=services.Payment("UPI", "UTR123"),
    )
    assert paid.status == BookingStatus.CONFIRMED and paid.receipt.payment_reference == "UTR123"
    done = services.complete(actor=staff["operator"], tenant=tenant, booking_id=booking.pk)
    assert done.status == BookingStatus.COMPLETED
    with pytest.raises(ValidationError):
        services.cancel(actor=staff["manager"], tenant=tenant, booking_id=booking.pk, reason="late")


def hasattr_receipt(booking) -> bool:  # type: ignore[no-untyped-def]
    with tenant_context(booking.tenant):
        return Receipt.objects.filter(booking=booking).exists()


def test_cancel_frees_the_place_and_marks_refund_due(mutt, staff, devotee) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    seva = make_seva(tenant, capacity_per_day=1)
    booking = book(tenant, seva, devotee, staff["operator"])
    with pytest.raises(PermissionDenied):  # the counter cannot cancel
        services.cancel(actor=staff["operator"], tenant=tenant, booking_id=booking.pk, reason="x")
    with pytest.raises(ValidationError, match="reason"):
        services.cancel(actor=staff["manager"], tenant=tenant, booking_id=booking.pk, reason=" ")
    cancelled = services.cancel(
        actor=staff["manager"], tenant=tenant, booking_id=booking.pk, reason="Devotee unwell"
    )
    assert cancelled.status == BookingStatus.CANCELLED and cancelled.refund_due
    with tenant_context(tenant):
        assert not Receipt.objects.get(booking=booking).void  # money was received; receipt stays
    book(tenant, seva, devotee, staff["operator"])  # the place is free again


def test_unpaid_reservations_expire_after_their_day(mutt, staff, devotee) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    seva = make_seva(tenant, capacity_per_day=1)
    booking = book(tenant, seva, devotee, staff["operator"], channel="PHONE")
    assert services.expire_unpaid(tenant) == 0
    assert services.expire_unpaid(tenant, today=tomorrow() + timedelta(days=1)) == 1
    with tenant_context(tenant):
        booking.refresh_from_db()
        assert booking.status == BookingStatus.EXPIRED
        assert SevaInstance.objects.get(pk=booking.instance_id).booked == 0


def test_website_books_only_free_sevas_until_online_payment_exists(mutt, devotee) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    paid = make_seva(tenant)
    free = make_seva(tenant, name="Archana", amount_paise=0)
    with pytest.raises(ValidationError, match="Online payment is not available"):
        book(tenant, paid, devotee, None, channel="WEBSITE")
    booking = book(tenant, free, devotee, None, channel="WEBSITE")
    assert booking.status == BookingStatus.CONFIRMED and booking.payment_mode == "FREE"
    offline = make_seva(tenant, name="Counter only", amount_paise=0, online=False)
    with pytest.raises(ValidationError, match="cannot be booked online"):
        book(tenant, offline, devotee, None, channel="WEBSITE")


def test_people_without_counter_rights_cannot_book(mutt, staff, devotee) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    seva = make_seva(tenant)
    for role in ("editor", "auditor", "accounts"):
        with pytest.raises(PermissionDenied):
            book(tenant, seva, devotee, staff[role])


def test_counter_needs_a_payment_method_for_paid_sevas(mutt, staff, devotee) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    seva = make_seva(tenant)
    with pytest.raises(ValidationError, match="how the devotee paid"):
        book(tenant, seva, devotee, staff["operator"], payment=services.Payment("FREE"))


def test_weekday_window_and_date_rules(mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    today = timezone.localdate()
    thursday = today + timedelta(days=(3 - today.weekday()) % 7 or 7)
    seva = make_seva(tenant, weekdays=[3], advance_days=10)
    assert services.unavailable_reason(seva, thursday, staff=True) == ""
    assert "day of the week" in services.unavailable_reason(
        seva, thursday + timedelta(days=1), staff=True
    )
    assert "days ahead" in services.unavailable_reason(seva, today + timedelta(days=11), staff=True)
    assert "passed" in services.unavailable_reason(seva, today - timedelta(days=1), staff=True)
    later = make_seva(tenant, available_from=today + timedelta(days=5))
    assert "Offered from" in services.unavailable_reason(
        later, today + timedelta(days=1), staff=True
    )


def test_online_cutoff_does_not_bind_the_counter(mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    seva = make_seva(tenant, time_of_day=time(7, 0), cutoff_hours=24)
    soon = tomorrow()
    noon_today = timezone.make_aware(timezone.datetime.combine(timezone.localdate(), time(12, 0)))
    early_today = timezone.make_aware(timezone.datetime.combine(timezone.localdate(), time(6, 0)))
    assert "closed" in services.unavailable_reason(seva, soon, now=noon_today)  # < 24h before 7 am
    assert services.unavailable_reason(seva, soon, now=early_today) == ""
    assert services.unavailable_reason(seva, soon, now=noon_today, staff=True) == ""


def test_required_and_choice_booking_details(mutt, staff, devotee) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    seva = make_seva(tenant)
    with tenant_context(tenant):
        gotra = SankalpaFieldDefinition.objects.create(label="Gotra", required=True)
        rashi = SankalpaFieldDefinition.objects.create(
            label="Rashi", kind="CHOICE", choices="Mesha\nVrishabha", seva=seva
        )
    with pytest.raises(ValidationError, match="Gotra"):
        book(tenant, seva, devotee, staff["operator"])
    with pytest.raises(ValidationError, match="valid Rashi"):
        book(
            tenant,
            seva,
            devotee,
            staff["operator"],
            sankalpa={str(gotra.pk): "Kashyapa", str(rashi.pk): "X"},
        )
    booking = book(
        tenant,
        seva,
        devotee,
        staff["operator"],
        sankalpa={str(gotra.pk): "Kashyapa", str(rashi.pk): "Mesha"},
    )
    with tenant_context(tenant):
        assert {(v.label, v.value) for v in booking.sankalpa.all()} == {
            ("Gotra", "Kashyapa"),
            ("Rashi", "Mesha"),
        }


# --- Calendar ---------------------------------------------------------------------------------


def test_calendar_rules_block_sevas_and_the_mutts_own_entry_wins(mutt, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    day = tomorrow()
    seva = make_seva(tenant, blocked_tags=["Ekadashi"])
    csv_text = (
        "date,festival,tags,seva_allowed\n"
        f"{day:%Y-%m-%d},Ekadashi,Ekadashi,\n"
        f"{day + timedelta(days=1):%Y-%m-%d},Grahana,Eclipse,no\n"
    )
    source, count = calendar.import_file(
        actor=owner, tenant=tenant, name="Panchanga 2026", kind="CSV", content=csv_text.encode()
    )
    assert count == 2 and source.priority < 1000
    assert "Ekadashi" in services.unavailable_reason(seva, day, staff=True)
    plain = make_seva(tenant, name="Plain")
    assert "No sevas" in services.unavailable_reason(plain, day + timedelta(days=1), staff=True)
    # The mutt overrides the imported day: its own entry replaces the import for that date.
    calendar.add_entry(
        actor=owner,
        tenant=tenant,
        on=day + timedelta(days=1),
        festival_name="Utsava",
        seva_allowed=True,
    )
    assert services.unavailable_reason(plain, day + timedelta(days=1), staff=True) == ""
    info = calendar.day(tenant, day + timedelta(days=1))
    assert info.festivals == ["Utsava"] and info.source.kind == "MANUAL"
    # Turning the imported calendar off removes its rules.
    calendar.toggle_source(actor=owner, tenant=tenant, source_id=source.pk)
    assert services.unavailable_reason(seva, day, staff=True) == ""


def test_reimport_replaces_and_bad_files_are_explained(mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    calendar.import_file(
        actor=owner,
        tenant=tenant,
        name="P",
        kind="CSV",
        content=b"date,festival\n2026-12-01,A\n2026-12-02,B\n",
    )
    _, count = calendar.import_file(
        actor=owner, tenant=tenant, name="P", kind="CSV", content=b"date,festival\n2026-12-05,C\n"
    )
    assert count == 1
    with tenant_context(tenant):
        from apps.calendars.models import ReligiousDate

        assert list(ReligiousDate.objects.values_list("festival_name", flat=True)) == ["C"]
    with pytest.raises(ValidationError, match="Row 2"):
        calendar.import_file(
            actor=owner, tenant=tenant, name="X", kind="CSV", content=b"date,festival\nsoon,A\n"
        )
    with pytest.raises(ValidationError, match="first row"):
        calendar.import_file(
            actor=owner, tenant=tenant, name="X", kind="CSV", content=b"when,festival\n"
        )


def test_ics_import(mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    ics = (
        "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nDTSTART;VALUE=DATE:20261224\r\n"
        "SUMMARY:Vaikuntha\r\n Ekadashi\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n"
    )
    _, count = calendar.import_file(
        actor=owner, tenant=tenant, name="ICS", kind="ICS", content=ics.encode()
    )
    info = calendar.day(tenant, date(2026, 12, 24))
    assert count == 1 and info.festivals == ["VaikunthaEkadashi"]


def test_blackouts(mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    seva, other = make_seva(tenant), make_seva(tenant, name="Other")
    calendar.add_blackout(
        actor=owner, tenant=tenant, start=tomorrow(), end=tomorrow(), reason="Renovation", seva=seva
    )
    assert services.unavailable_reason(seva, tomorrow(), staff=True) == "Renovation"
    assert services.unavailable_reason(other, tomorrow(), staff=True) == ""
    with pytest.raises(ValidationError):
        calendar.add_blackout(
            actor=owner, tenant=tenant, start=tomorrow(), end=timezone.localdate()
        )


def test_calendar_needs_calendar_rights(mutt, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    calendar.add_entry(actor=staff["manager"], tenant=tenant, on=tomorrow(), festival_name="Ok")
    for role in ("operator", "editor", "accounts", "auditor"):
        with pytest.raises(PermissionDenied):
            calendar.add_entry(actor=staff[role], tenant=tenant, on=tomorrow(), festival_name="No")


def test_bookings_of_another_mutt_are_invisible(mutt, other, staff, devotee) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    seva = make_seva(tenant)
    booking = book(tenant, seva, devotee, staff["operator"], channel="PHONE")
    other_tenant, other_owner = other
    with pytest.raises(ValidationError, match="not found"):
        services.cancel(actor=other_owner, tenant=other_tenant, booking_id=booking.pk, reason="x")
    with tenant_context(other_tenant):
        assert not SevaBooking.objects.filter(pk=booking.pk).exists()
