"""Phase D screens: counter flow, role access to each page, public pages."""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.calendars import services as calendar
from apps.campaigns.models import Campaign, CampaignStatus, Fund
from apps.devotees.models import Devotee
from apps.donations.models import Donation
from apps.receipts.models import Receipt
from apps.sevas.models import BookingStatus, SevaBooking
from apps.tenants.context import tenant_context
from tests.factories import login, make_cms_tenant

from .conftest import make_seva, tomorrow

M = "/temple-a/manage"


def test_counter_four_steps_new_devotee_to_receipt(client, mutt, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    from apps.sevas.catalogue import ensure_default_fields

    seva = make_seva(tenant, name="Panchamrita", amount_paise=101_00)
    ensure_default_fields(tenant)  # optional Gotra / Nakshatra
    login(client, staff["operator"])
    assert "Devotee's mobile number" in client.get(f"{M}/counter/").content.decode()
    # 1. mobile number (unknown) → new devotee form
    page = client.post(f"{M}/counter/", {"action": "find", "phone": "98450 12345"}).content.decode()
    assert "New devotee" in page and "+919845012345" in page
    client.post(
        f"{M}/counter/",
        {"action": "new", "phone": "+919845012345", "name": "Lakshmi", "gotra": "Bharadwaja"},
    )
    # 2. choose the seva
    page = client.get(f"{M}/counter/").content.decode()
    assert "Lakshmi" in page and "Panchamrita" in page and "₹101" in page
    page = client.get(f"{M}/counter/?seva={seva.pk}").content.decode()
    assert 'value="Bharadwaja"' in page  # the devotee's gotra is prefilled
    # 3. pay  → 4. receipt
    response = client.post(
        f"{M}/counter/book/",
        {
            "seva": seva.pk,
            "day": tomorrow().isoformat(),
            "quantity": "1",
            "mode": "UPI",
            "reference": "UTR9",
        },
    )
    with tenant_context(tenant):
        booking = SevaBooking.objects.get()
        receipt = Receipt.objects.get(booking=booking)
    assert response.status_code == 302 and response.url == f"{M}/receipts/{receipt.pk}/"
    page = client.get(response.url).content.decode()
    assert receipt.number in page and "Lakshmi" in page and "₹101" in page
    # Next devotee: the same mobile number finds the existing record.
    client.post(f"{M}/counter/", {"action": "reset"})
    client.post(f"{M}/counter/", {"action": "find", "phone": "9845012345"})
    assert "Lakshmi" in client.get(f"{M}/counter/").content.decode()
    with tenant_context(tenant):
        assert Devotee.objects.count() == 1


def test_counter_donation_and_phone_reservation(client, mutt, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    seva = make_seva(tenant)
    login(client, staff["operator"])
    client.post(f"{M}/counter/", {"action": "find", "phone": "9000000001"})
    client.post(f"{M}/counter/", {"action": "new", "phone": "+919000000001", "name": "Devotee"})
    page = client.get(f"{M}/counter/?donation=1").content.decode()
    assert "General fund" in page
    with tenant_context(tenant):
        fund = Fund.objects.get(is_general=True)
    response = client.post(
        f"{M}/counter/donate/", {"amount": "1,001", "fund": fund.pk, "mode": "CASH"}
    )
    with tenant_context(tenant):
        donation = Donation.objects.get()
        receipt_id = donation.receipt.pk
    assert donation.amount_paise == 1001_00 and response.url.endswith(f"/receipts/{receipt_id}/")
    response = client.post(
        f"{M}/counter/donate/", {"amount": "abc", "fund": fund.pk, "mode": "CASH"}
    )
    assert response.status_code == 302
    assert "amount in rupees" in client.get(response.url).content.decode()
    client.post(
        f"{M}/counter/book/", {"seva": seva.pk, "day": tomorrow().isoformat(), "pay_later": "1"}
    )
    with tenant_context(tenant):
        reserved = SevaBooking.objects.get()
    assert reserved.status == BookingStatus.RESERVED
    # Take the payment from the bookings page.
    client.post(
        f"{M}/bookings/?day={tomorrow():%Y-%m-%d}",
        {"action": "pay", "booking": reserved.pk, "mode": "CASH"},
    )
    with tenant_context(tenant):
        reserved.refresh_from_db()
    assert reserved.status == BookingStatus.CONFIRMED


def test_tampered_ids_never_cause_server_errors(client, mutt, staff) -> None:  # type: ignore[no-untyped-def]
    login(client, staff["owner"])
    client.post(f"{M}/counter/", {"action": "new", "phone": "", "name": "X"})
    assert (
        client.post(
            f"{M}/counter/donate/",
            {"amount": "10", "campaign": "nope", "fund": "' or 1=1", "mode": "CASH"},
        ).status_code
        == 302
    )
    assert (
        client.post(f"{M}/counter/book/", {"seva": "not-a-uuid", "day": "2026-01-01"}).status_code
        == 404
    )
    assert client.get(f"{M}/counter/?seva=garbage").status_code == 404
    assert (
        client.post(
            f"{M}/bookings/", {"action": "cancel", "booking": "x", "reason": "r"}
        ).status_code
        == 302
    )
    assert client.post(f"{M}/calendar/", {"action": "delete", "entry": "zzz"}).status_code == 302
    assert client.post(f"{M}/donations/", {"donation": "zzz", "reason": "r"}).status_code == 302


PAGES = [
    "counter/",
    "bookings/",
    "sevas/",
    "sevas/new/",
    "calendar/",
    "donations/",
    "campaigns/",
    "tax/",
    "reports/",
]
ACCESS = {
    "owner": set(PAGES),
    "manager": set(PAGES) - {"tax/"},
    "operator": {"counter/", "bookings/"},
    "accounts": {"donations/", "tax/", "reports/"},
    "finance": {"counter/", "donations/", "reports/"},
    "auditor": {"donations/", "reports/"},
    "editor": set(),
}


@pytest.mark.parametrize("role", list(ACCESS))
def test_each_role_sees_exactly_its_pages(client, mutt, staff, role) -> None:  # type: ignore[no-untyped-def]
    login(client, staff[role])
    allowed = {p for p in PAGES if client.get(f"{M}/{p}").status_code == 200}
    assert allowed == ACCESS[role]
    overview = client.get(f"{M}/").content.decode()
    for page in PAGES:
        if page.count("/") == 1:  # sidebar links only exist for allowed pages
            assert (f'{M}/{page}"' in overview) is (page in ACCESS[role]), page


def test_other_mutt_staff_cannot_use_this_counter(client, mutt, other) -> None:  # type: ignore[no-untyped-def]
    login(client, other[1])
    assert client.get(f"{M}/counter/").status_code == 403
    assert client.get(f"{M}/reports/collection.csv").status_code == 403


def test_seva_catalogue_form_and_booking_fields(client, mutt, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    login(client, staff["manager"])
    response = client.post(
        f"{M}/sevas/new/",
        {
            "name": "Kanakabhisheka",
            "amount": "1,001.50",
            "kind": "SERVICE",
            "advance_days": "30",
            "cutoff_hours": "0",
            "weekday_list": ["3"],
            "blocked": "Ekadashi, Eclipse",
            "online": "on",
            "at_counter": "on",
            "active": "on",
            "position": "0",
            "follows_calendar": "on",
            "tr_name_kn": "ಕನಕಾಭಿಷೇಕ",
        },
    )
    assert response.status_code == 302
    from apps.sevas.models import Seva, SevaTranslation

    with tenant_context(tenant):
        seva = Seva.objects.get(name="Kanakabhisheka")
        assert SevaTranslation.objects.get(seva=seva, language="kn").name == "ಕನಕಾಭಿಷೇಕ"
    assert (
        seva.amount_paise == 1001_50
        and seva.weekdays == [3]
        and seva.blocked_tags == ["Ekadashi", "Eclipse"]
    )
    client.post(
        f"{M}/sevas/fields/",
        {"action": "add", "label": "Rashi", "kind": "CHOICE", "choices": "Mesha\nVrishabha"},
    )
    assert "Rashi" in client.get(f"{M}/sevas/").content.decode()


def test_accountant_marks_funds_for_80g_on_the_tax_page(client, mutt, staff) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    login(client, staff["accounts"])
    assert client.get(f"{M}/tax/").status_code == 200
    with tenant_context(tenant):
        fund = Fund.objects.get(is_general=True)
    client.post(f"{M}/tax/", {"action": "funds", "eligible": [str(fund.pk)]})
    with tenant_context(tenant):
        fund.refresh_from_db()
    assert fund.eligible_80g


# --- Public pages ---------------------------------------------------------------------------


def test_public_sevas_menu_and_free_online_booking(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    paid = make_seva(tenant, name="Sarva Seva", amount_paise=2500_00)
    free = make_seva(tenant, name="Archana", amount_paise=0)
    home = client.get("/temple-a/").content.decode()
    assert "/temple-a/sevas/" in home and "Sarva Seva" in home and "₹2,500" in home
    listing = client.get("/temple-a/sevas/").content.decode()
    assert "Archana" in listing and "Free" in listing
    assert "Book at the mutt" in client.get(f"/temple-a/sevas/{paid.pk}/").content.decode()
    page = client.get(f"/temple-a/sevas/{free.pk}/").content.decode()
    assert "Book this seva" in page and 'type="radio" name="day"' in page
    response = client.post(
        f"/temple-a/sevas/{free.pk}/",
        {
            "day": tomorrow().isoformat(),
            "name": "Online Devotee",
            "phone": "9123456780",
            "quantity": "1",
        },
    )
    with tenant_context(tenant):
        receipt = Receipt.objects.get()
    assert response.status_code == 302 and response.url == f"/r/{receipt.public_token}/"
    assert "Your seva is booked" in client.get(response.url).content.decode()


def test_public_booking_never_changes_an_existing_devotee(client, mutt, devotee) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    free = make_seva(tenant, name="Archana", amount_paise=0)
    client.post(
        f"/temple-a/sevas/{free.pk}/",
        {"day": tomorrow().isoformat(), "name": "Impostor", "phone": "9876543210", "quantity": "1"},
    )
    with tenant_context(tenant):
        devotee.refresh_from_db()
        booking = SevaBooking.objects.get()
    assert devotee.name == "Ramesh" and booking.devotee_name == "Ramesh"


def test_public_calendar_and_campaign_pages(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    calendar.add_entry(
        actor=owner,
        tenant=tenant,
        on=timezone.localdate() + timedelta(days=3),
        festival_name="Aradhana",
    )
    calendar.add_entry(
        actor=owner,
        tenant=tenant,
        on=timezone.localdate() + timedelta(days=4),
        festival_name="Private",
        show_publicly=False,
    )
    page = client.get("/temple-a/calendar/").content.decode()
    assert "Aradhana" in page and "Private" not in page and "Source: Mutt calendar" in page
    assert "Aradhana" in client.get("/temple-a/").content.decode()  # next important day
    with tenant_context(tenant):
        fund = Fund.objects.create(name="Roof")
        Campaign.objects.create(
            fund=fund,
            title="New roof",
            slug="new-roof",
            target_paise=100_00,
            status=CampaignStatus.ACTIVE,
        )
        Campaign.objects.create(
            fund=fund, title="Secret", slug="secret", status=CampaignStatus.DRAFT
        )
    assert "New roof" in client.get("/temple-a/donate/").content.decode()
    assert client.get("/temple-a/campaigns/new-roof/").status_code == 200
    assert client.get("/temple-a/campaigns/secret/").status_code == 404


def test_unpublished_mutt_service_pages_are_staff_only(client, db) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = make_cms_tenant(
        "hidden-mutt", name="Hidden", owner_email="o@hidden.example.test", publish=False
    )
    for path in ("sevas/", "calendar/", "donate/"):
        assert client.get(f"/hidden-mutt/{path}").status_code == 404
    login(client, owner)
    assert client.get("/hidden-mutt/sevas/").status_code == 200
