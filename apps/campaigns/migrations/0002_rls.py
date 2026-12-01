from django.db import migrations

from apps.core.db import enable_tenant_rls


class Migration(migrations.Migration):
    dependencies = [("core", "0001_tenant_context_functions"), ("campaigns", "0001_initial")]

    operations = [enable_tenant_rls("campaigns_fund"), enable_tenant_rls("campaigns_campaign")]
