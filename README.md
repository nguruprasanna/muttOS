# MuttOS

A multi-tenant operating platform for Hindu mutts and religious institutions:
public website, sevas, donations, halls, finance, documents and WhatsApp-first
administration. The first community network is **Sri Rayaru Mutt Network**
(`srirayaru.com/{location}`). The core stays generic: rituals, calendars, seva
rules, tax status and governance are tenant configuration, never hard-coded.

> **Status: Phase C (storage) complete.** Mutts register themselves or through a field
> volunteer, get verified, publish a Wagtail website, and keep their files in their own
> Google Drive or on platform storage.
> Reports: [A](docs/phase-reports/phase-a.md) · [B](docs/phase-reports/phase-b.md) ·
> [C](docs/phase-reports/phase-c.md).

## Stack

A modular Django monolith (no microservices): Python 3.12, Django 5.2 LTS and
**Wagtail 8.1** (public websites), PostgreSQL 16 with Row-Level Security, Redis, Celery
and Celery Beat. Playwright drives the browser tests. Everything runs in Docker.
See [docs/architecture.md](docs/architecture.md).

## Quick start

Only Docker is required on the host.

```bash
make bootstrap   # creates .env with random local secrets, builds, migrates, seeds
make up          # web on http://localhost:8000
```

Fictional seed tenants:

| URL | State |
|---|---|
| http://localhost:8000/sample-bengaluru/ (or http://sample-bengaluru.localhost:8000/) | verified, published |
| http://localhost:8000/sample-chennai/ | under review (staff preview only) |
| http://localhost:8000/sample-udupi/ | draft (staff preview only) |
| `sample-mysuru` | recorded by the field volunteer, draft, no owner yet |

Useful places:

- `/register/`: register a mutt (after signing in)
- `/{slug}/manage/`: mutt dashboard, with "Edit website" leading to Wagtail at `/cms/`
- **See a sample website:** http://localhost:8000/sample-bengaluru/ (Festival design,
  sample photos). Sign in as its owner, open **Edit website**, then the **Design** tab
  to try the other templates and colours.
- `/platform/plans/`: storage plans (server storage per plan), as `platform-admin@example.test`
- `/{slug}/manage/files/` and `/{slug}/manage/integrations/`: Files area and Google
  Drive connection. Locally this is a **simulated** Drive, so no Google account is
  needed.
- `/field/`: field volunteers (`field-volunteer@example.test`)
- `/platform/verification/`: verification queue (`platform-admin@example.test`)

Sign in at `/accounts/login/` with any seeded **email** address, for example
`owner@sample-bengaluru.example.test`, `auditor@sample-bengaluru.example.test`,
`grievance-officer@sample-bengaluru.example.test` or `platform-admin@example.test`.
The code is emailed to the local **Mailpit inbox at http://localhost:8025**. Nothing
leaves your machine. SMS sign-in is disabled for now; see [docs/email.md](docs/email.md)
for using a real (free) SMTP server.

## Everyday commands

| Command | What it does |
|---|---|
| `make test` | full pytest suite (runs as the RLS-restricted DB role) |
| `make test-isolation` | tenant-isolation gate only (database, HTTP, Wagtail admin) |
| `make test-e2e` | browser flows + accessibility checks (Playwright/Chromium, `e2e` image) |
| `make lint` / `make typecheck` | ruff, ruff format check, mypy |
| `make check-migrations` | fail on model/migration drift |
| `make audit-deps` | pip-audit of locked dependencies |
| `make ci` | lint + types + migration check + tests |
| `make migrate` / `make makemigrations` | migrations (run as the table-owning role) |
| `make seed` | idempotent fictional data |
| `make backup` / `make restore-test` | dump, then restore into a scratch DB and verify |
| `make shell` | Django shell as the restricted runtime role |
| `make lock` | re-pin `requirements/*.txt` from `requirements/*.in` |

## Documentation

- [Architecture](docs/architecture.md)
- [Tenancy and isolation](docs/tenancy.md)
- [Security](docs/security.md)
- [Testing](docs/testing.md)
- [Websites (Wagtail)](docs/cms.md)
- [Files, storage & Google Drive](docs/google-drive.md)
- [Email and sign-in codes](docs/email.md)
- [Backup and restore](docs/backup-restore.md)
- [Decisions required](docs/decisions-required.md): open business, legal and ritual questions
- [ADRs](docs/adr/)

## Ground rules

- No real credentials anywhere in the repo. `.env.example` holds placeholders only.
- Every tenant-owned table has `tenant_id`, extends `TenantOwnedModel` and enables RLS
  in its migration. A test fails if one doesn't.
- State changes go through domain services, which authorize, lock, transition and
  audit. Views stay thin.
- Questions about ritual, tax (80G), FCRA, trust status or payment regulation are never
  answered in code. They go in [docs/decisions-required.md](docs/decisions-required.md).
