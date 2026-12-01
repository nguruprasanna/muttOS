"""Every 5 minutes: hall / room holds whose time to pay ran out are released (after
asking the gateway whether the devotee paid). Runs per mutt in its tenant context."""

from __future__ import annotations

import logging

from celery import shared_task

from apps.core.context import source_var
from apps.tenants.models import Tenant

logger = logging.getLogger("muttos.reservations")


@shared_task(name="reservations.expire_holds", ignore_result=True)
def expire_holds_all() -> int:
    from .services import expire_holds

    token = source_var.set("SYSTEM")
    total = 0
    try:
        for tenant in Tenant.objects.all():
            try:
                total += expire_holds(tenant)
            except Exception:  # one mutt's problem must not stop the others
                logger.exception("reservation hold expiry failed for %s", tenant.pk)
        return total
    finally:
        source_var.reset(token)
