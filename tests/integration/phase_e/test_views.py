"""Phase E screens: the devotee's pay page, gateway redirect and return, the webhook
endpoint, the donate form and the accounts team's Payments pages."""

import json

import pytest
from django.utils import timezone

from apps.payments import services
from apps.payments.models import OrderStatus, PaymentAttempt, PaymentOrder, Provider
from apps.receipts.models import Receipt
from apps.sevas.models import BookingStatus, SevaBooking
from apps.tenants.context import tenant_context
from tests.factories import login

from .conftest import UTR, checkout, gateway, make_seva, tomorrow, web_booking

pytestmark = pytest.mark.django_db
M = "/temple-a/manage"


def _publish(tenant):  # type: ignore[no-untyped-def]
    assert tenant.is_public  # make_cms_tenant publishes the mutt


def test_booking_a_paid_seva_leads_to_the_pay_page_and_upi_claim(client, mutt, upi) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    _publish(tenant)
    seva = make_seva(tenant, name="Kumkumarchane", amount_paise=251_00)
    page = client.get(f"/temple-a/sevas/{seva.pk}/").content.decode()
    assert "Book and pay" in page
    response = client.post(
        f"/temple-a/sevas/{seva.pk}/",
        {"day": tomorrow().isoformat(), "name": "Ravi", "phone": "9845011111", "quantity": "1"},
    )
    with tenant_context(tenant):
        order = PaymentOrder.objects.get()
    assert response.status_code == 302 and response.url.endswith(f"/pay/{order.public_token}/")
    pay = client.get(f"/temple-a/pay/{order.public_token}/")
    html = pay.content.decode()
    assert "₹251" in html and order.reference in html and "templea@okbank" in html
    assert "UPI transaction ID" in html and "upi://pay?pa=templea@okbank" in html
    assert pay["Cache-Control"].startswith("private")
    assert "https://rzp.io" in pay["Content-Security-Policy"]  # gateway form posts allowed
    client.post(f"/temple-a/pay/{order.public_token}/", {"utr": UTR})
    html = client.get(f"/temple-a/pay/{order.public_token}/").content.decode()
    assert "we are checking" in html


def test_amount_qr_only_when_the_mutt_allows_it(client, mutt, staff, upi) -> None:  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    _publish(tenant)
    devotee = __import__("apps.devotees.services", fromlist=["x"]).find_or_create(
        tenant=tenant, name="R", phone="9845000000"
    )
    _booking, order = web_booking(tenant, make_seva(tenant), devotee)
    assert client.get(f"/temple-a/pay/{order.public_token}/qr.svg").status_code == 404
    services.save_upi(
        actor=owner,
        tenant=tenant,
        enabled=True,
        upi_id="templea@okbank",
        payee_name="Temple A",
        qr_with_amount=True,
    )
    svg = client.get(f"/temple-a/pay/{order.public_token}/qr.svg")
    assert svg.status_code == 200 and svg["Content-Type"] == "image/svg+xml"
    assert b"<svg" in svg.content


def test_gateway_flow_through_the_test_checkout(client, mutt, devotee, mock_gw) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    _publish(tenant)
    booking, order = web_booking(tenant, make_seva(tenant), devotee)
    base = f"/temple-a/pay/{order.public_token}/"
    assert "Pay with Test gateway" in client.get(base).content.decode()
    response = client.post(f"{base}gateway/MOCK/")
    assert response.status_code == 302 and "/test-checkout/" in response.url
    # A forged "return" proves nothing: the order is still unpaid.
    client.get(f"{base}return/?status=paid&razorpay_payment_link_status=paid")
    with tenant_context(tenant):
        assert PaymentOrder.objects.get().status == OrderStatus.PENDING
    back = client.post(response.url, {"outcome": "pay"})
    assert back.url.endswith(f"{base}return/")
    html = client.get(client.get(back.url).url).content.decode()
    with tenant_context(tenant):
        booking.refresh_from_db()
        receipt = Receipt.objects.get(booking=booking)
    assert booking.status == BookingStatus.CONFIRMED
    assert "Received with thanks" in html and str(receipt.public_token) in html


def test_test_checkout_is_off_when_the_mock_is_disabled(
    client, mutt, devotee, mock_gw, settings
) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    _publish(tenant)
    _booking, order = web_booking(tenant, make_seva(tenant), devotee)
    attempt = checkout(tenant, order)
    settings.PAYMENTS_MOCK_ENABLED = False
    url = f"/temple-a/pay/{order.public_token}/test-checkout/{attempt.pk}/"
    assert client.post(url, {"outcome": "pay"}).status_code == 404


