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
| `tests/isolation` | tenant isolation with raw SQL (RLS) and over HTTP in path and host modes |
| `tests/concurrency`, `tests/contract`, `tests/e2e` | added in the phases that need them (reservations, payments, public site) |

## Gates covered so far (blueprint list)

| # | Gate | Status |
|---|---|---|
| 1 | Tenant A cannot enumerate/read/mutate tenant B | ✅ DB level (raw SQL: select, insert, update, delete, move row), ORM level, HTTP level (path + host + mixed) |
| 2 | Positive **and** negative permission tests for all roles | ✅ 9 roles × 22 capabilities matrix, service-level escalation tests, HTTP 403 tests |
| 3–13 | concurrency, payments, WhatsApp, OAuth, OCR, E2E | later phases |
| 15 | Backup/restore smoke test | ✅ `make restore-test` |

## Conventions

- Use fictional data only: the `example.test` domain, `+9198000000xx` numbers.
- Builders live in `tests/factories.py`. Tenant-owned rows are created inside
  `tenant_context`.
- `transaction.on_commit` callbacks (such as OTP delivery) are executed with
  `django_capture_on_commit_callbacks(execute=True)`.
- Every new endpoint needs a negative test from another tenant and from a role without
  the capability.
