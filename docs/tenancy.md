# Tenancy and isolation

Every mutt is a **tenant**. Isolation is enforced in layers, so a bug in any single
layer cannot leak data:

```text
HTTP tenant resolution (host/path, never the body)
  → application scoping (TenantScopedManager, fails closed)
    → authorization (capabilities from TenantMembership)
      → PostgreSQL Row-Level Security (app role cannot bypass)
        → audit trail
```

## Identity vs address

`Tenant.id` (a UUID) is permanent. `primary_slug` is only the current public address.
When the slug changes, the old one becomes a `TenantSlugAlias`: it 301-redirects and can
never be claimed by another tenant. Slugs are DNS-safe labels (3–63 chars), so every
path slug can become `{slug}.srirayaru.com` unchanged. Reserved words (`accounts`,
`admin`, `api`, `webhooks`, …, plus the configured admin path) can never be tenant
slugs.

## Database roles

Created by `scripts/db/create_roles.sql`, which both the Docker init script and CI use.

| Role | Used by | Properties |
|---|---|---|
| `muttos_owner` | `migrate`, tests (setup), seed | owns all tables; `CREATEDB` |
| `muttos_app` | web, worker, scheduler | not superuser, **no BYPASSRLS**, owns nothing; DML only on granted tables |

`apps.core.db.grant_runtime_privileges` runs after every `migrate` and:

- grants DML to the app role;
- revokes `UPDATE/DELETE/TRUNCATE` on `audit_auditevent`;
- revokes write access on `django_migrations`.

Default privileges are per-database in PostgreSQL, so the explicit grant after each
migrate is what reliably covers new tables and test databases.

## RLS policies

- `app_current_tenant()` reads the transaction-local setting
  `current_setting('app.current_tenant', true)`. Unset means NULL, and NULL means no
  rows: default deny.
- Standard policy, added with `enable_tenant_rls(table)` in a migration:
  `USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant())`.
- `identity_tenantmembership` additionally lets a user **read** their own memberships in
  any tenant (`user_id = app_current_user()`), which powers "Your mutts". Writes stay
  confined to the current tenant.
- `audit_auditevent` allows reading the current tenant's events. It allows inserting
  current-tenant or platform (`tenant_id IS NULL`) events, and has no UPDATE/DELETE
  policy. A trigger also blocks UPDATE/DELETE for the owner.

`tenant_context()` uses `set_config(..., is_local => true)`, so the value dies with the
transaction and cannot leak through persistent connections. Nesting a *different*
tenant's context raises an error. The previous value is restored on exit, including
after errors.

## Adding a tenant-owned model (checklist)

1. Subclass `apps.tenants.models.TenantOwnedModel`. This gives a non-null `tenant` FK,
   the scoped `objects` manager, an RLS-bound `all_tenants` manager and save/delete
   guards.
2. In the migration, add `enable_tenant_rls("<table>")` from `apps.core.db`.
3. Run `make test-isolation`. `test_every_tenant_owned_model_has_rls_and_a_policy` fails
   if you forgot step 2.
4. Add HTTP isolation tests for any new endpoint: tenant A must not read, mutate, search
   or export tenant B's data.

## What is not under RLS (by design)

- `tenants_tenant` and `tenants_tenantslugalias`: the public routing registry (name,
  slug, locality, status). Private institution data belongs in tenant-owned models.
- `identity_user`: global identity. `identity_otpchallenge`: digests only.
- Framework tables (sessions, content types, auth permissions).

## Platform staff

Platform roles (`PLATFORM_ADMIN`, `FIELD_VOLUNTEER`) grant platform capabilities, such
as verifying and suspending tenants. They give **no implicit access** to a tenant's
private data. Cross-tenant operational access (support tooling, platform reporting) is
an open decision; see `decisions-required.md` (T1).
