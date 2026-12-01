from django.db import migrations

from apps.core.db import enable_tenant_rls


class Migration(migrations.Migration):
    dependencies = [("core", "0001_tenant_context_functions"), ("receipts", "0002_initial")]

    operations = [enable_tenant_rls("receipts_receiptsequence"), enable_tenant_rls("receipts_receipt")]
