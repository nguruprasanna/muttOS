from django.db import migrations

# 1. A webhook URL carries only the mutt's payment-account id. RLS hides every account
#    from a request outside a tenant context, so this narrow function (running with
#    the table owner's rights) returns ONLY the tenant id for that account id. The
#    account and everything else are then read inside that tenant's context.
# 2. Raw provider events are evidence: once stored, the raw columns can never change
#    and rows can never be deleted (only the processing columns are updated).
FORWARD = """
CREATE OR REPLACE FUNCTION app_payment_account_tenant(account uuid) RETURNS uuid
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
    AS $$ SELECT tenant_id FROM payments_paymentaccount WHERE id = account $$;
REVOKE ALL ON FUNCTION app_payment_account_tenant(uuid) FROM PUBLIC;

CREATE OR REPLACE FUNCTION app_webhook_immutable() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'payment webhooks cannot be deleted';
    END IF;
    IF NEW.raw_body IS DISTINCT FROM OLD.raw_body
       OR NEW.payload_hash IS DISTINCT FROM OLD.payload_hash
       OR NEW.headers IS DISTINCT FROM OLD.headers
       OR NEW.provider IS DISTINCT FROM OLD.provider
       OR NEW.provider_event_id IS DISTINCT FROM OLD.provider_event_id
       OR NEW.verified IS DISTINCT FROM OLD.verified
       OR NEW.received_at IS DISTINCT FROM OLD.received_at
       OR NEW.account_id IS DISTINCT FROM OLD.account_id
       OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id THEN
        RAISE EXCEPTION 'raw payment webhook data cannot be changed';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER payments_webhook_immutable
    BEFORE UPDATE OR DELETE ON payments_paymentwebhook
    FOR EACH ROW EXECUTE FUNCTION app_webhook_immutable();
"""
REVERSE = """
DROP TRIGGER IF EXISTS payments_webhook_immutable ON payments_paymentwebhook;
DROP FUNCTION IF EXISTS app_webhook_immutable();
DROP FUNCTION IF EXISTS app_payment_account_tenant(uuid);
"""


def grant(apps, schema_editor):  # type: ignore[no-untyped-def]
    from django.conf import settings

    role = settings.DB_APP_ROLE
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [role])
        if cursor.fetchone():
            cursor.execute(
                "GRANT EXECUTE ON FUNCTION app_payment_account_tenant(uuid) "
                f'TO "{role.replace(chr(34), "")}"'
            )


class Migration(migrations.Migration):
    dependencies = [("payments", "0002_rls")]
    operations = [
        migrations.RunSQL(FORWARD, REVERSE),
        migrations.RunPython(grant, migrations.RunPython.noop),
    ]
