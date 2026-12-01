"""Phase F screens: the public halls pages and online booking, and the office's Hall
bookings and Halls & rooms pages (with permissions and tenant isolation)."""

import pytest
from django.utils import timezone

from apps.payments.models import PaymentOrder
from apps.reservations import services
from apps.reservations.models import Reservation, ReservationChannel, Resource, ResourceSlot
from apps.tenants.context import tenant_context
from tests.factories import login

from .conftest import in_days

pytestmark = pytest.mark.django_db
M = "/temple-a/manage"


def _office(tenant, actor, resource, slot, day, name="Sharma family"):  # type: ignore[no-untyped-def]
    return services.reserve(
        tenant=tenant,
        resource=resource,
        day=day,
        slot=slot,
        channel=ReservationChannel.OFFICE,
        actor=actor,
        contact_name=name,
        payment=services.Payment("CASH"),
    )


def test_public_hall_page_shows_free_and_booked_but_never_who(client, mutt, hall) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    resource, slots = hall
    _office(tenant, owner, resource, slots["morning"], in_days(3), name="Secret Family")
    listing = client.get("/temple-a/halls/").content.decode()
    assert "Main hall" in listing and "from ₹5,000" in listing
    page = client.get(f"/temple-a/halls/{resource.pk}/").content.decode()
    assert "Booked" in page and "Free" in page
    assert "Secret Family" not in page
    assert "Book with the mutt office" in page  # no online payment yet
    home = client.get("/temple-a/").content.decode()
    assert "/temple-a/halls/" in home  # menu link


def test_devotee_books_a_hall_online_and_lands_on_the_pay_page(client, mutt, hall, upi) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    resource, slots = hall
    url = f"/temple-a/halls/{resource.pk}/"
    page = client.get(url).content.decode()
    assert "Book and pay" in page and "cancellation" in page.lower()
    data = {
        "pick": f"{in_days(12).isoformat()}|{slots['evening'].pk}",
        "name": "Lakshmi",
        "phone": "9845022222",
        "occasion": "Seemantha",
        "guests": "120",
    }
    refused = client.post(url, data)  # rules not accepted
    assert refused.status_code == 200
    with tenant_context(tenant):
        assert not Reservation.objects.exists()
    response = client.post(url, {**data, "accept": "on"})
    with tenant_context(tenant):
        order = PaymentOrder.objects.get()
        r = Reservation.objects.get()
    assert response.status_code == 302 and response.url.endswith(f"/pay/{order.public_token}/")
    assert r.status == "RESERVED" and r.occasion == "Seemantha" and r.guests == 120
    pay = client.get(f"/temple-a/pay/{order.public_token}/").content.decode()
    assert "₹7,000" in pay and "Main hall" in pay and "held until" in pay
    again = client.get(url).content.decode()
    assert again.count("Booked") >= 1


def test_choosing_a_taken_time_gives_a_clear_message(client, mutt, hall, upi) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    resource, slots = hall
    _office(tenant, owner, resource, slots["full"], in_days(8))
    response = client.post(
        f"/temple-a/halls/{resource.pk}/",
        {
            "pick": f"{in_days(8).isoformat()}|{slots['morning'].pk}",
            "name": "Lakshmi",
            "phone": "9845022222",
            "accept": "on",
        },
    )
    assert response.status_code == 200 and "just been booked" in response.content.decode()


def test_office_pages_for_the_owner(client, mutt, hall) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    resource, slots = hall
    r = _office(tenant, owner, resource, slots["morning"], in_days(2))
    login(client, owner)
    board = client.get(f"{M}/reservations/").content.decode()
    assert "Sharma family" in board and "Hall bookings" in board and "Halls &" in board
    assert client.get(f"{M}/reservations/new/?resource={resource.pk}").status_code == 200
    detail = client.get(f"{M}/reservations/{r.pk}/").content.decode()
    assert "Cancel this booking" in detail and "₹7,000" in detail
    assert client.get(f"{M}/halls/").status_code == 200
    assert "Sessions and rent" in client.get(f"{M}/halls/{resource.pk}/").content.decode()


