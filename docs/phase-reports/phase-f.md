# Phase F: Reservations: halls and rooms (report)

- Date: 2026-12-01
- Branch: `release-1-ai-studio`
- Result: **all gates pass, including the concurrency gate. Stopped before Phase G
  (organisation).**

## Scope delivered

| Area | Delivered |
|---|---|
| Engine | One `Resource` model for halls, rooms, venues, vehicles and equipment. Let by **session** (`ResourceSlot`: time, days of the week, rent) or **by the night** (check-in/out, rent per night, longest stay). Capacity, facilities, rules text, advance window, online notice period |
| No double booking | PostgreSQL **exclusion constraint** (`btree_gist`) on `(resource =, period &&)` while `RESERVED`/`CONFIRMED`/`COMPLETED`. `[)` ranges allow back-to-back bookings. Overlapping sessions (Full day vs Morning) are handled by the same rule |
| Holds | Website: 30 minutes while paying. Phone: up to 7 days, released at 8 pm on the chosen day. Expired every 5 minutes (`reservations.expire_holds`) after asking the gateway first. A UPI claim keeps the hold until checked |
| Payment | Reuses Phase E: `PaymentOrder.purpose = RESOURCE`. UPI claim/verify, gateways, signed webhooks, the late-payment exception with reinstatement (only if the time is still free), and linking a bank credit to a held hall booking. Office payment; a **payment link** for phone holds |
| Deposit | Refundable deposit kept apart from rent (`amount = rent + deposit`, DB CHECK) and shown separately on the receipt. After completion, accounts approval returns it, less anything kept with a reason. Online payments are refunded with key `deposit-<id>`; a generic refund of a completed booking is refused |
| Cancellation | Per-resource policy (`CancellationRule`: N days before → X % of the rent). The deposit always comes back; everything comes back when the mutt cancels. `refund_due_paise` is recorded. Accounts approval refunds it (gateway/UPI with key `cancel-<id>`, or office money recorded by hand) |
| Closed dates | Per resource or all. Bookings already made on those dates are listed, not cancelled |
| Mutt's own use | Blocks the time with no charge or receipt (`reservation.manage`) |
| Website | `/<mutt>/halls/` and `/<mutt>/halls/<id>/`: free / booked / why closed for each day and session (never who booked), rules and policy, "I have read" consent, book and pay. Menu link when a hall is offered. Rate-limited |
| Console | **Hall bookings**: week board, on-hold / refunds-due / deposits-due counters, list by status, new booking (paid now / hold / mutt's use), and the booking's page (pay, payment link, complete, cancel with the policy amount, refund, settle the deposit). **Halls & rooms**: set-up, sessions, policy, closed dates. Payments pages show hall bookings |
| Receipts and reports | Receipt kind `RESOURCE` (`receipt_for_exactly_one_thing` extended). New CSV "Hall & room bookings (occupancy and rent)" with per-hall totals; the Reports page shows hall receipts |
| Plans | `StoragePlan.max_resources`: free plans may offer 1 hall or room (blueprint: "— or 1 hall"); paid plans have no limit |
| RBAC | Existing `reservation.operate` (counter, manager, owner) and `reservation.manage` (manager, owner). Money out (refunds, deposit, late payment) needs `finance.approve` |
| Seed | Sample Bengaluru: "Kalyana Mantapa (sample)" with Morning/Evening/Full day sessions, a SAMPLE deposit and policy, a guest room (switched off: free plan), and three sample bookings |

## Gate results

```text
ruff / format / mypy   clean (273 files; 182 source files type-checked)
check-migrations       No changes detected
make test              813 passed, 1 skipped (live Razorpay sandbox: needs test keys)
make test-concurrency  4 passed (part of make test)
make test-e2e          9 passed, including: owner sets up a hall → devotee (phone)
                       sees free dates → books → pays rent + deposit (test gateway)
                       → receipt → office cancels (policy 50 % + deposit) → refund
                       through the gateway; axe on 2 public + 6 staff hall pages;
                       no CSP violations
live stack             public hall page, mobile booking → pay page, week board,
                       booking page, set-up and reports screenshotted; no console errors
```

The blueprint's gates for this phase:
- **Concurrency (gate 3):** 24 simultaneous requests for one hall session give exactly
  one booking and one receipt. Each request has its own DB connection, as the
  restricted runtime role. Also tested:
  - Morning vs Full day racing;
  - simultaneous phone holds;
  - a raw insert that bypasses the service is still refused.
- **Second E2E flow (gate 12):** create hall → availability → reserve → pay deposit →
  confirm → cancellation/refund.
- **Negative permissions:**
  - editor, auditor, accounts-entry and accounts-approval cannot book;
  - counter staff cannot cancel, set up, refund or settle the deposit;
  - the manager cannot refund.
- **Tenant isolation:** RLS on the 5 new tables. Another mutt cannot book this mutt's
  hall or open its pages. A signed webhook from mutt B naming mutt A's hall order
  changes nothing.
- **Idempotency:** a double-clicked cancellation refund gives one refund. The deposit
  can be settled only once. Repeated gateway webhooks give one receipt.

## Defects found and fixed during the phase

1. **Receipt emails for hall bookings** failed in the background job: the receipt's
   booking was read outside the mutt's context. It is now loaded with the receipt.
2. **A double-clicked cancellation refund** showed an error the second time. It now
   returns the same refund.
3. **The booking page's cancel form** floated over the policy panel; it now opens in
   place. The payment method showed "Upi"; it now shows "UPI".
4. **The AI Studio browser test deadlocked intermittently** (this predates Phase F).
   A preview request was still running while the test database was being cleaned. The
   test now closes its browser first.

## Not in Phase F

- Part / advance payments (F1); GST on rent (F2); a separate deposit voucher (F3).
- Devotee self-cancellation online (F5); ID proof for rooms (F6).
- Showing halls on the home page itself (they are reached from the menu).

## Open decisions

See [decisions-required.md](../decisions-required.md) F1–F8. The product owner
answered them on 2026-12-01; the changes are planned for a later phase:
- booking request → offline confirmation by the mutt → payment request (full or
  partial);
- a GST flag per mutt;
- a separate deposit receipt;
- devotee cancellation later;
- identity proof offline;
- phone holds of 3 days normally, 7 at most.
