from django.db import migrations

from apps.core.db import enable_tenant_rls


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_tenant_context_functions"),
        ("documents", "0003_storage_preference"),
    ]

    operations = [enable_tenant_rls("documents_storagepreference")]
