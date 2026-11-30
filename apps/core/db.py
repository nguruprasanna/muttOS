"""Database security helpers: RLS migration operations and runtime-role grants.

See docs/tenancy.md for the full model. In short:

* every tenant-owned table has ``tenant_id`` and Row-Level Security enabled;
* policies compare ``tenant_id`` with ``app_current_tenant()``, which reads the
  transaction-local setting ``app.current_tenant`` (unset => NULL => no rows);
* the runtime role neither owns tables nor has BYPASSRLS, so policies always apply to it.
"""

from typing import Any

from django.conf import settings
from django.db import connection, migrations

# Created in core.0001. STABLE so Postgres evaluates it once per statement.
TENANT_FN = "app_current_tenant()"
USER_FN = "app_current_user()"


def _ident(name: str) -> str:
    # Table names come from our own migrations, but quote defensively anyway.
    return '"' + name.replace('"', '""') + '"'


def enable_tenant_rls(table: str, *, extra_using: str = "") -> migrations.RunSQL:
    """Migration operation: enable RLS on ``table`` with the standard tenant policy.

    ``extra_using`` may widen *read* visibility (e.g. a user's own memberships across
    tenants). Writes are always constrained to the current tenant by WITH CHECK.
    """
    t = _ident(table)
    using = f"tenant_id = {TENANT_FN}"
    if extra_using:
        using = f"({using}) OR ({extra_using})"
    forward = f"""
        ALTER TABLE {t} ENABLE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON {t}
            USING ({using})
            WITH CHECK (tenant_id = {TENANT_FN});
    """
    reverse = f"""
        DROP POLICY IF EXISTS tenant_isolation ON {t};
        ALTER TABLE {t} DISABLE ROW LEVEL SECURITY;
    """
    return migrations.RunSQL(forward, reverse)


def grant_runtime_privileges(**kwargs: Any) -> None:
    """post_migrate hook: give the runtime role exactly the privileges it needs.

    Runs as the migrating (owner) role. Idempotent. Default privileges are
    per-database in PostgreSQL, so explicit grants after each migrate are the reliable
    way to cover new tables, including in freshly created test databases.
    """
    app_role = settings.DB_APP_ROLE
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT current_user, EXISTS (SELECT 1 FROM pg_roles WHERE rolname = %s)", [app_role]
        )
        current_user, role_exists = cursor.fetchone()
        if not role_exists or current_user == app_role:
            return
        role = _ident(app_role)
        cursor.execute(f"GRANT USAGE ON SCHEMA public TO {role}")
        cursor.execute(
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role}"
        )
        cursor.execute(f"GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {role}")
        # Append-only and framework tables: no rewriting history.
        cursor.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON audit_auditevent FROM {role}")
        cursor.execute(f"REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON django_migrations FROM {role}")
