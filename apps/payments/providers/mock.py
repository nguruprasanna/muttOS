"""The built-in TEST gateway (``PAYMENTS_MOCK_ENABLED`` only; refused in production).

It behaves like a hosted-checkout gateway: ``create_order`` returns a URL of a test
checkout page on our own site; the page's "Pay" / "Fail" buttons call ``simulate``,
which records the payment here and delivers a SIGNED webhook through the same
pipeline a real provider uses. Tests post the same webhooks again, late or out of
order, to prove processing is idempotent.
"""

from __future__ import annotations

import json
import secrets
from datetime import date, datetime, time
from typing import Any

from django.utils import timezone

from apps.payments.models import MockGatewayRecord, Payment, PaymentAttempt, PaymentOrder, Refund

from .base import (
    Checkout,
    GatewayProvider,
    ProviderError,
    ProviderPayment,
    ProviderRefund,
    ProviderSettlement,
    SettlementLine,
    WebhookEvent,
    hmac_hex,
    same,
)

SIGNATURE_HEADER = "x-mock-signature"
STATUS = {"captured": "PAYMENT_CAPTURED", "failed": "PAYMENT_FAILED", "created": "PAYMENT_PENDING"}
REFUND_STATUS = {"processed": "PROCESSED", "pending": "PENDING", "failed": "FAILED"}


def _id(prefix: str) -> str:
    return f"{prefix}_mock_{secrets.token_hex(7)}"


