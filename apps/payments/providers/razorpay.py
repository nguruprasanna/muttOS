"""Razorpay adapter (the mutt's own Razorpay account).

Checkout is a Razorpay **Payment Link**: the devotee is redirected to Razorpay's own
page, so no Razorpay script runs on our site (our CSP stays strict). Only the signed
webhook or a server-side API fetch ever marks a payment as received; the browser's
return to our site is never proof.

API facts (docs checked 2026-12-01, see docs/payments.md for links):
* Basic auth key_id:key_secret, base https://api.razorpay.com/v1, amounts in paise.
* Webhook: X-Razorpay-Signature = hex HMAC-SHA256(raw body, webhook secret);
  x-razorpay-event-id is unique per event; delivery is at-least-once, any order.
* Refund idempotency: X-Refund-Idempotency header (10+ chars [A-Za-z0-9_-]).
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from django.utils import timezone

from apps.payments.models import Payment, PaymentAttempt, PaymentOrder, Refund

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

BASE = "https://api.razorpay.com/v1"
PAYMENT_STATUS = {
    "captured": "PAYMENT_CAPTURED",
    "refunded": "PAYMENT_CAPTURED",  # was captured; refunds are tracked separately
    "failed": "PAYMENT_FAILED",
    "created": "PAYMENT_PENDING",
    "authorized": "PAYMENT_PENDING",  # links are auto-captured; capture follows
}
REFUND_STATUS = {"processed": "PROCESSED", "failed": "FAILED", "pending": "PENDING"}


class RazorpayProvider(GatewayProvider):
    code = "RAZORPAY"
    label = "Razorpay"
    webhook_headers = ("x-razorpay-signature", "x-razorpay-event-id")

    def _http(self) -> Any:
        return self._client(base_url=BASE, auth=(self.account.key_id, self._secret))

    def create_order(
        self, order: PaymentOrder, attempt: PaymentAttempt, *, return_url: str, notify_url: str
    ) -> Checkout:
        expire = max(order.expires_at, timezone.now() + timedelta(minutes=16))
        body = {
            "amount": order.amount_paise,
            "currency": "INR",
            "accept_partial": False,
            "reference_id": attempt.pk.hex[:40],  # unique per link
            "description": order.description[:2048],
            "customer": {
                k: v
                for k, v in {
                    "name": order.payer_name,
                    "email": order.payer_email,
                    "contact": order.payer_phone,
                }.items()
                if v
            },
            "notify": {"sms": False, "email": False},  # we send our own receipt
            "reminder_enable": False,
            "notes": {"muttos_order": order.reference},
            "expire_by": int(expire.timestamp()),
            "callback_url": return_url,
            "callback_method": "get",
        }
        with self._http() as http:
            data = self._check(http.post("/payment_links", json=body))
        return Checkout(str(data["id"]), str(data["short_url"]))

    def _payment(self, entity: dict[str, Any], link_id: str) -> ProviderPayment:
        return ProviderPayment(
            payment_id=str(entity["id"]),
            provider_order_id=link_id,
            status=PAYMENT_STATUS.get(str(entity.get("status")), "PAYMENT_PENDING"),
            amount_paise=int(entity.get("amount") or 0),
            currency=str(entity.get("currency") or "INR"),
            method=str(entity.get("method") or ""),
            bank_reference=str((entity.get("acquirer_data") or {}).get("rrn") or "")[:40],
            raw_status=str(entity.get("status") or ""),
            gateway_order_id=str(entity.get("order_id") or ""),
        )

    def get_payment(self, payment_id: str) -> ProviderPayment:
        with self._http() as http:
            entity = self._check(http.get(f"/payments/{payment_id}"))
        return self._payment(entity, "")

    def order_payments(self, attempt: PaymentAttempt) -> list[ProviderPayment]:
        with self._http() as http:
            link = self._check(http.get(f"/payment_links/{attempt.provider_order_id}"))
            result = []
            for item in link.get("payments") or []:
                entity = self._check(http.get(f"/payments/{item['payment_id']}"))
                result.append(self._payment(entity, attempt.provider_order_id))
        return result

    def _refund(self, entity: dict[str, Any], our_key: str = "") -> ProviderRefund:
        return ProviderRefund(
            refund_id=str(entity["id"]),
            payment_id=str(entity.get("payment_id") or ""),
            amount_paise=int(entity.get("amount") or 0),
            status=REFUND_STATUS.get(str(entity.get("status")), "PENDING"),
            our_key=our_key or str((entity.get("notes") or {}).get("muttos_refund") or ""),
            reference=str((entity.get("acquirer_data") or {}).get("arn") or "")[:80],
        )

    def refund(self, payment: Payment, refund: Refund) -> ProviderRefund:
        body = {
            "amount": refund.amount_paise,
            "speed": "normal",
            "notes": {"muttos_refund": refund.idempotency_key},
        }
        with self._http() as http:
            entity = self._check(
                http.post(
                    f"/payments/{payment.provider_payment_id}/refund",
                    json=body,
                    headers={"X-Refund-Idempotency": refund.idempotency_key},
                )
            )
        return self._refund(entity, refund.idempotency_key)

    def get_refund(self, payment: Payment, refund: Refund) -> ProviderRefund:
        with self._http() as http:
            entity = self._check(http.get(f"/refunds/{refund.provider_refund_id}"))
        return self._refund(entity, refund.idempotency_key)

    def verify_webhook(self, body: bytes, headers: dict[str, str]) -> bool:
        return same(headers.get("x-razorpay-signature", ""), hmac_hex(self._webhook_secret, body))

    def parse_webhook(self, body: bytes, headers: dict[str, str]) -> WebhookEvent:
        data = json.loads(body)
        event = str(data.get("event") or "")
        payload = data.get("payload") or {}
        event_id = headers.get("x-razorpay-event-id", "")
        if not event_id:
            raise ProviderError("Razorpay event without x-razorpay-event-id")
        link = ((payload.get("payment_link") or {}).get("entity")) or {}
        pay = ((payload.get("payment") or {}).get("entity")) or {}
        ref = ((payload.get("refund") or {}).get("entity")) or {}
        payment = None
        # Only events that name the payment link can be tied to our order; plain
        # payment.* events for link payments are covered by payment_link.paid and by
        # the reconciliation fetch.
        if pay and link:
            payment = self._payment(pay, str(link.get("id") or ""))
        refund = self._refund(ref) if ref else None
        return WebhookEvent(event_id, event, payment, refund)

    def fetch_settlements(self, day: date) -> list[ProviderSettlement]:
        start = timezone.make_aware(datetime.combine(day, time.min))
        end = start + timedelta(days=1)
        with self._http() as http:
            listing = self._check(
                http.get(
                    "/settlements",
                    params={
                        "from": int(start.timestamp()),
                        "to": int(end.timestamp()),
                        "count": 100,
                    },
                )
            )
            recon: list[dict[str, Any]] = []
            skip = 0
            while True:
                page = self._check(
                    http.get(
                        "/settlements/recon/combined",
                        params={
                            "year": day.year,
                            "month": day.month,
                            "day": day.day,
                            "count": 1000,
                            "skip": skip,
                        },
                    )
                )
                items = page.get("items") or []
                recon.extend(items)
                if len(items) < 1000:
                    break
                skip += 1000
        lines: dict[str, list[SettlementLine]] = {}
        for row in recon:
            sid = str(row.get("settlement_id") or "")
            if not sid:
                continue
            lines.setdefault(sid, []).append(
                SettlementLine(
                    payment_id=str(row.get("payment_id") or row.get("entity_id") or ""),
                    kind=str(row.get("type") or "payment"),
                    amount_paise=int(row.get("amount") or 0),
                    fee_paise=int(row.get("fee") or 0),
                    tax_paise=int(row.get("tax") or 0),
                )
            )
        result = []
        for s in listing.get("items") or []:
            sid = str(s["id"])
            result.append(
                ProviderSettlement(
                    settlement_id=sid,
                    utr=str(s.get("utr") or ""),
                    amount_paise=int(s.get("amount") or 0),
                    fees_paise=int(s.get("fees") or 0),
                    tax_paise=int(s.get("tax") or 0),
                    settled_at=datetime.fromtimestamp(int(s.get("created_at") or 0), UTC),
                    lines=lines.get(sid, []),
                )
            )
        return result
