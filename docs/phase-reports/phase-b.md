# Phase B: Public platform (report)

- Date: 2026-11-30
- Branch: `phase-b-public-platform`
- Result: **all gates pass. Stopped before Phase C.**

## Scope delivered

| Area | Delivered |
|---|---|
| Wagtail 8.1 | Page types: home (today / next important day, announcement, timings, visit & contact, main photo), About, Information, News list + article, Events list + event, Photo gallery. StreamField blocks; custom image/document models without global tags |
| Per-mutt sites | Created at registration: subtree, starter pages (About as a draft), media collection, editor and publisher groups, approval workflow. Wagtail's global stock groups and workflow removed |
| Routing | Tenant pages served from the tenant's own subtree in path (`/{slug}/…`) and host (`{slug}.{domain}/…`) modes. Page URLs follow the tenant slug, so a slug change moves the site with 301s. Wagtail's global serve view is never reachable |
| Translations | Per-mutt content languages, added as drafts, translated with Wagtail's Translate action (no machine translation). `/{slug}/{lang}/…` URLs and a language switcher |
| Wagtail multi-tenancy | Capability → group sync on role and suspension changes. Chooser/explorer hooks. Deny-by-default admin allowlist. OTP-only admin sign-in. Relaxed CSP only under `/cms/` |
| Registration | `/register/` (OTP-signed-in users) with an auto-generated web address. Mutt dashboard checklist: details → documents → send for verification → make live |
| Field onboarding | `/field/` for field volunteers: record a mutt with GPS from the phone, upload photos/documents, submit. Access ends at submission or handover |
| Verification | `/platform/verification/` queue and review page (audited access to private data), start review / verify / send back with reason / suspend / reinstate, hand over to the representative by email (decision T2) |
| Evidence | `TenantProfile` and `VerificationDocument` under RLS. Private storage with no public URL; extension, magic-byte and size validation; malware-scanner hook; audited attachment downloads |
| Tests | Wagtail admin isolation crawl, public site, onboarding, Playwright E2E with CSP watch, axe-core accessibility scan; E2E image and CI job |

## Gate results (clean volume, fresh build)

```text
migrate             173 migrations applied
seed                sample-bengaluru (PUBLISHED, sample content), sample-chennai (UNDER_REVIEW),
                    sample-udupi (DRAFT), sample-mysuru (field-onboarded DRAFT, no owner)
ruff / format       All checks passed / 118 files formatted
mypy                Success: no issues found in 82 source files
check-migrations    No changes detected
make test           386 passed (coverage 89 %)
make test-e2e       3 passed – register→verify→publish→visit; Wagtail publish with zero CSP
                    violations; axe: no serious/critical issues on 10 pages
                    (E2E stable: 6 consecutive full runs green after fixing one flaky step)
pip-audit           No known vulnerabilities (base, dev, e2e)
restore-test        4 RLS tables, 5 policies, trigger, functions; 72 tables match – PASSED
prod image          builds, runs as uid 10001
gitleaks            only the git-ignored local .env
live stack          public pages 200; unverified/field draft sites 404; 0 errors in web log
```

## Defects found and fixed during the phase

1. **Media permissions:** Wagtail authorises images and documents against its *base*
   models even when custom models are used. Our first grants targeted the custom
   models, so editors couldn't open their own photo library. The isolation suite
   caught this; provisioning now grants `wagtailimages`/`wagtaildocs` permissions.
2. **User model:** Wagtail's account and revision screens expect
   `first_name`/`last_name`. `display_name` was migrated to `first_name` (holding the
   full name when it doesn't split) plus an optional `last_name`.
3. **Vacuous API checks:** the explorer-API isolation checks were first written against
   a wrong URL that 404s for everyone, so they proved nothing. They now use the real
   endpoint (`/cms/api/explorer/<id>/`), and the positive test confirms it works for
   the mutt's own tree.
4. **Flaky E2E step:** Wagtail generates the page slug from keyboard/blur events, and
   Playwright's `fill()` doesn't reliably fire them. The test now types like a person
   and waits for the slug.
5. **Stale restore test:** `restore-test` compared the newest *old* backup against
   changed live data. It now always verifies a fresh backup.
6. E2E tests are excluded from collection where Playwright isn't installed.

## Not in Phase B (by plan)

- Phase C: Google Drive / S3 storage backends for media and evidence.
- Phase D: sevas, the religious calendar, donations and campaigns. Their home-page
  sections appear once those modules exist.
- Later: public site search, custom domains, UI-string translations (T9) and a real
  malware scanner (T8).

## Decisions

- T1 (partly) and T2 are now implemented.
- New open items: T8 (malware scanner), T9 (UI translations by humans), T10
  (evidence retention).

All are listed in [decisions-required.md](../decisions-required.md).
