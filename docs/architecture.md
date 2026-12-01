# Architecture

## Shape

One modular Django application, deployed as several process types from the same image:

```text
Internet ─ TLS proxy/CDN ─┬─ web (Django; gunicorn)        ─┐
                          │                                 ├─ PostgreSQL 16 (RLS)
                          └─ (later) webhooks on same web  ─┤
                             worker (Celery)               ─┤
                             scheduler (Celery Beat)       ─┴─ Redis (cache, broker)
```

Rationale: [ADR 0001](adr/0001-modular-django-monolith.md). FastAPI and microservices
are explicitly out of scope until one subsystem has scaling needs that differ from the
rest.

## Apps

| App | Responsibility |
|---|---|
| `apps.core` | cross-cutting concerns: request IDs, JSON logging, security headers, health checks, rate limiting, DB security helpers (RLS migration op, runtime-role grants), the seed command |
| `apps.tenants` | `Tenant` registry and slug aliases, tenant context, `TenantOwnedModel`, host/path routing middleware, lifecycle service (verification state machine, publication, slug changes), background-job helper |
| `apps.identity` | `User` (email and/or E.164 phone), OTP login, `TenantMembership`, roles → capabilities, membership service (escalation rules) |
| `apps.audit` | append-only `AuditEvent` and its single writer, `audit.service.record` |
| `apps.cms` | Wagtail page types, custom image/document models, per-tenant provisioning (tree, collection, groups, workflow), capability → group sync, tenant page serving, admin guard and hooks. See [cms.md](cms.md) |
| `apps.documents` | `StorageBackend` contract (Local / S3-compatible / Google Drive), `StoredFile` metadata (RLS), folder layout, Files area, background copies of website media to the mutt's Drive. See [google-drive.md](google-drive.md) |
| `apps.integrations` | `IntegrationAccount` (RLS, encrypted tokens), Google OAuth with PKCE, Drive v3 client with backoff, the fake Google used by dev and tests, periodic health check |
| `apps.studio` | Release 1 platform console and **AI Studio**: dashboard, mutt list, add-a-mutt, chat that drafts four site designs, frameable previews, apply/publish, team management. See [studio.md](studio.md) |
| `apps.devotees` | `Devotee` (also the donor), found by mobile number |
| `apps.calendars` | `CalendarSource` (priority), `ReligiousDate`, `BlackoutRule`, CSV/ICS import. Never calculates dates |
| `apps.sevas` | catalogue, `SevaInstance` (capacity), `SevaBooking` state machine, booking details, counter and public booking screens |
| `apps.campaigns` | `Fund`, `Campaign`, progress |
| `apps.donations` | `Donation`, `TaxProfile` (80G/FCRA as recorded by the accountant), voids |
| `apps.receipts` | gapless receipt numbers, PDF, public token link, archive to storage, email, reports. See [temple-services.md](temple-services.md) |
| `apps.payments` | the mutt's payment methods (direct UPI, Razorpay, Cashfree, test gateway), orders, attempts, payments, immutable webhooks, refunds, settlements, bank credits, reconciliation exceptions. See [payments.md](payments.md) |
| `apps.reservations` | halls, rooms and other resources: sessions/nights, rents, deposit, cancellation rules, closed dates, `Reservation` state machine with a PostgreSQL exclusion constraint against overlap. See [reservations.md](reservations.md) |
| `apps.onboarding` | self registration, field-volunteer onboarding (`FieldAssignment`), private `TenantProfile` and `VerificationDocument` (RLS + private storage), platform verification queue, owner handover |

Later phases add apps with the same layout: `models.py`, a `services.py` that holds the
state transitions, thin `views.py`, and migrations that enable RLS. The planned set is
listed in the blueprint: cms, calendar, sevas, donations, campaigns, bookings,
payments, finance, documents, committees, volunteers, workforce, grievances,
messaging, integrations and reporting. They are added when their phase starts, not
as empty stubs.

## Request lifecycle

1. `RequestContextMiddleware` assigns `request_id` (it accepts a safe incoming
   `X-Request-ID`) and resets the correlation context.
2. Session, CSRF and auth run as usual.
3. `TenantMiddleware` resolves the tenant from the **host** (`{slug}.{base}`) or the
   **first path segment** (`/{slug}/…`), never from the body. Aliases get a 301 to the
   canonical slug. For tenant requests the rest of the request runs inside
   `tenant_context(tenant)` and `user_context(user)`, in one transaction. A 5xx response
   rolls it back.
4. `ATOMIC_REQUESTS` wraps the view in a savepoint, so an exception rolls back the view's
   writes.
5. Views check **capabilities** (`tenant_capability_required`) and call domain services.
6. Anything under a tenant that is not `manage/…` is a Wagtail page, served by
   `apps.cms.views.serve_tenant_page` from that tenant's own subtree.

## Addressing

- Path mode: `https://srirayaru.com/{slug}/…` uses `config.urls` (tenant routes take a
  `tenant_slug` kwarg, which the middleware strips).
- Host mode: `https://{slug}.srirayaru.com/…` uses `config.urls_host`, with the tenant
  routes at the root.
- Templates use `{% turl 'tenant:…' %}` for tenant URLs and `{% purl 'home' %}` for
  platform URLs. On a tenant host, `purl` returns an absolute apex-domain URL.
- The production domain is never hard-coded. It comes from `PLATFORM_BASE_DOMAIN`.
  Locally, `*.localhost` resolves without any DNS setup.
- Custom domains (P2) will add a `TenantDomain` lookup in front of `slug_from_host`.

## Background jobs

Jobs receive `tenant_id` explicitly and wrap their work in `@tenant_job`. That sets up
the same tenant context and RLS setting a web request gets, plus a `job_id` for logs.
Celery is configured with `acks_late`, prefetch 1 and time limits. Beat runs a heartbeat
that `/healthz/worker` checks.

## Configuration

All configuration comes from environment variables (`apps/core/env.py`). Settings modules:

- `config.settings.dev`
- `config.settings.test`
- `config.settings.prod`: refuses to start with a placeholder `SECRET_KEY` or the mock
  OTP provider.