class MockProvider(GatewayProvider):
    code = "MOCK"
    label = "Test gateway"
    webhook_headers = (SIGNATURE_HEADER,)

    def _put(self, kind: str, key: str, data: dict[str, Any]) -> None:
        MockGatewayRecord.objects.update_or_create(
            kind=kind, key=key, defaults={"account_id": self.account.pk, "data": data}
        )

    def _get(self, kind: str, key: str) -> dict[str, Any]:
        row = MockGatewayRecord.objects.filter(
            kind=kind, key=key, account_id=self.account.pk
        ).first()
        if row is None:
            raise ProviderError(f"Test gateway: no {kind} {key}")
        return dict(row.data)

    # --- Interface ------------------------------------------------------------------------

    def create_order(
        self, order: PaymentOrder, attempt: PaymentAttempt, *, return_url: str, notify_url: str
    ) -> Checkout:
        order_id = _id("order")
        self._put(
            "order",
            order_id,
            {"amount": order.amount_paise, "currency": "INR", "receipt": order.reference},
        )
        return Checkout(order_id, return_url.replace("/return/", f"/test-checkout/{attempt.pk}/"))

    def _payment(self, data: dict[str, Any]) -> ProviderPayment:
        return ProviderPayment(
            payment_id=data["id"],
            provider_order_id=data["order_id"],
            status=STATUS[data["status"]],
            amount_paise=int(data["amount"]),
            currency=data.get("currency", "INR"),
            method=data.get("method", "upi"),
            bank_reference=data.get("rrn", ""),
            raw_status=data["status"],
            our_reference=data.get("receipt", ""),
        )

    def get_payment(self, payment_id: str) -> ProviderPayment:
        return self._payment(self._get("payment", payment_id))

    def order_payments(self, attempt: PaymentAttempt) -> list[ProviderPayment]:
        rows = MockGatewayRecord.objects.filter(kind="payment", account_id=self.account.pk)
        return [
            self._payment(r.data)
            for r in rows
            if r.data.get("order_id") == attempt.provider_order_id
        ]

    def refund(self, payment: Payment, refund: Refund) -> ProviderRefund:
        existing = MockGatewayRecord.objects.filter(
            kind="refund", account_id=self.account.pk, data__our_key=refund.idempotency_key
        ).first()
        if existing is not None:  # same key → same refund (like a real idempotent API)
            data = existing.data
        else:
            data = {
                "id": _id("rfnd"),
                "payment_id": payment.provider_payment_id,
                "amount": refund.amount_paise,
                "status": "processed",
                "our_key": refund.idempotency_key,
            }
            self._put("refund", data["id"], data)
        return self._refund(data)

    def _refund(self, data: dict[str, Any]) -> ProviderRefund:
        return ProviderRefund(
            refund_id=data["id"],
            payment_id=data["payment_id"],
            amount_paise=int(data["amount"]),
            status=REFUND_STATUS[data["status"]],
            our_key=data.get("our_key", ""),
        )

    def get_refund(self, payment: Payment, refund: Refund) -> ProviderRefund:
        return self._refund(self._get("refund", refund.provider_refund_id))

    def verify_webhook(self, body: bytes, headers: dict[str, str]) -> bool:
        return same(headers.get(SIGNATURE_HEADER, ""), hmac_hex(self._webhook_secret, body))

    def parse_webhook(self, body: bytes, headers: dict[str, str]) -> WebhookEvent:
        data = json.loads(body)
        event = data["event"]
        payment = self._payment(data["payment"]) if "payment" in data else None
        refund = self._refund(data["refund"]) if "refund" in data else None
        return WebhookEvent(data["id"], event, payment, refund)

    def fetch_settlements(self, day: date) -> list[ProviderSettlement]:
        result = []
        for row in MockGatewayRecord.objects.filter(kind="settlement", account_id=self.account.pk):
            data = row.data
            if data["day"] != day.isoformat():
                continue
            result.append(
                ProviderSettlement(
                    settlement_id=data["id"],
                    utr=data["utr"],
                    amount_paise=data["amount"],
                    fees_paise=data["fees"],
                    tax_paise=data["tax"],
                    settled_at=timezone.make_aware(datetime.combine(day, time(11, 0))),
                    lines=[SettlementLine(**line) for line in data["lines"]],
                )
            )
        return result

    # --- Test controls (the test checkout page and tests) ---------------------------------

    def sign(self, body: bytes) -> dict[str, str]:
        return {SIGNATURE_HEADER: hmac_hex(self._webhook_secret, body)}

    def simulate(
        self, attempt: PaymentAttempt, *, outcome: str, amount_paise: int | None = None
    ) -> bytes:
        """Record a payment for ``attempt`` and return the signed webhook body that a
        gateway would send. ``outcome`` is "captured" or "failed"."""
        order = self._get("order", attempt.provider_order_id)
        payment = {
            "id": _id("pay"),
            "order_id": attempt.provider_order_id,
            "amount": amount_paise if amount_paise is not None else order["amount"],
            "currency": "INR",
            "status": outcome,
            "method": "upi",
            "rrn": f"{secrets.randbelow(10**12):012d}",
            "receipt": order["receipt"],
        }
        self._put("payment", payment["id"], payment)
        return self.event_body(f"payment.{outcome}", payment=payment)

    def event_body(self, event: str, **objects: dict[str, Any]) -> bytes:
        return json.dumps({"id": _id("evt"), "event": event, **objects}).encode()

    def settle(
        self, day: date, payment_ids: list[str], *, fee_paise: int = 0, short_by: int = 0
    ) -> str:
        """Pay out the given payments on ``day`` (``short_by`` makes the total wrong)."""
        lines = []
        for pid in payment_ids:
            pay = self._get("payment", pid)
            lines.append(
                {
                    "payment_id": pid,
                    "kind": "payment",
                    "amount_paise": pay["amount"],
                    "fee_paise": fee_paise,
                    "tax_paise": 0,
                }
            )
        gross = sum(line["amount_paise"] for line in lines)
        fees = fee_paise * len(lines)
        data = {
            "id": _id("setl"),
            "day": day.isoformat(),
            "utr": f"MOCKUTR{secrets.randbelow(10**8):08d}",
            "amount": gross - fees - short_by,
            "fees": fees,
            "tax": 0,
            "lines": lines,
        }
        self._put("settlement", data["id"], data)
        return str(data["id"])
