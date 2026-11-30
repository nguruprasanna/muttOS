"""Tenant isolation enforced by PostgreSQL itself (Row-Level Security), independent of
application code. These tests use raw SQL on purpose: they prove that even a bug that
bypasses the ORM scoping cannot read or write another tenant's rows."""

import pytest
from django.apps import apps
from django.conf import settings
from django.db import DatabaseError, connection, transaction

from apps.audit import service as audit
from apps.audit.models import AuditEvent, ImmutableAuditEventError
from apps.identity.models import TenantMembership
from apps.identity.roles import Role
from apps.tenants.context import (
    CrossTenantWriteError,
    TenantContextError,
    TenantContextMissing,
    tenant_context,
    user_context,
)
from apps.tenants.models import TenantOwnedModel
from tests.factories import add_member, make_user

MEMBERSHIP = "identity_tenantmembership"


def scalar(sql: str, params: list | None = None):  # type: ignore[no-untyped-def]
    with connection.cursor() as cursor:
        cursor.execute(sql, params or [])
        return cursor.fetchone()[0]


def execute(sql: str, params: list | None = None) -> int:
    with connection.cursor() as cursor:
        cursor.execute(sql, params or [])
        return cursor.rowcount


@pytest.fixture
def two_tenants_with_members(tenant_a, tenant_b, owner_a, owner_b):  # type: ignore[no-untyped-def]
    add_member(tenant_a, make_user("editor@alpha.example.test"), Role.CONTENT_EDITOR)
    return tenant_a, tenant_b


# --- Role posture --------------------------------------------------------------------------


def test_tests_really_run_as_restricted_role(db) -> None:  # type: ignore[no-untyped-def]
    assert scalar("SELECT current_user") == settings.DB_APP_ROLE


def test_runtime_role_cannot_bypass_rls(db) -> None:  # type: ignore[no-untyped-def]
    row = None
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT rolsuper, rolbypassrls, rolcreaterole, rolcreatedb FROM pg_roles "
            "WHERE rolname = current_user"
        )
        row = cursor.fetchone()
    assert row == (False, False, False, False)


def test_runtime_role_owns_no_tables_and_cannot_become_owner(db) -> None:  # type: ignore[no-untyped-def]
    owned = scalar(
        "SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tableowner = current_user"
    )
    assert owned == 0
    # session_user is the owner role that created the test DB.
    assert scalar("SELECT pg_has_role(current_user, session_user, 'MEMBER')") is False


def test_every_tenant_owned_model_has_rls_and_a_policy(db) -> None:  # type: ignore[no-untyped-def]
    tables = [
        m._meta.db_table
        for m in apps.get_models()
        if issubclass(m, TenantOwnedModel) and not m._meta.abstract
    ]
    tables.append(AuditEvent._meta.db_table)
    assert MEMBERSHIP in tables
    for table in tables:
        assert scalar("SELECT relrowsecurity FROM pg_class WHERE relname = %s", [table]), table
        assert scalar("SELECT count(*) FROM pg_policies WHERE tablename = %s", [table]) > 0, table


def test_tenant_id_column_is_not_nullable_on_tenant_owned_tables(db) -> None:  # type: ignore[no-untyped-def]
    for model in apps.get_models():
        if issubclass(model, TenantOwnedModel):
            nullable = scalar(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_name = %s AND column_name = 'tenant_id'",
                [model._meta.db_table],
            )
            assert nullable == "NO", model


# --- Reads ---------------------------------------------------------------------------------


def test_without_context_no_tenant_rows_are_visible(two_tenants_with_members) -> None:  # type: ignore[no-untyped-def]
    assert scalar(f"SELECT count(*) FROM {MEMBERSHIP}") == 0


def test_context_shows_only_own_tenant_rows(two_tenants_with_members) -> None:  # type: ignore[no-untyped-def]
    a, b = two_tenants_with_members
    with tenant_context(a):
        assert scalar(f"SELECT count(*) FROM {MEMBERSHIP}") == 2
        assert scalar(f"SELECT count(*) FROM {MEMBERSHIP} WHERE tenant_id = %s", [b.pk]) == 0
    with tenant_context(b):
        assert scalar(f"SELECT count(*) FROM {MEMBERSHIP}") == 1


def test_lookup_by_known_primary_key_of_other_tenant_finds_nothing(
    two_tenants_with_members, owner_b
) -> None:  # type: ignore[no-untyped-def]
    a, b = two_tenants_with_members
    with tenant_context(b):
        b_id = TenantMembership.objects.get(user=owner_b).pk
    with tenant_context(a):
        assert scalar(f"SELECT count(*) FROM {MEMBERSHIP} WHERE id = %s", [b_id]) == 0
        assert not TenantMembership.all_tenants.filter(pk=b_id).exists()


def test_user_context_reveals_only_that_users_own_memberships(
    two_tenants_with_members, owner_a
) -> None:  # type: ignore[no-untyped-def]
    with user_context(owner_a.pk):
        rows = scalar(f"SELECT count(*) FROM {MEMBERSHIP}")
        assert rows == 1
        assert TenantMembership.all_tenants.get().user_id == owner_a.pk


