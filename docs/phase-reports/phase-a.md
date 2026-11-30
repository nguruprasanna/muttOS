# Phase A: Foundation (report)

- Date: 2026-11-30
- Result: **all Phase A gates pass. Stopped before Phase B, as the plan requires.**

## Scope delivered

| Area | Delivered |
|---|---|
| Tenancy | `Tenant` (UUID identity, slug address), `TenantSlugAlias` (permanent 301s, no reuse), reserved slugs, path routing (`/{slug}/`) and host routing (`{slug}.{base}`), `tenant_context` (transaction-local `app.current_tenant`), `TenantOwnedModel` (scoped manager fails closed, cross-tenant writes refused), `@tenant_job` for Celery |
| RLS | owner/app role split (`scripts/db/create_roles.sql`), `app_current_tenant()` / `app_current_user()`, `enable_tenant_rls` migration op, post-migrate grants, policies on memberships and audit |
| Lifecycle | DRAFT → SUBMITTED → UNDER_REVIEW → VERIFIED, plus SUSPENDED, with explicit transition table; publication is independent of status but requires VERIFIED (DB check constraint); suspension unpublishes; slug changes; every change locked and audited |
| Identity | `User` (email and/or E.164 phone), OTP login with rate limits and digests, mock provider (refused in prod), session rotation, safe `next`, step-up hook |
| RBAC | 9 tenant roles, 2 platform roles, 22 tenant + 4 platform capabilities; membership service with no-escalation and last-owner rules |
| Audit | append-only `AuditEvent` (model guard + trigger + privileges), key-based redaction, request/actor/source correlation |
| Platform | JSON logs with request/tenant/user/job IDs, CSP and security headers, health `live`/`ready`/`worker`, Celery worker + Beat heartbeat |
| Design system | `static/css/muttos.css`: tokens, dark mode, 48 px targets, 18 px base text, focus rings, skip link, one-column forms, icon + text; templates for home, login, OTP, tenant home, dashboard, 403, 404 |
| DevEx | Docker (dev/prod targets, non-root), Compose (web, worker, scheduler, postgres, redis, `manage` tool runner), Makefile, `.env` bootstrap with generated secrets, locked dependencies |
| CI | `.github/workflows/ci.yml`: ruff, format, mypy; migration drift; migrate from scratch; isolation gate; full suite with coverage ≥ 85 %; pip-audit; gitleaks; prod image build + non-root check |
| Ops | `make backup`, `make restore-test` (row counts + security objects verified) |
| Seed | 3 fictional tenants (published / under review / draft), 9 role users each, platform admin, field volunteer, all created through the domain services |

## Gate results (clean checkout, fresh volume)

```text
make migrate        24 migrations applied
make seed           created: sample-bengaluru (PUBLISHED), sample-chennai (UNDER_REVIEW), sample-udupi (DRAFT)
make lint           ruff: All checks passed! / 78 files already formatted
make typecheck      mypy: Success: no issues found in 62 source files
check-migrations    No changes detected
make test           329 passed in 6.68s   (coverage 86 % before dashboard tests were added)
make audit-deps     No known vulnerabilities found   (pytest bumped to 9.x for PYSEC-2026-1845)
make restore-test   security: live [2 rls_tables, 3 policies, 1 audit_trigger, 2 functions] = restored
                    rows: 15 tables match – RESTORE TEST PASSED
prod image          builds, runs as uid 10001, refuses placeholder SECRET_KEY and mock OTP
gitleaks            only finding is the git-ignored local .env (generated dev secrets)
```

Live smoke test against the running stack (web connected as `muttos_app`):

```text
OTP login (owner@sample-bengaluru) → 302 to /sample-bengaluru/manage/
own dashboard                      → 200 (audit trail visible: registered, 3 status changes, publication, 9 grants)
other tenant's dashboard           → 403
other tenant's unpublished site    → 404
host mode sample-bengaluru.localhost → 200; unknown subdomain → 404
/healthz/worker                    → ok (Beat → worker heartbeat)
```

## Defects found and fixed during the phase

1. Runtime grants never ran: Django emits `post_migrate` only for apps with models, and
   `core` has none. Fixed by listening to all senders (the grants are idempotent).
2. Host-mode pages 500'd because platform URLs don't exist in the host URLconf. Fixed
   with `platform_url` / `{% purl %}`, which produces absolute apex URLs on tenant hosts.
3. Tests silently used dev settings, because `DJANGO_SETTINGS_MODULE` in `.env` beat
   pytest.ini. Fixed with `--ds` in addopts and by removing the variable from `.env`.
4. `.env` could not be sourced by shell scripts (unquoted value with spaces). Fixed by
   quoting.

## Not in Phase A (by plan)

Wagtail CMS, registration/verification UI, field onboarding, translations and the
Playwright E2E suite belong to Phase B. Storage, sevas, payments, reservations and the
rest follow in phases C–J.

## Unresolved decisions

See [decisions-required.md](../decisions-required.md). The new ones from this phase:

- T1: platform cross-tenant access mechanism
- T2: initial owner transfer after field onboarding
- T3: suspended-tenant access level
- T4: first-class traditions
- T5: verification evidence and retention
- T6: SMS/email OTP provider (DLT)
- T7: MFA method
