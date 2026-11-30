from django.db import migrations

from apps.core.db import USER_FN, enable_tenant_rls


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_tenant_context_functions"),
        ("identity", "0001_initial"),
    ]

    operations = [
        # A user may additionally READ their own memberships in any tenant (to list
        # "your mutts"); all writes stay confined to the current tenant.
        enable_tenant_rls("identity_tenantmembership", extra_using=f"user_id = {USER_FN}"),
    ]
