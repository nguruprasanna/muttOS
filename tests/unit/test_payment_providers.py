"""Gateway adapters against recorded API shapes (no network): request bodies,
signature checks and webhook parsing. Live sandbox calls run only when sandbox keys
are provided (see docs/payments.md)."""

import base64
import hashlib
import hmac
import json
import os
import uuid
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest
from django.utils import timezone

from apps.payments.providers.base import ProviderError
from apps.payments.providers.cashfree import CashfreeProvider, rupees, to_paise
from apps.payments.providers.razorpay import RazorpayProvider


def _account(provider: str, mode: str = "TEST", key: str = "rzp_test_k") -> SimpleNamespace:
    return SimpleNamespace(
        pk=uuid.uuid4(), tenant_id=uuid.uuid4(), provider=provider, mode=mode, key_id=key
    )


def _order() -> SimpleNamespace:
    return SimpleNamespace(
        amount_paise=251_00,
        reference="AB12CD34",
        description="Abhisheka × 1 – 02 Dec 2026",
        payer_name="Ravi",
        payer_email="",
        payer_phone="+919845011111",
        expires_at=timezone.now() + timedelta(minutes=30),
    )


def _attempt() -> SimpleNamespace:
    return SimpleNamespace(pk=uuid.uuid4(), provider_order_id="plink_1")


# --- Razorpay ----------------------------------------------------------------------------------


def test_razorpay_creates_a_payment_link_in_paise() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "plink_X", "short_url": "https://rzp.io/i/abc"})

    gw = RazorpayProvider(_account("RAZORPAY"), "secret", "whsec")  # type: ignore[arg-type]
    gw.transport = httpx.MockTransport(handler)
    checkout = gw.create_order(_order(), _attempt(), return_url="https://x/return/", notify_url="")  # type: ignore[arg-type]
    assert checkout.provider_order_id == "plink_X" and checkout.redirect_url.startswith(
        "https://rzp.io/"
    )
    assert seen["url"] == "https://api.razorpay.com/v1/payment_links"
    assert seen["auth"] == "Basic " + base64.b64encode(b"rzp_test_k:secret").decode()
    body = seen["body"]
    assert body["amount"] == 25100 and body["currency"] == "INR" and body["accept_partial"] is False
    assert body["callback_method"] == "get" and body["notes"]["muttos_order"] == "AB12CD34"
    assert body["notify"] == {"sms": False, "email": False}


def test_razorpay_webhook_signature_and_parsing() -> None:
    gw = RazorpayProvider(_account("RAZORPAY"), "secret", "whsec")  # type: ignore[arg-type]
    body = json.dumps(
        {
            "event": "payment_link.paid",
            "payload": {
                "payment_link": {
                    "entity": {"id": "plink_1", "reference_id": "x", "status": "paid"}
                },
                "payment": {
                    "entity": {
                        "id": "pay_1",
                        "amount": 25100,
                        "currency": "INR",
                        "status": "captured",
                        "method": "upi",
                        "order_id": "order_1",
                        "acquirer_data": {"rrn": "103608848276"},
                    }
                },
            },
        }
    ).encode()
    sig = hmac.new(b"whsec", body, hashlib.sha256).hexdigest()
    assert gw.verify_webhook(body, {"x-razorpay-signature": sig})
    assert not gw.verify_webhook(body, {"x-razorpay-signature": "0" * 64})
    assert not gw.verify_webhook(body + b" ", {"x-razorpay-signature": sig})
    event = gw.parse_webhook(body, {"x-razorpay-event-id": "evt_1"})
    assert event.event_id == "evt_1" and event.payment is not None
    p = event.payment
    assert (p.payment_id, p.provider_order_id, p.status, p.amount_paise, p.bank_reference) == (
        "pay_1",
        "plink_1",
        "PAYMENT_CAPTURED",
        25100,
        "103608848276",
    )
    with pytest.raises(ProviderError):
        gw.parse_webhook(body, {})  # no event id: cannot de-duplicate


def test_razorpay_refund_sends_the_idempotency_header() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["key"] = request.headers.get("x-refund-idempotency")
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200, json={"id": "rfnd_1", "payment_id": "pay_1", "amount": 5000, "status": "processed"}
        )

    gw = RazorpayProvider(_account("RAZORPAY"), "secret", "whsec")  # type: ignore[arg-type]
    gw.transport = httpx.MockTransport(handler)
    payment = SimpleNamespace(provider_payment_id="pay_1")
    refund = SimpleNamespace(amount_paise=5000, idempotency_key="key-1234567890")
    result = gw.refund(payment, refund)  # type: ignore[arg-type]
    assert seen["key"] == "key-1234567890" and seen["body"]["amount"] == 5000
    assert result.status == "PROCESSED" and result.refund_id == "rfnd_1"


def test_provider_errors_never_include_the_secret() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"error": {"code": "BAD_REQUEST_ERROR", "description": "Authentication failed"}},
        )

    gw = RazorpayProvider(_account("RAZORPAY"), "super-secret", "whsec")  # type: ignore[arg-type]
    gw.transport = httpx.MockTransport(handler)
    with pytest.raises(ProviderError) as info:
        gw.get_payment("pay_1")
    assert "super-secret" not in str(info.value) and "Authentication failed" in str(info.value)
    assert "super-secret" not in repr(gw)


