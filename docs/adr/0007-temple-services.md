# ADR 0007: Temple services: tenant calendars, seva state machine, receipts

- Status: accepted
- Date: 2026-12-01

## Context

Phase D adds the operational core: a religious calendar, the seva catalogue and
bookings, donations and campaigns, and receipts. The blueprint says:
- never invent ritual, tax, FCRA or payment rules;
- keep state changes in services;
- store money as integers;
- guarantee invariants in the database.

Online payment arrives only in Phase E.

## Decision

- **Calendars are data, not calculations.**
  - The blueprint's ReligiousCalendar, Festival, TenantFestivalOverride and
    BlackoutRule ideas collapse into `CalendarSource` (with a priority),
    `ReligiousDate` and `BlackoutRule`.
  - The highest-priority active source wins for a date, and the mutt's own source is
    always highest. That expresses "tenant overrides always win" without a separate
    override table.
  - The `CALCULATED_PROVIDER` source kind exists, but nothing uses it, and its dates
    would be labelled not authoritative.
- **Seva schedule:**
  - a seva's usual time lives on the seva;
  - `SevaInstance` (one per seva per day) carries capacity, with a row lock plus a
    CHECK constraint (`booked ≤ capacity`);
  - there's no separate SevaSchedule model until a mutt needs several times per day.
- **Booking states** are an explicit transition table. `RESERVED` has a real consumer
  now: phone bookings paid later at the counter. Phase E will reuse it for online
  payments.
- **Donor = Devotee:** one record per mobile number per mutt. Donations snapshot the
  donor's name.
- **Receipts:**
  - a separate app;
  - gapless numbers per financial year using a locked sequence row;
  - immutable snapshots with void instead of delete;
  - an unguessable public token. Its tenant is resolved by a narrow `SECURITY DEFINER`
    function that returns only the tenant ID; the receipt itself is read under normal
    RLS.
- **Tax:**
  - `TaxProfile` and `Fund.eligible_80g` are recorded by the accountant
    (`tax.configure`: owner + accounts approval);
  - receipts print 80G wording only when that configuration allows it;
  - foreign contributions need a recorded FCRA basis (service check + DB constraint).
- **No online payments in Phase D.** The website books only free sevas, and the donate
  pages point to the counter.

## Consequences

- Phase E plugs payment in at `record_payment` and adds refunds for `refund_due`
  bookings.
- PDF receipts need an embedded Indic font for names in Kannada, Tamil or Telugu
  (decision D2).
- A mutt with several daily slots for one seva will need a schedule model later.

> Update (Phase E): online payment, refunds and reconciliation now exist; see
> [ADR 0008](0008-payments.md).
