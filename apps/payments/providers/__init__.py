"""Gateway adapters behind one interface. Direct UPI is not a gateway (the accounts
team verifies it), so it has no adapter."""

from __future__ import annotations

from typing import TYPE_CHECKING

from apps.core.crypto import decrypt

from .base import GatewayProvider, ProviderError

if TYPE_CHECKING:
    from apps.payments.models import PaymentAccount

__all__ = ["GatewayProvider", "ProviderError", "for_account", "secret_context"]


def secret_context(account: PaymentAccount, field: str) -> str:
    return f"tenant:{account.tenant_id}:payment:{account.pk}:{field}"


def for_account(account: PaymentAccount) -> GatewayProvider:
    from django.conf import settings

    from apps.payments.models import Provider

    secret = (
        decrypt(account.secret_enc, context=secret_context(account, "secret"))
        if account.secret_enc
        else ""
    )
    webhook_secret = (
        decrypt(account.webhook_secret_enc, context=secret_context(account, "webhook"))
        if account.webhook_secret_enc
        else ""
    )
    if account.provider == Provider.RAZORPAY:
        from .razorpay import RazorpayProvider

        return RazorpayProvider(account, secret, webhook_secret)
    if account.provider == Provider.CASHFREE:
        from .cashfree import CashfreeProvider

        return CashfreeProvider(account, secret, webhook_secret)
    if account.provider == Provider.MOCK and settings.PAYMENTS_MOCK_ENABLED:
        from .mock import MockProvider

        return MockProvider(account, secret, webhook_secret)
    raise ProviderError(f"No gateway adapter for {account.provider}")
