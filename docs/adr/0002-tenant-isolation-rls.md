# ADR 0002: Shared schema with PostgreSQL Row-Level Security as the final isolation guard

- Status: accepted
- Date: 2026-11-30

## Context

Hundreds of small tenants make schema-per-tenant or database-per-tenant expensive to
operate. A shared schema guarded only by application filters risks one missed
`.filter(tenant=…)` leaking a mutt's donors or complaints.

## Decision

- Use a shared schema, with a non-null `tenant_id` on every tenant-owned table.
- Defence in depth:
  - the tenant is resolved from the host or path;
  - `TenantScopedManager` fails closed without a context;
  - capability checks;
  - **PostgreSQL RLS** keyed on the transaction-local `app.current_tenant`.
- Runtime processes connect as a role that owns no tables and lacks `BYPASSRLS`.
  Migrations run as a separate owner role.
- The test suite runs as the runtime role (`SET LOCAL ROLE`), so RLS is exercised
  everywhere. A meta-test fails if any `TenantOwnedModel` table lacks RLS.

## Consequences

- A bug in application scoping cannot read or write another tenant's rows.
- Every tenant data access must happen inside `tenant_context()` (requests and jobs
  already do this). Streaming responses are not allowed in tenant views.
- Cross-tenant platform operations need an explicit, audited mechanism (decision T1).
- Wildcard subdomains and custom domains only change routing, never data.
