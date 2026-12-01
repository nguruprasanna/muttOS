from django.db import migrations

from apps.core.db import enable_tenant_rls

TABLES = [
    "payments_paymentaccount",
    "payments_paymentorder",
    "payments_paymentattempt",
    "payments_payment",
    "payments_paymentwebhook",
    "payments_refund",
    "payments_settlement",
    "payments_settlementitem",
    "payments_bankcredit",
    "payments_reconciliationexception",
]


class Migration(migrations.Migration):
    dependencies = [("core", "0001_tenant_context_functions"), ("payments", "0001_initial")]

    operations = [enable_tenant_rls(t) for t in TABLES]
