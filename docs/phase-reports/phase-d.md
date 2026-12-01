# Phase D: Calendar, sevas, bookings, campaigns, donations, receipts (report)

- Date: 2026-12-01
- Branch: `release-1-ai-studio` (continuing after Release 1.2)
- Result: **all gates pass. Stopped before Phase E (payments).**

## Scope delivered

| Area | Delivered |
|---|---|
| Calendar | Tenant sources with priority (the mutt's own entries always win); entries with festival, tithi, nakshatra, paksha, masa, samvatsara, tags and sevas-allowed; CSV and ICS import; blackouts; public calendar page; the next festival feeds the home page. Nothing is calculated |
| Sevas | Catalogue with amount (free allowed), time, capacity, weekdays, booking window, online cut-off, validity dates, calendar and tag rules, presence, prasada by post, receipt note, online/counter flags, translations. Configurable booking details (gotra, nakshatra, …) |
| Bookings | `SevaInstance` capacity (row lock + CHECK constraint). Explicit state machine RESERVED → CONFIRMED → COMPLETED, plus CANCELLED and EXPIRED. Counter, phone (pay later) and website (free sevas) channels. Hourly expiry of unpaid reservations |
| Counter | Mobile → devotee → seva or donation → payment method → receipt, with large targets |
| Donations | Funds (general, restricted, 80G set by the accountant), campaigns with target and progress, donations with receipt, voids by accounts approval with reason |
| Tax / FCRA | `TaxProfile` recorded by the owner or accounts approval. 80G wording only when configured, valid and the fund is eligible; never on sevas or foreign money. Foreign contributions refused without a recorded FCRA basis (service + DB constraint) |
| Receipts | Gapless numbers per financial year, immutable snapshots, void, A5 PDF, devotee link `/r/<token>/`. Archived to `Finance/<FY>/Receipts` in the mutt's Drive or server, and emailed when an address is known (both in the background) |
| Reports | On-screen totals; CSV for daily collection, sevas, donations and campaigns (formula-safe, audited) |
| Public site | Sevas list and booking, calendar, donate and campaign pages; Sevas and Campaigns home sections; menu links appear only when there's content |
| Console | Today panel (today's sevas, unpaid reservations, donations today, coming festivals); Temple section in the sidebar, by role |
| RBAC | New capabilities `calendar.manage`, `campaign.manage`, `tax.configure` (owner + accounts approval only). The policy matrix test is updated deliberately |

## Gate results

```text
ruff / format / mypy   clean (235 files; 172 source files type-checked)
check-migrations       No changes detected
make test              653 passed
make test-e2e          7 passed (incl. counter → receipt → PDF, phone booking of a free seva;
                       axe on 20 staff pages and 9 public pages; no CSP violations)
live stack             receipts archived to the (simulated) Drive under Finance/2026-27/Receipts
```

Negative-permission and isolation tests cover:
- every Phase D page per role (owner, manager, counter, accounts entry and approval,
  auditor, editor);
- another mutt's staff;
- another mutt's booking, receipt and donation IDs;
- tampered or malformed IDs (no server errors);
- RLS on all 16 new tables (meta-test).

## Defects found and fixed during the phase

1. **`bulk_create` bypassed the tenant check.** Imported calendar dates and booking
   details had no tenant, and RLS rejected them. The tenant is now set explicitly.
2. **Public receipt links returned 404,** because RLS correctly hid receipts from
   visitors. Fixed with a narrow `SECURITY DEFINER` token→tenant function.
3. **Malformed IDs** in forms raised in UUID lookups (server error). They are now
   parsed safely (`as_uuid`).
4. **Accountants couldn't set a fund's 80G flag** without campaign rights. The 80G
   switches moved to the Receipts & tax page.
5. **The campaign form** built a tenant-scoped query at import time (system check
   crash). It is now set per request.
6. **The worker image lacked the new PDF library** after the dependency change; all
   images were rebuilt.
7. **The sidebar overflowed** on laptop screens once the Temple section was added. It
   now scrolls.

## Not in Phase D

- Online payments, refunds, settlement and reconciliation: Phase E.
- Indic fonts inside PDF receipts (D2).
- Several time slots per seva per day.

## Decisions

New: D1–D7 (80G wording, PDF fonts, numbering series, refunds, devotee data retention,
Panchanga import, seva rules). See [decisions-required.md](../decisions-required.md).
