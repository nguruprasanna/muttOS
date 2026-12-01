"""Fixtures for Phase E (payments). Reuses the Phase D temple fixtures."""

from datetime import timedelta
from typing import Any

import pytest
from django.utils import timezone

from apps.payments import services
from apps.payments.models import PaymentAccount, Provider
from apps.payments.providers import for_account
from apps.payments.providers.mock import MockProvider
from apps.sevas.models import BookingChannel
from apps.tenants.context import tenant_context
from tests.integration.phase_d import conftest as phase_d

# The Phase D temple fixtures (pytest finds fixtures by these module-level names).
mutt = phase_d.mutt
other = phase_d.other
staff = phase_d.staff
devotee = phase_d.devotee
make_seva = phase_d.make_seva
member = phase_d.member
tomorrow = phase_d.tomorrow

UTR = "412345678901"


@pytest.fixture
def upi(mutt, staff):  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    return services.save_upi(
        actor=owner, tenant=tenant, enabled=True, upi_id="templea@okbank", payee_name="Temple A"
    )


@pytest.fixture
def mock_gw(mutt):  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    return services.save_gateway(
        actor=owner, tenant=tenant, provider=Provider.MOCK, enabled=True, mode="TEST", key_id=""
    )


def gateway(account: PaymentAccount) -> MockProvider:
    gw = for_account(account)
    assert isinstance(gw, MockProvider)
    return gw


def web_booking(tenant: Any, seva: Any, devotee: Any, *, day: Any = None, quantity: int = 1) -> Any:
    """A devotee books a paid seva on the website → (booking, order)."""
    from apps.sevas.services import book

    booking = book(
        tenant=tenant,
        seva=seva,
        day=day or tomorrow(),
        devotee=devotee,
        channel=BookingChannel.WEBSITE,
        quantity=quantity,
    )
    return booking, services.open_seva_order(booking)


def checkout(tenant: Any, order: Any, provider: str = Provider.MOCK) -> Any:
    """Start a gateway checkout and return the attempt."""
    services.start_checkout(
        tenant=tenant,
        order_id=order.pk,
        provider=provider,
        return_url=f"https://testserver/temple-a/pay/{order.public_token}/return/",
        notify_url="https://testserver/webhooks/payments/mock/x/",
    )
    with tenant_context(tenant):
        return order.attempts.order_by("-created_at").first()


def deliver(account: PaymentAccount, body: bytes, *, signed: bool = True) -> int:
    headers = gateway(account).sign(body) if signed else {"x-mock-signature": "forged"}
    return services.receive_webhook(
        account_id=account.pk, provider=account.provider, body=body, headers=headers
    )


def past(minutes: int = 1) -> Any:
    return timezone.now() - timedelta(minutes=minutes)


__all__ = ["UTR", "checkout", "deliver", "gateway", "past", "web_booking"]
