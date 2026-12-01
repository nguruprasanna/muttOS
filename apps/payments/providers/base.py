"""The gateway interface (blueprint: create_order, get_payment, refund, get_refund,
verify_webhook, fetch_settlements; ``reconcile`` is provider-neutral and lives in
``apps.payments.reconciliation``).

Adapters translate a provider's API into these small value objects and NOTHING else:
they never touch the database. Secrets are passed in already decrypted and must never
be logged or put in exception messages.
"""

from __future__ import annotations

import hashlib
import hmac
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

import httpx
from django.conf import settings

if TYPE_CHECKING:
    from apps.payments.models import Payment, PaymentAccount, PaymentAttempt, PaymentOrder, Refund


class ProviderError(Exception):
    """The provider refused or could not be reached. Message is safe to show staff."""


@dataclass(frozen=True)
class Checkout:
    provider_order_id: str
    redirect_url: str


@dataclass(frozen=True)
class ProviderPayment:
    payment_id: str
    provider_order_id: str
    status: str  # a PaymentStatus value
    amount_paise: int
    currency: str = "INR"
    method: str = ""
    bank_reference: str = ""
    raw_status: str = ""
    our_reference: str = ""  # our PaymentOrder reference echoed back, when available
    gateway_order_id: str = ""


@dataclass(frozen=True)
class ProviderRefund:
    refund_id: str
    payment_id: str
    amount_paise: int
    status: str  # a RefundStatus value
    our_key: str = ""
    reference: str = ""


@dataclass(frozen=True)
class WebhookEvent:
    event_id: str
    event_type: str
    payment: ProviderPayment | None = None
    refund: ProviderRefund | None = None


@dataclass(frozen=True)
class SettlementLine:
    payment_id: str
    kind: str  # payment / refund / adjustment
    amount_paise: int
    fee_paise: int = 0
    tax_paise: int = 0


@dataclass(frozen=True)
class ProviderSettlement:
    settlement_id: str
    utr: str
    amount_paise: int
    fees_paise: int
    tax_paise: int
    settled_at: datetime
    lines: list[SettlementLine] = field(default_factory=list)


def hmac_hex(secret: str, message: bytes) -> str:
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def same(a: str, b: str) -> bool:
    return bool(a) and bool(b) and hmac.compare_digest(a.encode(), b.encode())


class GatewayProvider(ABC):
    code: str = ""
    label: str = ""

    def __init__(self, account: PaymentAccount, secret: str, webhook_secret: str) -> None:
        self.account = account
        self._secret = secret
        self._webhook_secret = webhook_secret

    def __repr__(self) -> str:  # never show secrets in tracebacks / logs
        return f"<{type(self).__name__} account={self.account.pk}>"

    # --- HTTP ---------------------------------------------------------------------------

    transport: httpx.BaseTransport | None = None  # tests inject httpx.MockTransport

    def _client(self, **kwargs: Any) -> httpx.Client:
        return httpx.Client(
            timeout=settings.PAYMENT_HTTP_TIMEOUT, transport=self.transport, **kwargs
        )

    def _check(self, response: httpx.Response) -> Any:
        if response.status_code >= 400:
            # Provider error bodies can echo request data; keep only a short description.
            try:
                body = response.json()
            except ValueError:
                body = {}
            detail = ""
            if isinstance(body, dict):
                err = body.get("error")
                if isinstance(err, dict):
                    detail = str(err.get("description") or err.get("code") or "")
                detail = detail or str(body.get("message") or "")
            suffix = f": {detail[:150]}" if detail else ""
            raise ProviderError(f"{self.label} said no ({response.status_code}){suffix}")
        return response.json()

    # --- Interface ------------------------------------------------------------------------

    @abstractmethod
    def create_order(
        self,
        order: PaymentOrder,
        attempt: PaymentAttempt,
        *,
        return_url: str,
        notify_url: str,
    ) -> Checkout: ...

    @abstractmethod
    def get_payment(self, payment_id: str) -> ProviderPayment: ...

    @abstractmethod
    def order_payments(self, attempt: PaymentAttempt) -> list[ProviderPayment]: ...

    @abstractmethod
    def refund(self, payment: Payment, refund: Refund) -> ProviderRefund: ...

    @abstractmethod
    def get_refund(self, payment: Payment, refund: Refund) -> ProviderRefund: ...

    @abstractmethod
    def verify_webhook(self, body: bytes, headers: dict[str, str]) -> bool: ...

    @abstractmethod
    def parse_webhook(self, body: bytes, headers: dict[str, str]) -> WebhookEvent: ...

    @abstractmethod
    def fetch_settlements(self, day: date) -> list[ProviderSettlement]: ...

    # Which request headers are kept with the raw webhook (signature/ids only).
    webhook_headers: tuple[str, ...] = ()
