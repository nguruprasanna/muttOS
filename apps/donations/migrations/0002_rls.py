from django.db import migrations

from apps.core.db import enable_tenant_rls


class Migration(migrations.Migration):
    dependencies = [("core", "0001_tenant_context_functions"), ("donations", "0001_initial")]

    operations = [enable_tenant_rls("donations_taxprofile"), enable_tenant_rls("donations_donation")]
