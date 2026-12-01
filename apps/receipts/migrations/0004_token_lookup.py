from django.db import migrations

# The public receipt link carries only an unguessable token. Row-Level Security hides
# every receipt from a visitor outside any tenant context, so this narrow function
# (running with the table owner's rights) returns ONLY the tenant id for a token. The
# receipt itself is then read inside that tenant's context, under the normal policy.
FORWARD = """
CREATE OR REPLACE FUNCTION app_receipt_tenant(token uuid) RETURNS uuid
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, public
    AS $$ SELECT tenant_id FROM receipts_receipt WHERE public_token = token $$;
REVOKE ALL ON FUNCTION app_receipt_tenant(uuid) FROM PUBLIC;
"""
REVERSE = "DROP FUNCTION IF EXISTS app_receipt_tenant(uuid);"


def grant(apps, schema_editor):  # type: ignore[no-untyped-def]
    from django.conf import settings

    role = settings.DB_APP_ROLE
    with schema_editor.connection.cursor() as cursor:
        cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", [role])
        if cursor.fetchone():
            cursor.execute(
                f'GRANT EXECUTE ON FUNCTION app_receipt_tenant(uuid) TO "{role.replace(chr(34), "")}"'
            )


class Migration(migrations.Migration):
    dependencies = [("receipts", "0003_rls")]
    operations = [
        migrations.RunSQL(FORWARD, REVERSE),
        migrations.RunPython(grant, migrations.RunPython.noop),
    ]
