from celery import shared_task

from apps.tenants.models import Tenant

from .models import IntegrationAccount, IntegrationStatus


@shared_task(name="integrations.check_all_drive_connections", ignore_result=True)
def check_all_drive_connections() -> int:
    """Periodic health check so a revoked Google grant shows up on the dashboard before
    someone's upload fails."""
    from apps.tenants.context import tenant_context

    from .services import check_health

    checked = 0
    for tenant in Tenant.objects.all():
        with tenant_context(tenant):
            connected = IntegrationAccount.objects.filter(
                status=IntegrationStatus.CONNECTED
            ).exists()
        if connected:
            check_health(tenant)
            checked += 1
    return checked
