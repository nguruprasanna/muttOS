from celery import shared_task

from apps.core.context import source_var
from apps.tenants.models import Tenant


@shared_task(name="sevas.expire_unpaid", ignore_result=True)
def expire_unpaid_all() -> int:
    """Nightly: reserved bookings not paid by their day are released."""
    from .services import expire_unpaid

    token = source_var.set("SYSTEM")
    try:
        return sum(expire_unpaid(tenant) for tenant in Tenant.objects.all())
    finally:
        source_var.reset(token)
