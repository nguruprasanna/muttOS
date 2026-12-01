# Phase E: Payments (report)

- Date: 2026-12-01
- Branch: `release-1-ai-studio`
- Result: **all gates pass. Stopped before Phase F (reservations).**

## Product decisions applied

- **UPI by the mutt's own QR code** is the primary method, on every plan. Payments are
  linked to sevas and donations.
- **Razorpay and Cashfree** use the mutt's own merchant account and are enabled only
  on paid plans (`StoragePlan.allow_gateways`).
- The platform never holds money (ADR 0008).

## Scope delivered

| Area | Delivered |
|---|---|
| Abstraction | `GatewayProvider` interface: `create_order`, `get_payment`, `order_payments`, `refund`, `get_refund`, `verify_webhook`, `parse_webhook`, `fetch_settlements`. Provider-neutral reconciliation |
| Adapters | Mock (built-in test checkout, signed webhooks), **Razorpay** (Payment Links, hex HMAC, refund idempotency header, settlements + recon), **Cashfree** (Payment Links, base64 HMAC of timestamp+body, `refund_id`, settlements + recon). Hosted redirect only; no gateway JS on our pages |
| Models | `PaymentAccount`, `PaymentOrder`, `PaymentAttempt`, `Payment`, `PaymentWebhook` (immutable, DB trigger), `Refund`, `Settlement`, `SettlementItem`, `BankCredit`, `ReconciliationException`. INR-only and positive-amount CHECKs; unique provider ids; `refunded ≤ amount` |
| Website | Paid sevas bookable online with a 30-minute hold → pay page (mutt's QR, optional amount QR, "Open my UPI app", UTR claim, gateway buttons). Online donations to a fund or campaign, with an Indian-source declaration. Campaign pages link to give online |
| Accounts console | Payments → To check (UPI claims), Bank (statement CSV import with automatic matching; link credits to an order, a waiting booking or a donation), All payments & refunds (refunds due), Needs attention (exceptions, "check with gateways now"), Settings |
| Refunds | Partial/full, idempotent by key, booking must be cancelled first, donation refunds full only (voids the donation), direct UPI refunds record the UTR, failed refunds release the amount and raise an exception |
| Reconciliation | Missed-webhook sync (return page, 5-minute hold check, nightly), settlements → payments settled, mismatches, money not paid out after 5 days, verified UPI missing from the bank statement |
| Jobs | `payments.expire_holds` (5 min: retry waiting webhooks, expire lapsed holds after asking the gateway), `payments.reconcile_all` (02:30 nightly) |
| RBAC | `payment.configure` (owner + accounts approval), `payment.verify` (owner, manager, accounts entry, accounts approval). Refunds and exceptions: `finance.approve` |
| Seed | Sample Bengaluru: UPI on with a placeholder QR marked "NOT A REAL UPI QR", fictional UPI ID; test gateway on (development only) |

## Gate results

```text
ruff / format / mypy   clean (257 files; 185 source files type-checked)
check-migrations       No changes detected
make test              761 passed, 1 skipped (live Razorpay sandbox: needs test keys)
make test-e2e          8 passed, including: book paid seva → test gateway → signed
                       webhook → receipt (phone); UTR claim → accounts "Received" →
                       devotee sees confirmation; axe on 5 new staff pages; no CSP violations
live stack             full flow driven in a browser with screenshots (UPI claim, verify,
                       gateway, donation, settings)
```

The blueprint's required tests:
- **Duplicate webhook ×10:** one payment and one receipt.
- **Out-of-order events:** captured → stale failed → stale pending stays captured;
  failed → captured confirms; a refund before its payment is applied on retry.
- **Refunds are idempotent:** the same key twice gives one refund, also from the
  screen on a double submit.
- **Negative permissions:** counter, editor, auditor and manager roles are refused per
  action.
- **Tenant isolation:** another mutt's owner cannot verify; a signed event from mutt
  B naming mutt A's order changes nothing in A; RLS covers all 10 new tables.

## Defects found and fixed during the phase

1. **Row locks across optional joins** (`select_for_update` + `select_related` on a
   nullable FK) are refused by PostgreSQL. The locks now cover only their own rows.
2. **The web container stopped** after an auto-reload caught a half-saved settings
   file (the nightly schedule used `crontab` before its import). Restarted.
3. **The Phase D "Receipts & tax" page** had its funds form pasted into the page
   `<title>`. Fixed.
4. **The counter offered "Online payment"** as a cash-desk mode after the new mode was
   added. It is now excluded (test added).
5. **The Drive/plans doc** promised automatic plan billing in Phase E. That is not
   built; recorded as decision E9.

## Not in Phase E

- Billing mutts for their plan (E9).
- Real sandbox runs need each provider's test keys; adapters are tested against the
  recorded API shapes.
- Per-bank statement column mapping (E2).
- Payment for hall reservations and deposits: Phase F reuses `PaymentOrder` with a new
  purpose.

## Open decisions

See [decisions-required.md](../decisions-required.md) E1–E9 (amount QR, bank formats,
payment-aggregator classification, donation declaration, direct UPI refunds, receipts
of refunded sevas, gateway fees, hold time, plan billing) and the updated D4
(refunds).
