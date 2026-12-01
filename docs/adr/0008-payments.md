# ADR 0008: Payments: direct UPI first, the mutt's own gateway account, hosted links

- Status: accepted (Phase E, 2026-12-01)
- Deciders: product owner (Sri Rayaru team), engineering

## Context

The blueprint asks for:
- a `PaymentProvider` abstraction with a mock provider;
- webhook verification, an immutable raw-event record, idempotency, out-of-order
  safety, refunds and reconciliation;
- one sandbox adapter.

It also states that the platform must not collect mutts' money into its own account.

The product owner chose:
- **UPI by the mutt's own QR code** as the primary method, with the ability to link
  payments to sevas and donations;
- **Razorpay and Cashfree** as gateways, enabled only for paid accounts.

## Decision

1. **Direct UPI is not a gateway.** Money goes straight to the mutt's bank, and a
   devotee's UTR only *claims* payment. Confirmation comes from a person with
   `payment.verify`, or from a bank-statement import that matches UTR and amount.
   Unclaimed credits are linked by hand to an order, a waiting booking or a donation.
   Every path then runs the same `_handle_captured` code.
2. **Gateways use the mutt's own merchant account**, with credentials encrypted per
   row. Plans carry an `allow_gateways` flag (on for paid plans). When a plan lapses,
   gateways switch off and UPI keeps working.
3. **Hosted Payment Links, not embedded checkout scripts.** Both Razorpay and
   Cashfree offer a redirect-only flow. Keeping third-party JavaScript off our pages
   preserves the strict CSP. Only the pay page widens `form-action` to the two
   gateway hosts.
4. **Provider truth is monotonic** (`PENDING < FAILED < CAPTURED`). Business effects
   (confirm booking, record donation) happen once, guarded by row locks, unique
   provider ids, `fulfilled` and the existing OneToOne receipt constraints.
5. **Anything that doesn't fit becomes a `ReconciliationException`.** This covers
   wrong amount, double payment, payment after the hold lapsed, payouts that don't add
   up, and money never paid out. Nothing is forced through.
6. **Raw webhooks are evidence.** They are stored before processing; a DB trigger
   blocks updates to raw columns and blocks deletes. The event id is unique among
   verified events only.

## Consequences

- Small mutts get online seva booking and giving at zero gateway cost. The price is a
  daily manual check, which the statement import makes quick.
- Bank CSV formats vary. The parser finds headers by common names; unusual banks may
  need a mapping (decision E2).
- The amount-filled QR is generated from the UPI ID. Some personal or non-merchant
  UPI IDs may not accept it, so it is off by default and the mutt's own QR is always
  shown (decision E1).
- A gateway outage or a missed webhook is covered by the return-page sync, the
  5-minute hold check and the nightly reconciliation.
