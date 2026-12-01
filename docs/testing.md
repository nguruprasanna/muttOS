# Testing

```bash
make test             # everything
make test-isolation   # the tenant-isolation gate
make ci               # lint + types + migration drift + tests
```

## The key property: tests run as the production DB role

The test database is created and migrated by the owner role. Then
`tests/conftest.py::_run_as_app_role` issues `SET LOCAL ROLE muttos_app` at the start of
**every** test that uses the database. So the whole suite runs with RLS enforced, not
just the isolation tests. `test_tests_really_run_as_restricted_role` guards this setup.
Mark a test `@pytest.mark.as_owner` only when it must prove something about the owner
role (for example, that the audit trigger stops even the owner).

## Layout

| Directory | Purpose |
|---|---|
| `tests/unit` | pure logic: role policy matrix, audit redaction |
| `tests/integration` | services, OTP and login flow, lifecycle state machine, dashboard actions, health and headers, routing |
| `tests/isolation` | tenant isolation with raw SQL (RLS), over HTTP in path and host modes, and across the Wagtail admin (every reachable surface crawled for another tenant's titles, drafts, images and documents) |
| `tests/e2e` | Playwright/Chromium: register → verify → publish → visit; publisher creates news in Wagtail (asserts **no CSP violations**); axe-core accessibility scan of public and staff pages (no serious/critical issues) |
| `tests/contract` | one storage contract run against Local, S3 (moto) and Google Drive (fake Google transport) |
| `tests/concurrency` | real parallel database connections (one thread each, as the restricted app role): 24 simultaneous bookings of one hall session → exactly one booking and one receipt; overlapping sessions (Morning vs Full day) racing; simultaneous phone holds; the exclusion constraint refusing an overlap written directly. Run alone with `make test-concurrency` (part of `make test`) |

E2E tests run with `make test-e2e` (excluded from `make test` by the `e2e` marker). The
live server thread connects as the restricted app role, so RLS applies to every
browser request as well.

## Gates covered so far (blueprint list)

| # | Gate | Status |
|---|---|---|
| 1 | Tenant A cannot enumerate/read/mutate tenant B | ✅ DB level (raw SQL: select, insert, update, delete, move row), ORM level, HTTP level (path + host + mixed) |
| 2 | Positive **and** negative permission tests for all roles | ✅ 9 roles × 22 capabilities matrix, service-level escalation tests, HTTP 403 tests |
| 11 (part) | E2E: register → verify → publish site | ✅ Playwright; seva, booking and payment steps arrive in phases D–E |
| 14 | Accessibility smoke checks | ✅ axe-core on 10 pages |
| 8 | OAuth state attack rejected | ✅ missing/wrong/replayed/expired state, other user, stolen code without PKCE verifier |
| 9 | Revoked Google token fails gracefully; quota exceeded; duplicate upload | ✅ plus rate-limit backoff, bounded task retries, folder deleted in Drive |
| 3–7, 10, 12, 13 | concurrency, payments, WhatsApp, OCR | later phases |
| 15 | Backup/restore smoke test | ✅ `make restore-test` |

## Conventions

- Use fictional data only: the `example.test` domain, `+9198000000xx` numbers.
- Builders live in `tests/factories.py`. Tenant-owned rows are created inside
  `tenant_context`.
- `transaction.on_commit` callbacks (such as OTP delivery) are executed with
  `django_capture_on_commit_callbacks(execute=True)`.
- Every new endpoint needs a negative test from another tenant and from a role without
  the capability.
