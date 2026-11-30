from django.db import migrations

from apps.core.db import TENANT_FN

FORWARD = f"""
ALTER TABLE audit_auditevent ENABLE ROW LEVEL SECURITY;

-- Read: only the current tenant's events. Platform events (tenant_id NULL) are not
-- readable by the runtime role at all.
CREATE POLICY audit_read ON audit_auditevent FOR SELECT
    USING (tenant_id = {TENANT_FN});

-- Insert: current tenant's events, or platform-level events.
CREATE POLICY audit_insert ON audit_auditevent FOR INSERT
    WITH CHECK (tenant_id IS NULL OR tenant_id = {TENANT_FN});

-- No UPDATE/DELETE policy exists => denied by RLS for the runtime role. The trigger
-- below also stops the table owner. (TRUNCATE is revoked from the runtime role.)
CREATE OR REPLACE FUNCTION audit_event_immutable() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit events are append-only (% blocked)', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END $$;

CREATE TRIGGER audit_event_immutable
    BEFORE UPDATE OR DELETE ON audit_auditevent
    FOR EACH ROW EXECUTE FUNCTION audit_event_immutable();
"""

REVERSE = """
DROP TRIGGER IF EXISTS audit_event_immutable ON audit_auditevent;
DROP FUNCTION IF EXISTS audit_event_immutable();
DROP POLICY IF EXISTS audit_insert ON audit_auditevent;
DROP POLICY IF EXISTS audit_read ON audit_auditevent;
ALTER TABLE audit_auditevent DISABLE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("core", "0001_tenant_context_functions"),
        ("audit", "0001_initial"),
    ]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
