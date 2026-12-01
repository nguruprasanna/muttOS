"""Background jobs: payment-time expiry and webhook retries (every 5 minutes) and the
nightly reconciliation. Each runs per mutt inside that mutt's tenant context."""

from __future__ import annotations

import logging

from celery import shared_task

from apps.core.context import source_var
from apps.tenants.models import Tenant

logger = logging.getLogger("muttos.payments")


def _tenants_with_payments() -> list[Tenant]:
    # PaymentAccount is tenant-owned (RLS): find the tenants through each one's context.
    from apps.tenants.context import tenant_context

    from .models import PaymentAccount

    result = []
    for tenant in Tenant.objects.all():
        with tenant_context(tenant):
            if PaymentAccount.objects.exists():
                result.append(tenant)
    return result


@shared_task(name="payments.expire_holds", ignore_result=True)
def expire_holds_all() -> int:
    from .services import expire_holds, retry_webhooks

    token = source_var.set("SYSTEM")
    total = 0
    try:
        for tenant in _tenants_with_payments():
            try:
                retry_webhooks(tenant)
                total += expire_holds(tenant)
            except Exception:  # one mutt's problem must not stop the others
                logger.exception("payment housekeeping failed for %s", tenant.pk)
        return total
    finally:
        source_var.reset(token)


@shared_task(name="payments.reconcile_all", ignore_result=True)
def reconcile_all() -> int:
    from .reconciliation import reconcile

    token = source_var.set("SYSTEM")
    count = 0
    try:
        for tenant in _tenants_with_payments():
            try:
                reconcile(tenant)
                count += 1
            except Exception:
                logger.exception("reconciliation failed for %s", tenant.pk)
        return count
    finally:
        source_var.reset(token)