def test_webhook_endpoint(client, mutt, devotee, mock_gw) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    booking, order = web_booking(tenant, make_seva(tenant), devotee)
    attempt = checkout(tenant, order)
    gw = gateway(mock_gw)
    body = gw.simulate(attempt, outcome="captured")
    url = f"/webhooks/payments/mock/{mock_gw.pk}/"
    bad = client.post(url, body, content_type="application/json", HTTP_X_MOCK_SIGNATURE="nope")
    assert bad.status_code == 401
    sig = gw.sign(body)["x-mock-signature"]
    ok = client.post(url, body, content_type="application/json", HTTP_X_MOCK_SIGNATURE=sig)
    assert ok.status_code == 200
    assert (
        client.post(
            url, body, content_type="application/json", HTTP_X_MOCK_SIGNATURE=sig
        ).status_code
        == 200
    )
    with tenant_context(tenant):
        booking.refresh_from_db()
    assert booking.status == BookingStatus.CONFIRMED
    import uuid

    assert (
        client.post(
            f"/webhooks/payments/mock/{uuid.uuid4()}/", b"{}", content_type="application/json"
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/webhooks/payments/paypal/{mock_gw.pk}/", b"{}", content_type="application/json"
        ).status_code
        == 404
    )
    assert client.get(url).status_code == 405


def test_webhook_for_one_mutt_cannot_touch_another_mutts_order(
    client, mutt, other, devotee, mock_gw
) -> None:  # type: ignore[no-untyped-def]
    """Mutt B's (signed) gateway account reports a payment naming mutt A's gateway
    order: it is not found in B, so nothing in A changes."""
    from apps.payments.models import ReconciliationException

    tenant, _ = mutt
    other_tenant, other_owner = other
    b_account = services.save_gateway(
        actor=other_owner,
        tenant=other_tenant,
        provider=Provider.MOCK,
        enabled=True,
        mode="TEST",
        key_id="",
    )
    booking, order = web_booking(tenant, make_seva(tenant), devotee)
    attempt = checkout(tenant, order)
    body = gateway(mock_gw).simulate(attempt, outcome="captured")
    payload = json.loads(body)
    forged = gateway(b_account).event_body("payment.captured", payment=payload["payment"])
    sig = gateway(b_account).sign(forged)["x-mock-signature"]
    client.post(
        f"/webhooks/payments/mock/{b_account.pk}/",
        forged,
        content_type="application/json",
        HTTP_X_MOCK_SIGNATURE=sig,
    )
    with tenant_context(tenant):
        booking.refresh_from_db()
        assert not ReconciliationException.objects.exists()
    assert booking.status == BookingStatus.RESERVED
    with tenant_context(other_tenant):
        assert ReconciliationException.objects.filter(kind="MISSING_INTERNAL").count() == 1


def test_online_donation_form(client, mutt, upi) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    _publish(tenant)
    from apps.campaigns.services import general_fund

    fund = general_fund(tenant)
    page = client.get("/temple-a/donate/").content.decode()
    assert "Continue to payment" in page and "not a foreign contribution" in page
    data = {
        "key": "abcdefghijklmnop",
        "purpose": f"fund:{fund.pk}",
        "preset": "1001",
        "name": "Sita",
        "phone": "9876501234",
    }
    refused = client.post("/temple-a/donate/", data)  # no Indian-source declaration
    assert refused.status_code == 200
    response = client.post("/temple-a/donate/", {**data, "indian_source": "on"})
    with tenant_context(tenant):
        order = PaymentOrder.objects.get()
    assert response.status_code == 302 and order.amount_paise == 1001_00
    assert order.intent["fund"] == str(fund.pk)


def test_donate_page_without_payment_methods_keeps_the_counter_message(client, mutt) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    _publish(tenant)
    page = client.get("/temple-a/donate/").content.decode()
    assert "Online giving is not available yet" in page and "Continue to payment" not in page


@pytest.mark.parametrize(
    ("who", "status"),
    [
        ("finance", 200),
        ("accounts", 200),
        ("auditor", 200),
        ("owner", 200),
        ("operator", 403),
        ("editor", 403),
    ],
)
def test_payments_pages_by_role(client, mutt, staff, who, status) -> None:  # type: ignore[no-untyped-def]
    login(client, staff[who])
    for page in ("", "bank/", "all/", "exceptions/"):
        assert client.get(f"{M}/payments/{page}").status_code == status


@pytest.mark.parametrize(
    ("who", "status"), [("owner", 200), ("accounts", 200), ("manager", 403), ("finance", 403)]
)
def test_settings_page_by_role(client, mutt, staff, who, status) -> None:  # type: ignore[no-untyped-def]
    login(client, staff[who])
    assert client.get(f"{M}/payments/settings/").status_code == status


