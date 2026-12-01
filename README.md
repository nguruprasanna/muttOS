# MuttOS

A multi-tenant operating platform for Hindu mutts and religious institutions:
public website, sevas, donations, halls, finance, documents and WhatsApp-first
administration. The first community network is **Sri Rayaru Mutt Network**
(`srirayaru.com/{location}`). The core stays generic: rituals, calendars, seva
rules, tax status and governance are tenant configuration, never hard-coded.

> **Status: Phase F (halls and rooms).**
> - Halls and guest rooms: sessions or nights, deposit, cancellation policy, closed
>   dates, online booking with payment, office and phone bookings. Double booking is
>   refused by the database (tested with 24 simultaneous requests).
> - Phase E: devotees pay the mutt directly: UPI by the mutt's own QR code (every plan), or the
>   mutt's own Razorpay / Cashfree account (paid plans). Signed webhooks, refunds,
>   bank-statement matching and nightly reconciliation.
> - Phase D: religious calendar, the seva catalogue and bookings, a 4-step counter,
>   donations, funds and campaigns, PDF receipts and reports.
> - Builds on Release 1: the AI Studio and its four website designs, and sign-in with
>   Google, Microsoft or an email code.
> Reports: [A](docs/phase-reports/phase-a.md) · [B](docs/phase-reports/phase-b.md) ·
> [C](docs/phase-reports/phase-c.md) · [Release 1](docs/phase-reports/release-1.md) ·
> [D](docs/phase-reports/phase-d.md) · [E](docs/phase-reports/phase-e.md) ·
> [F](docs/phase-reports/phase-f.md).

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
| **http://localhost:8000/saligramammutt/** (or http://saligramammutt.localhost:8000/) | **showcase:** Sri Raghavendra Swamy Mutt, Saligramam (Chennai), built by the team from public facts only. Mutt admin `owner@saligramammutt.example.test`, website editor `editor@saligramammutt.example.test` |

Useful places:

- **`/studio/`: the platform console and AI Studio** (`platform-admin@example.test` or
  `team@example.test`). Use **Add a mutt with AI**, describe the mutt, and compare the
  four designs. See [docs/studio.md](docs/studio.md)
- `/{slug}/manage/counter/`: **the counter**: mobile number → devotee → seva or
  donation → payment → receipt (`seva-operator@sample-bengaluru.example.test`). Also
  Seva bookings, Sevas, Calendar, Donations, Funds & campaigns, Reports and Receipts &
  tax in the mutt console. See [docs/temple-services.md](docs/temple-services.md)
- `/{slug}/sevas/`, `/{slug}/calendar/`, `/{slug}/donate/`: public sevas (free sevas
  bookable online), festivals and campaigns
- `/{slug}/manage/media/`: **Photos & videos** for mutt admins: upload photos, share
  YouTube links, choose the cover photo
- `/register/`: self-registration (off by default; `SELF_REGISTRATION_ENABLED`)
- `/{slug}/manage/`: mutt dashboard, with "Edit website" leading to Wagtail at `/cms/`
- **See a sample website:** http://localhost:8000/sample-bengaluru/ (Divya template,
  sample photos).
- `/platform/plans/`: storage plans (server storage per plan), as `platform-admin@example.test`
- `/{slug}/manage/files/` and `/{slug}/manage/integrations/`: Files area and Google
  Drive connection. Locally this is a **simulated** Drive, so no Google account is
  needed.
- `/field/`: field volunteers (`field-volunteer@example.test`)
- `/platform/verification/`: verification queue (`platform-admin@example.test`)

Sign in at `/accounts/login/` with **Continue with Google / Microsoft** (simulated
locally: type any seeded address) or with any seeded **email** address, for example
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
- [Platform console and AI Studio](docs/studio.md)
- [Temple services: calendar, sevas, donations, receipts](docs/temple-services.md)
- [Payments: UPI, Razorpay, Cashfree, refunds, reconciliation](docs/payments.md)
- [Halls and rooms: reservations, deposits, cancellation](docs/reservations.md)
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
