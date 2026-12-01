from django.db import migrations

from apps.core.db import enable_tenant_rls


class Migration(migrations.Migration):
    dependencies = [("core", "0001_tenant_context_functions"), ("reservations", "0001_initial")]

    operations = [
        enable_tenant_rls("reservations_resource"),
        enable_tenant_rls("reservations_resourceslot"),
        enable_tenant_rls("reservations_cancellationrule"),
        enable_tenant_rls("reservations_resourceblackout"),
        enable_tenant_rls("reservations_reservation"),
    ]