# --- Cashfree ----------------------------------------------------------------------------------


def test_rupee_conversion_is_exact() -> None:
    assert rupees(25100) == "251.00" and rupees(5) == "0.05" and rupees(100001) == "1000.01"
    assert to_paise("170.00") == 17000 and to_paise(0.1) == 10 and to_paise("1000.01") == 100001


def test_cashfree_link_request_uses_sandbox_headers_and_rupees() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["headers"] = dict(request.headers)
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200, json={"link_id": "mabc", "link_url": "https://payments-test.cashfree.com/links/x"}
        )

    gw = CashfreeProvider(_account("CASHFREE", key="cf-id"), "cf-secret", "")  # type: ignore[arg-type]
    gw.transport = httpx.MockTransport(handler)
    checkout = gw.create_order(
        _order(),
        _attempt(),
        return_url="https://x/return/",  # type: ignore[arg-type]
        notify_url="https://x/webhooks/payments/cashfree/1/",
    )
    assert seen["url"] == "https://sandbox.cashfree.com/pg/links"
    assert (
        seen["headers"]["x-client-id"] == "cf-id"
        and seen["headers"]["x-api-version"] == "2026-01-01"
    )
    assert seen["body"]["link_amount"] == 251.0 and seen["body"]["link_currency"] == "INR"
    assert seen["body"]["link_meta"]["notify_url"].endswith("/cashfree/1/")
    assert checkout.redirect_url.startswith("https://payments-test.cashfree.com/")
    live = CashfreeProvider(_account("CASHFREE", mode="LIVE"), "s", "")  # type: ignore[arg-type]
    assert live.base == "https://api.cashfree.com/pg"


def test_cashfree_webhook_signature_and_link_event() -> None:
    gw = CashfreeProvider(_account("CASHFREE"), "cf-secret", "")  # type: ignore[arg-type]
    body = json.dumps(
        {
            "type": "PAYMENT_LINK_EVENT",
            "version": 1,
            "data": {
                "link_id": "mabc",
                "link_status": "PAID",
                "link_currency": "INR",
                "order": {
                    "order_id": "CFPay_x",
                    "order_amount": "251.00",
                    "transaction_id": 1021206,
                    "transaction_status": "SUCCESS",
                },
            },
        }
    ).encode()
    ts = "1700000000000"
    sig = base64.b64encode(
        hmac.new(b"cf-secret", ts.encode() + body, hashlib.sha256).digest()
    ).decode()
    headers = {"x-webhook-signature": sig, "x-webhook-timestamp": ts}
    assert gw.verify_webhook(body, headers)
    assert not gw.verify_webhook(body, {**headers, "x-webhook-timestamp": "1700000000001"})
    assert not gw.verify_webhook(body, {"x-webhook-signature": sig})
    event = gw.parse_webhook(body, headers)
    p = event.payment
    assert p is not None and (
        p.payment_id,
        p.provider_order_id,
        p.amount_paise,
        p.status,
        p.gateway_order_id,
    ) == ("1021206", "mabc", 25100, "PAYMENT_CAPTURED", "CFPay_x")
    assert event.event_id == hashlib.sha256(body).hexdigest()  # no id header: the body hash


def test_cashfree_refund_uses_our_refund_id() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "refund_id": "key-123",
                "cf_payment_id": 1,
                "refund_amount": 50.5,
                "refund_status": "PENDING",
            },
        )

    gw = CashfreeProvider(_account("CASHFREE"), "s", "")  # type: ignore[arg-type]
    gw.transport = httpx.MockTransport(handler)
    payment = SimpleNamespace(gateway_order_id="CFPay_x", provider_payment_id="1")
    refund = SimpleNamespace(amount_paise=5050, idempotency_key="key-123", reason="Cancelled")
    result = gw.refund(payment, refund)  # type: ignore[arg-type]
    assert seen["url"].endswith("/pg/orders/CFPay_x/refunds")
    assert seen["body"]["refund_id"] == "key-123" and seen["body"]["refund_amount"] == 50.5
    assert result.status == "PENDING" and result.amount_paise == 5050


@pytest.mark.skipif(
    not os.environ.get("RAZORPAY_SANDBOX_KEY_ID"), reason="no Razorpay sandbox keys"
)
def test_razorpay_sandbox_creates_a_real_test_link() -> None:  # pragma: no cover - needs keys
    gw = RazorpayProvider(
        _account("RAZORPAY", key=os.environ["RAZORPAY_SANDBOX_KEY_ID"]),  # type: ignore[arg-type]
        os.environ["RAZORPAY_SANDBOX_KEY_SECRET"],
        "",
    )
    checkout = gw.create_order(
        _order(), _attempt(), return_url="https://example.test/return/", notify_url=""
    )  # type: ignore[arg-type]
    assert checkout.provider_order_id.startswith("plink_")