def test_office_books_holds_and_takes_payment_through_the_screens(
    client, mutt, hall, staff
) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    resource, slots = hall
    login(client, staff["operator"])
    response = client.post(
        f"{M}/reservations/new/",
        {
            "resource": resource.pk,
            "day": in_days(6).isoformat(),
            "slot": slots["evening"].pk,
            "name": "Iyer",
            "phone": "9845033333",
            "how": "hold",
            "hold_until": in_days(2).isoformat(),
        },
    )
    with tenant_context(tenant):
        r = Reservation.objects.get()
    assert response.status_code == 302 and r.status == "RESERVED" and r.devotee_id is not None
    client.post(f"{M}/reservations/{r.pk}/", {"action": "pay", "mode": "CASH"})
    with tenant_context(tenant):
        r.refresh_from_db()
    assert r.status == "CONFIRMED"
    # Counter staff cannot cancel.
    client.post(f"{M}/reservations/{r.pk}/", {"action": "cancel", "reason": "x"})
    with tenant_context(tenant):
        r.refresh_from_db()
    assert r.status == "CONFIRMED"
    assert client.get(f"{M}/halls/").status_code == 403


def test_payment_link_for_a_phone_hold(client, mutt, hall, staff, upi) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    resource, slots = hall
    hold = services.reserve(
        tenant=tenant,
        resource=resource,
        day=in_days(9),
        slot=slots["morning"],
        channel=ReservationChannel.PHONE,
        actor=owner,
        contact_name="Rao",
        hold_until=timezone.now() + timezone.timedelta(days=2),
    )
    login(client, staff["operator"])
    client.post(f"{M}/reservations/{hold.pk}/", {"action": "link"})
    with tenant_context(tenant):
        order = PaymentOrder.objects.get(reservation=hold)
    page = client.get(f"{M}/reservations/{hold.pk}/").content.decode()
    assert f"/temple-a/pay/{order.public_token}/" in page and order.reference in page


def test_set_up_a_hall_with_sessions_policy_and_closed_dates(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    login(client, owner)
    response = client.post(
        f"{M}/halls/new/",
        {
            "action": "save",
            "name": "Kalyana mantapa",
            "kind": "HALL",
            "unit": "SLOT",
            "capacity": "400",
            "max_nights": "3",
            "advance_days": "120",
            "notice_hours": "48",
            "deposit": "5000",
            "rate": "0",
            "online": "on",
            "at_counter": "on",
            "active": "on",
            "position": "0",
        },
    )
    with tenant_context(tenant):
        resource = Resource.objects.get()
    assert response.status_code == 302 and resource.deposit_paise == 5_000_00
    url = f"{M}/halls/{resource.pk}/"
    client.post(
        url,
        {
            "action": "add_slot",
            "name": "Morning",
            "start_time": "06:00",
            "end_time": "14:00",
            "rent": "8000",
            "weekdays": ["5", "6"],
        },
    )
    client.post(url, {"action": "add_rule", "days_before": "15", "refund_percent": "75"})
    with tenant_context(tenant):
        slot = ResourceSlot.objects.get()
        assert slot.rent_paise == 8_000_00 and slot.weekdays == [5, 6]
        assert resource.cancellation_rules.get().refund_percent == 75
    assert "15 or more days before: 75%" in client.get(url).content.decode()
    client.post(
        f"{M}/halls/",
        {
            "action": "add_blackout",
            "start_date": in_days(30).isoformat(),
            "end_date": in_days(32).isoformat(),
            "reason": "Aradhana mahotsava",
        },
    )
    assert "Aradhana mahotsava" in client.get(f"{M}/halls/").content.decode()


def test_room_form_needs_check_in_and_check_out(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    login(client, owner)
    response = client.post(
        f"{M}/halls/new/",
        {
            "action": "save",
            "name": "Room 1",
            "kind": "ROOM",
            "unit": "NIGHT",
            "max_nights": "3",
            "advance_days": "60",
            "notice_hours": "2",
            "rate": "800",
            "active": "on",
            "position": "0",
        },
    )
    assert response.status_code == 200 and "check-in and a check-out" in response.content.decode()


@pytest.mark.parametrize("role", ["editor", "auditor", "finance"])
def test_roles_without_rights_see_no_hall_pages(client, mutt, hall, staff, role) -> None:  # type: ignore[no-untyped-def]
    login(client, staff[role])
    assert client.get(f"{M}/reservations/").status_code == 403
    assert client.get(f"{M}/reservations/new/").status_code == 403
    assert client.get(f"{M}/halls/").status_code == 403


def test_another_mutts_owner_cannot_open_this_mutts_booking(client, mutt, other, hall) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    _tenant_b, owner_b = other
    resource, slots = hall
    r = _office(tenant, owner, resource, slots["morning"], in_days(2))
    login(client, owner_b)
    assert client.get(f"{M}/reservations/{r.pk}/").status_code in (403, 404)
    assert client.get(f"/temple-b/manage/reservations/{r.pk}/").status_code == 404
    assert client.get(f"/temple-b/halls/{resource.pk}/").status_code == 404
    assert client.get(f"/temple-b/manage/halls/{resource.pk}/").status_code == 404
