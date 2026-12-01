"""Cashfree Payments adapter (the mutt's own Cashfree PG account).

Checkout is a Cashfree **Payment Link** (redirect to Cashfree's page; Cashfree's
Orders checkout needs their JS SDK on our page, which our CSP does not allow).

API facts (docs checked 2026-12-01, see docs/payments.md):
* Headers x-client-id / x-client-secret / x-api-version; sandbox
  https://sandbox.cashfree.com/pg, live https://api.cashfree.com/pg.
* Amounts are RUPEES with two decimals: converted exactly, never via float.
* Webhook: x-webhook-signature = base64(HMAC-SHA256(timestamp + raw body,
  client secret)); x-idempotency-key identifies a delivery when present.
* Refunds are created against the order id behind the link (CFPay_…) with OUR
  refund_id, which makes them idempotent.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.payments.models import AccountMode, Payment, PaymentAttempt, PaymentOrder, Refund

from .base import (
    Checkout,
    GatewayProvider,
    ProviderError,
    ProviderPayment,
    ProviderRefund,
    ProviderSettlement,
    SettlementLine,
    WebhookEvent,
    same,
)

API_VERSION = "2026-01-01"
PAYMENT_STATUS = {
    "SUCCESS": "PAYMENT_CAPTURED",
    "FAILED": "PAYMENT_FAILED",
    "USER_DROPPED": "PAYMENT_FAILED",
    "CANCELLED": "PAYMENT_FAILED",
    "VOID": "PAYMENT_FAILED",
}
REFUND_STATUS = {"SUCCESS": "PROCESSED", "CANCELLED": "FAILED", "REJECTED": "FAILED"}


def rupees(paise: int) -> str:
    return f"{paise // 100}.{paise % 100:02d}"


def to_paise(value: Any) -> int:
    return int((Decimal(str(value or 0)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


class CashfreeProvider(GatewayProvider):
    code = "CASHFREE"
    label = "Cashfree"
    webhook_headers = (
        "x-webhook-signature",
        "x-webhook-timestamp",
        "x-webhook-version",
        "x-idempotency-key",
    )

    @property
    def base(self) -> str:
        if self.account.mode == AccountMode.LIVE:
            return "https://api.cashfree.com/pg"
        return "https://sandbox.cashfree.com/pg"

    def _http(self) -> Any:
        return self._client(
            base_url=self.base,
            headers={
                "x-client-id": self.account.key_id,
                "x-client-secret": self._secret,
                "x-api-version": API_VERSION,
            },
        )

    def create_order(
        self, order: PaymentOrder, attempt: PaymentAttempt, *, return_url: str, notify_url: str
    ) -> Checkout:
        link_id = f"m{attempt.pk.hex[:40]}"
        body: dict[str, Any] = {
            "link_id": link_id,
            "link_amount": float(Decimal(rupees(order.amount_paise))),
            "link_currency": "INR",
            "link_purpose": order.description[:500],
            "customer_details": {
                k: v
                for k, v in {
                    "customer_phone": order.payer_phone,
                    "customer_email": order.payer_email,
                    "customer_name": order.payer_name,
                }.items()
                if v
            },
            "link_partial_payments": False,
            "link_notify": {"send_sms": False, "send_email": False},
            "link_notes": {"muttos_order": order.reference},
            "link_expiry_time": order.expires_at.isoformat(timespec="seconds"),
            "link_meta": {"return_url": return_url[:250], "notify_url": notify_url},
        }
        if not order.payer_phone:
            raise ProviderError("Cashfree needs the devotee's mobile number.")
        with self._http() as http:
            data = self._check(
                http.post("/links", json=body, headers={"x-idempotency-key": str(attempt.pk)})
            )
        return Checkout(str(data.get("link_id") or link_id), str(data["link_url"]))

    def _payment(self, row: dict[str, Any], link_id: str, order_id: str) -> ProviderPayment:
        status = str(row.get("payment_status") or "")
        return ProviderPayment(
            payment_id=str(row["cf_payment_id"]),
            provider_order_id=link_id,
            status=PAYMENT_STATUS.get(status, "PAYMENT_PENDING"),
            amount_paise=to_paise(row.get("payment_amount")),
            currency=str(row.get("payment_currency") or "INR"),
            method=str(row.get("payment_group") or ""),
            bank_reference=str(row.get("bank_reference") or "")[:40],
            raw_status=status,
            gateway_order_id=order_id,
        )

    def get_payment(self, payment_id: str) -> ProviderPayment:
        raise ProviderError("Cashfree payments are fetched through their order")

    def order_payments(self, attempt: PaymentAttempt) -> list[ProviderPayment]:
        link_id = attempt.provider_order_id
        result = []
        with self._http() as http:
            orders = self._check(http.get(f"/links/{link_id}/orders", params={"status": "ALL"}))
            for o in orders or []:
                order_id = str(o.get("order_id") or "")
                if not order_id:
                    continue
                for row in self._check(http.get(f"/orders/{order_id}/payments")) or []:
                    result.append(self._payment(row, link_id, order_id))
        return result

    def _refund(self, row: dict[str, Any]) -> ProviderRefund:
        return ProviderRefund(
            refund_id=str(row.get("refund_id") or ""),
            payment_id=str(row.get("cf_payment_id") or ""),
            amount_paise=to_paise(row.get("refund_amount")),
            status=REFUND_STATUS.get(str(row.get("refund_status") or ""), "PENDING"),
            our_key=str(row.get("refund_id") or ""),
            reference=str(row.get("refund_arn") or "")[:80],
        )

    def refund(self, payment: Payment, refund: Refund) -> ProviderRefund:
        if not payment.gateway_order_id:
            raise ProviderError("This Cashfree payment has no order id to refund against.")
        body = {
            "refund_amount": float(Decimal(rupees(refund.amount_paise))),
            "refund_id": refund.idempotency_key[:40],  # ours: retries return the same refund
            "refund_note": refund.reason[:100] if len(refund.reason) >= 3 else "Refund",
            "refund_speed": "STANDARD",
        }
        with self._http() as http:
            row = self._check(
                http.post(
                    f"/orders/{payment.gateway_order_id}/refunds",
                    json=body,
                    headers={"x-idempotency-key": refund.idempotency_key},
                )
            )
        return self._refund(row)

    def get_refund(self, payment: Payment, refund: Refund) -> ProviderRefund:
        with self._http() as http:
            row = self._check(
                http.get(
                    f"/orders/{payment.gateway_order_id}/refunds/{refund.idempotency_key[:40]}"
                )
            )
        return self._refund(row)

    def verify_webhook(self, body: bytes, headers: dict[str, str]) -> bool:
        timestamp = headers.get("x-webhook-timestamp", "")
        if not timestamp or not self._secret:
            return False
        digest = hmac.new(self._secret.encode(), timestamp.encode() + body, hashlib.sha256).digest()
        return same(headers.get("x-webhook-signature", ""), base64.b64encode(digest).decode())

    def parse_webhook(self, body: bytes, headers: dict[str, str]) -> WebhookEvent:
        data = json.loads(body)
        event = str(data.get("type") or "")
        inner = data.get("data") or {}
        event_id = headers.get("x-idempotency-key") or hashlib.sha256(body).hexdigest()
        payment = None
        refund = None
        if event == "PAYMENT_LINK_EVENT":
            o = inner.get("order") or {}
            if o.get("transaction_id") and inner.get("link_status") in ("PAID", "PARTIALLY_PAID"):
                status = str(o.get("transaction_status") or "")
                payment = ProviderPayment(
                    payment_id=str(o["transaction_id"]),
                    provider_order_id=str(inner.get("link_id") or ""),
                    status=PAYMENT_STATUS.get(status, "PAYMENT_PENDING"),
                    amount_paise=to_paise(o.get("order_amount")),
                    currency=str(inner.get("link_currency") or "INR"),
                    raw_status=status,
                    gateway_order_id=str(o.get("order_id") or ""),
                )
        elif event in ("REFUND_STATUS_WEBHOOK", "AUTO_REFUND_STATUS_WEBHOOK"):
            refund = self._refund(inner.get("refund") or {})
        return WebhookEvent(str(event_id)[:120], event, payment, refund)

    def fetch_settlements(self, day: date) -> list[ProviderSettlement]:
        start = f"{day.isoformat()}T00:00:00Z"
        end = f"{day.isoformat()}T23:59:59Z"
        with self._http() as http:
            listing = self._check(
                http.post(
                    "/settlements",
                    json={
                        "pagination": {"limit": 1000},
                        "filters": {"start_date": start, "end_date": end},
                    },
                )
            )
            recon = self._check(
                http.post(
                    "/settlement/recon",
                    json={
                        "pagination": {"limit": 1000},
                        "filters": {
                            "start_date_processed_on": start,
                            "end_date_processed_on": end,
                        },
                    },
                )
            )
        lines: dict[str, list[SettlementLine]] = {}
        for row in recon.get("data") or []:
            ev = row.get("event_details") or {}
            pay = row.get("payment_details") or {}
            setl = row.get("settlement_details") or {}
            sid = str(setl.get("cf_settlement_id") or "")
            if not sid:
                continue
            lines.setdefault(sid, []).append(
                SettlementLine(
                    payment_id=str(pay.get("cf_payment_id") or ""),
                    kind=str(ev.get("event_type") or "PAYMENT").lower(),
                    amount_paise=to_paise(ev.get("event_amount")),
                    fee_paise=to_paise(ev.get("event_service_charge")),
                    tax_paise=to_paise(ev.get("event_service_tax")),
                )
            )
        result = []
        for s in listing.get("data") or []:
            sid = str(s.get("cf_settlement_id") or "")
            when = parse_datetime(
                str(s.get("settlement_processed_on") or "")
            ) or timezone.make_aware(datetime.combine(day, time(12, 0)))
            result.append(
                ProviderSettlement(
                    settlement_id=sid,
                    utr=str(s.get("settlement_utr") or ""),
                    amount_paise=to_paise(s.get("amount_settled")),
                    fees_paise=to_paise(s.get("pg_service_charge"))
                    + to_paise(s.get("settlement_charge")),
                    tax_paise=to_paise(s.get("pg_service_tax")) + to_paise(s.get("settlement_tax")),
                    settled_at=when if timezone.is_aware(when) else timezone.make_aware(when),
                    lines=lines.get(sid, []),
                )
            )
        return result
