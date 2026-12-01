from django.db import migrations

from apps.core.db import enable_tenant_rls


class Migration(migrations.Migration):
    dependencies = [("core", "0001_tenant_context_functions"), ("sevas", "0001_initial")]

    operations = [enable_tenant_rls("sevas_seva"), enable_tenant_rls("sevas_sevatranslation"), enable_tenant_rls("sevas_sankalpafielddefinition"), enable_tenant_rls("sevas_sevainstance"), enable_tenant_rls("sevas_sevabooking"), enable_tenant_rls("sevas_sankalpavalue")]