# --- Writes --------------------------------------------------------------------------------


def test_cannot_insert_row_for_another_tenant(two_tenants_with_members, owner_a) -> None:  # type: ignore[no-untyped-def]
    a, b = two_tenants_with_members
    with tenant_context(a), pytest.raises(DatabaseError), transaction.atomic():
        execute(
            f"INSERT INTO {MEMBERSHIP} "
            "(tenant_id, user_id, role, is_active, created_at, updated_at) "
            "VALUES (%s, %s, 'TENANT_OWNER', true, now(), now())",
            [b.pk, owner_a.pk],
        )


def test_cannot_update_or_delete_another_tenants_rows(two_tenants_with_members) -> None:  # type: ignore[no-untyped-def]
    a, b = two_tenants_with_members
    with tenant_context(a):
        assert (
            execute(f"UPDATE {MEMBERSHIP} SET is_active = false WHERE tenant_id = %s", [b.pk]) == 0
        )
        assert execute(f"DELETE FROM {MEMBERSHIP} WHERE tenant_id = %s", [b.pk]) == 0
    with tenant_context(b):
        assert TenantMembership.objects.filter(is_active=True).count() == 1


def test_cannot_move_own_row_into_another_tenant(two_tenants_with_members) -> None:  # type: ignore[no-untyped-def]
    a, b = two_tenants_with_members
    with tenant_context(a), pytest.raises(DatabaseError), transaction.atomic():
        execute(f"UPDATE {MEMBERSHIP} SET tenant_id = %s", [b.pk])


# --- Application layer ---------------------------------------------------------------------


def test_scoped_manager_fails_closed_without_context(two_tenants_with_members) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(TenantContextMissing):
        TenantMembership.objects.count()


def test_save_outside_context_and_across_tenants_is_refused(
    two_tenants_with_members, owner_a
) -> None:  # type: ignore[no-untyped-def]
    a, b = two_tenants_with_members
    with pytest.raises(TenantContextMissing):
        TenantMembership(tenant=a, user=owner_a, role=Role.AUDITOR).save()
    with tenant_context(a), pytest.raises(CrossTenantWriteError):
        TenantMembership(tenant=b, user=owner_a, role=Role.AUDITOR).save()


def test_nested_context_for_a_different_tenant_is_refused(tenant_a, tenant_b) -> None:  # type: ignore[no-untyped-def]
    with tenant_context(tenant_a), pytest.raises(TenantContextError), tenant_context(tenant_b):
        pass


def test_db_tenant_setting_is_cleared_when_context_ends(tenant_a) -> None:  # type: ignore[no-untyped-def]
    with tenant_context(tenant_a):
        assert scalar("SELECT current_setting('app.current_tenant', true)") == str(tenant_a.pk)
    assert scalar("SELECT coalesce(current_setting('app.current_tenant', true), '')") == ""


def test_db_tenant_setting_is_cleared_after_an_error_inside_context(tenant_a) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(ZeroDivisionError), tenant_context(tenant_a):
        1 / 0  # noqa: B018
    assert scalar("SELECT coalesce(current_setting('app.current_tenant', true), '')") == ""


# --- Audit log -----------------------------------------------------------------------------


def test_audit_events_are_tenant_isolated(tenant_a, tenant_b) -> None:  # type: ignore[no-untyped-def]
    audit.record("test.a", tenant=tenant_a)
    audit.record("test.b", tenant=tenant_b)
    with tenant_context(tenant_a):
        assert list(AuditEvent.objects.values_list("action", flat=True)) == ["test.a"]


def test_platform_audit_events_are_not_readable_by_runtime_role(db) -> None:  # type: ignore[no-untyped-def]
    audit.record("platform.test")
    assert AuditEvent.objects.count() == 0


def test_runtime_role_cannot_modify_or_delete_audit_events(tenant_a) -> None:  # type: ignore[no-untyped-def]
    event = audit.record("test.immutable", tenant=tenant_a)
    with tenant_context(tenant_a):
        with pytest.raises(DatabaseError), transaction.atomic():
            execute("UPDATE audit_auditevent SET action = 'tampered' WHERE id = %s", [event.pk])
        with pytest.raises(DatabaseError), transaction.atomic():
            execute("DELETE FROM audit_auditevent WHERE id = %s", [event.pk])
        with pytest.raises(ImmutableAuditEventError):
            event.save()


@pytest.mark.as_owner
def test_even_table_owner_cannot_rewrite_audit_history(tenant_a) -> None:  # type: ignore[no-untyped-def]
    event = audit.record("test.owner", tenant=tenant_a)
    with pytest.raises(DatabaseError), transaction.atomic():
        execute("UPDATE audit_auditevent SET action = 'tampered' WHERE id = %s", [event.pk])
    with pytest.raises(DatabaseError), transaction.atomic():
        execute("DELETE FROM audit_auditevent WHERE id = %s", [event.pk])