def test_settings_save_needs_a_fresh_sign_in(client, mutt, staff) -> None:  # type: ignore[no-untyped-def]
    login(client, staff["owner"], recent=False)
    response = client.post(
        f"{M}/payments/settings/", {"which": "upi", "upi-enabled": "on", "upi-upi_id": "x@okbank"}
    )
    assert response.status_code == 302 and "login" in response.url
    login(client, staff["owner"])
    client.post(
        f"{M}/payments/settings/",
        {
            "which": "upi",
            "upi-enabled": "on",
            "upi-upi_id": "templea@okbank",
            "upi-payee_name": "A",
        },
    )
    assert services.online_payment_ready(mutt[0])


def test_accounts_verify_from_the_console(client, mutt, staff, devotee, upi) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    booking, order = web_booking(tenant, make_seva(tenant), devotee)
    attempt = services.claim_upi(tenant=tenant, order_id=order.pk, utr=UTR)
    login(client, staff["finance"])
    page = client.get(f"{M}/payments/").content.decode()
    assert UTR in page and order.reference in page
    client.post(f"{M}/payments/", {"action": "verify", "attempt": attempt.pk})
    with tenant_context(tenant):
        booking.refresh_from_db()
        assert PaymentAttempt.objects.get().status == "VERIFIED"
    assert booking.status == BookingStatus.CONFIRMED
    # The counter operator sees nothing of this.
    login(client, staff["operator"])
    assert (
        client.post(f"{M}/payments/", {"action": "verify", "attempt": attempt.pk}).status_code
        == 403
    )


def test_refund_from_the_payment_page(client, mutt, staff, devotee, mock_gw) -> None:  # type: ignore[no-untyped-def]
    from apps.payments.models import Payment
    from apps.sevas.services import cancel

    from .conftest import deliver

    tenant, _ = mutt
    booking, order = web_booking(tenant, make_seva(tenant), devotee)
    deliver(mock_gw, gateway(mock_gw).simulate(checkout(tenant, order), outcome="captured"))
    cancel(actor=staff["owner"], tenant=tenant, booking_id=booking.pk, reason="Unwell")
    with tenant_context(tenant):
        payment = Payment.objects.get()
    login(client, staff["accounts"])
    assert "Refunds due" in client.get(f"{M}/payments/all/").content.decode()
    page = client.get(f"{M}/payments/{payment.pk}/").content.decode()
    assert "Refund through Test gateway" in page
    data = {"amount": "100", "reason": "Unwell", "key": "same-key-123456"}
    client.post(f"{M}/payments/{payment.pk}/", data)
    client.post(f"{M}/payments/{payment.pk}/", data)  # double submit
    with tenant_context(tenant):
        payment.refresh_from_db()
        assert payment.refunds.count() == 1
    assert payment.refunded_paise == 100_00


def test_bank_page_import(client, mutt, staff) -> None:  # type: ignore[no-untyped-def]
    from django.core.files.uploadedfile import SimpleUploadedFile

    login(client, staff["finance"])
    csv = f"Date,Narration,Credit\n{timezone.localdate():%d/%m/%Y},UPI/123412341234/x,500\n"
    response = client.post(
        f"{M}/payments/bank/",
        {"action": "import", "statement": SimpleUploadedFile("s.csv", csv.encode())},
    )
    assert response.status_code == 302
    page = client.get(f"{M}/payments/bank/").content.decode()
    assert "123412341234" in page and "₹500" in page


def test_overview_sidebar_shows_payments_to_accounts_only(client, mutt, staff) -> None:  # type: ignore[no-untyped-def]
    login(client, staff["finance"])
    assert f"{M}/payments/" in client.get(f"{M}/").content.decode()
    login(client, staff["operator"])
    assert f"{M}/payments/" not in client.get(f"{M}/").content.decode()


def test_expired_booking_page_says_so(client, mutt, devotee, upi) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    _publish(tenant)
    booking, order = web_booking(tenant, make_seva(tenant), devotee)
    with tenant_context(tenant):
        SevaBooking.objects.filter(pk=booking.pk).update(hold_expires_at=timezone.now())
    services.expire_holds(tenant)
    html = client.get(f"/temple-a/pay/{order.public_token}/").content.decode()
    assert "cannot be paid now" in html and "I have paid" not in html


def test_counter_does_not_offer_online_payment_as_a_cash_mode(client, mutt, staff, devotee) -> None:  # type: ignore[no-untyped-def]
    tenant, _ = mutt
    seva = make_seva(tenant)
    login(client, staff["operator"])
    client.post(f"{M}/counter/", {"action": "find", "phone": devotee.phone})
    page = client.get(f"{M}/counter/?seva={seva.pk}").content.decode()
    assert 'value="CASH"' in page and 'value="ONLINE"' not in page
