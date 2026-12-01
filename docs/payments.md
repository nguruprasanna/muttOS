# Payments (Phase E)

Devotees pay **the mutt directly**. The platform never receives or holds a mutt's
money (blueprint: "each tenant is onboarded as its own merchant"). There are three
ways to pay:

| Method | Plan | How money moves | Who confirms it |
|---|---|---|---|
| **UPI to the mutt's own account** (QR code / UPI ID) | Every plan | Devotee's UPI app → mutt's bank | The accounts team, against the bank (one click, or by importing the bank statement) |
| **Razorpay** (the mutt's own merchant account) | Paid plans (`allow_gateways`) | Razorpay → mutt's bank (settlement) | A signed Razorpay webhook, or a server-side API fetch |
| **Cashfree** (the mutt's own merchant account) | Paid plans | Cashfree → mutt's bank | A signed Cashfree webhook, or a server-side API fetch |
| Test gateway (`MOCK`) | Development only | Nothing moves | Signed webhook from the built-in test checkout page |

A booking or donation is **never** confirmed because the devotee's browser came back
from a payment page. Only a signed webhook, a server-to-server fetch, or a person with
`payment.verify` can confirm money.

## Devotee flow

1. Website booking of a **paid** seva → booking `RESERVED` with a hold
   (`PAYMENT_HOLD_MINUTES`, default 30) → a `PaymentOrder` with an 8-character
   reference (no 0/O/1/I/L) → `/<mutt>/pay/<token>/`.
2. The pay page offers the methods the mutt has switched on:
   - **UPI:** the mutt's uploaded QR picture. Optionally, a QR with the amount
     filled in, generated from the UPI ID (NPCI `upi://pay` link). An "Open my UPI
     app" link on phones. The devotee enters the 12-digit UTR. That only *claims*
     payment. The place is kept (no expiry) until the accounts team checks.
   - **Gateway:** a POST creates a hosted **Payment Link** (Razorpay or Cashfree), and
     the browser is redirected there. No gateway script runs on our pages; the pay
     page's CSP allows only form posts to the gateway hosts.
3. Back at `/pay/<token>/return/` we **ask the gateway** what happened; the webhook
   usually arrives first anyway.
4. Once money is confirmed: booking `CONFIRMED` + receipt (emailed and archived, as in
   Phase D). For a donation, the `Donation` row is created only now, from the
   order's stored intent (fund, campaign, PAN, show-name).

Online donations are domestic only. The donor ticks "from my own funds in India (not
a foreign contribution)"; see decision E4.

## Accounts team (console → Payments)

| Tab | What it does | Capability |
|---|---|---|
| To check | UPI claims (UTR, amount, reference) → **Received** / **Not received** | `payment.verify` |
| Bank | Import the bank statement CSV (header row found automatically; UTRs read from the reference column or narration). Credits matching a claim are confirmed automatically. Unclaimed credits can be linked to an order reference, a seva booking waiting for payment (phone bookings), or recorded as a donation, or marked "not a devotee payment" | `payment.verify` |
| All payments & refunds | Every payment; "refunds due" for cancelled paid bookings; refund form | view: verify/finance; refund: `finance.approve` |
| Needs attention | Reconciliation exceptions; "Check with gateways now" | resolve: `finance.approve` |
| Settings | UPI ID / QR / amount-QR; Razorpay and Cashfree keys (write-only), test or live mode, webhook URL to paste into the gateway | `payment.configure` (owner + accounts approval) |

Changing payment settings needs a sign-in within the last 15 minutes. Every change
is emailed to all owners and accounts approvers, so one compromised account cannot
silently redirect devotees' money.

## Models and states

- `PaymentAccount`: one per mutt per provider. Secrets are Fernet-encrypted and bound
  to `tenant:<id>:payment:<account>:<field>`.
- `PaymentOrder`: `ORDER_CREATED → PAYMENT_PENDING → PAID`, or `EXPIRED`.
  Purpose `SEVA`, `DONATION` or `RESOURCE` (a hall / room booking, Phase F: see
  [reservations.md](reservations.md)).
  `amount_paise > 0`, `currency = 'INR'` (CHECK). Unique reference and idempotency
  key per mutt.
- `PaymentAttempt`: a gateway checkout or a UPI claim (`STARTED`, `CLAIMED`,
  `VERIFIED`, `REJECTED`, `CLOSED`).
- `Payment`: the provider's truth. Status only moves forward:
  `PAYMENT_PENDING → PAYMENT_FAILED → PAYMENT_CAPTURED`. A late success after a
  failure is accepted; nothing moves a capture back. Unique per
  `(tenant, provider, provider_payment_id)`; for direct UPI the id is `UTR:<utr>`, so
  a UTR can pay for only one thing. `refunded_paise ≤ amount_paise` (CHECK).
- `PaymentWebhook`: the raw body, its hash and the signature headers, stored
  **before** processing. A database trigger refuses any change to the raw columns and
  any delete. The event id is unique **among verified events only**, so a forged
  request cannot reserve the id of a real event.
- `Refund`: `PENDING → PROCESSED` or `FAILED`. Our own idempotency key is unique; it
  is sent to Razorpay (`X-Refund-Idempotency`) and Cashfree (`refund_id`).
- `Settlement`, `SettlementItem`: gateway payouts and their per-payment lines.
- `BankCredit`: a credit on the mutt's bank statement (import or hand entry).
- `ReconciliationException`: `AMOUNT_MISMATCH`, `DUPLICATE_PAYMENT`,
  `PAID_AFTER_EXPIRY`, `MISSING_INTERNAL`, `NOT_SETTLED`, `SETTLEMENT_MISMATCH`,
  `REFUND_FAILED`, `NOT_IN_BANK`. Unique per kind and key, so nightly runs never
  duplicate them.

Mapping to the blueprint's internal states:
- `ORDER_CREATED` and `PAYMENT_PENDING` are order statuses.
- `PAYMENT_CAPTURED` and `PAYMENT_FAILED` are payment statuses.
- `REFUND_PENDING` and `REFUNDED` come from the refund rows (`refunded_paise`).
- `SETTLED` means `settled_at` is set.
- `RECONCILIATION_EXCEPTION` means an open exception exists.

## Idempotency and ordering (tested)

- The same webhook delivered 10 times → one payment, one receipt.
- Captured, then a stale "failed", then a stale "pending" → still captured.
- Failed, then captured → confirmed.
- A refund event that arrives before its payment is stored, marked "waiting", and
  applied by the 5-minute retry once the payment exists.
- A forged event with a real event id → `401`; it is stored unverified, and the
  genuine event still processes.
- Wrong amount → exception, the booking is not confirmed. A second payment for a paid
  order → exception (refund), one receipt.
- Paid after the hold lapsed → exception. Accounts approval may "Confirm" it only if a
  place is still free and the date hasn't passed.
- A refund double-submitted with the same key → one refund. Refunds can never exceed
  what was paid (service check + DB CHECK).

## Background jobs

| Task | When | Does |
|---|---|---|
| `payments.expire_holds` | every 5 min | Retries waiting webhooks. For each lapsed website hold, asks the gateway first (the payment may have succeeded), then expires the booking and frees the place. Holds with a UPI claim are kept |
| `payments.reconcile_all` | 02:30 nightly | Syncs recent unpaid gateway orders (missed webhooks), refreshes pending refunds, fetches yesterday's settlements and lines, marks payments settled, flags mismatches and payments not paid out after `PAYMENT_SETTLEMENT_GRACE_DAYS` (5) |

## Gateway facts used (checked 2026-12-01)

**Razorpay**
- `POST /v1/payment_links` (paise, `reference_id`, `callback_url` with
  `callback_method=get`, `notify` off, `expire_by` at least 15 minutes ahead).
- Webhook `X-Razorpay-Signature` = hex HMAC-SHA256 of the raw body with the webhook
  secret. The `x-razorpay-event-id` header is used for de-duplication.
- Events used: `payment_link.paid`, `refund.processed`, `refund.failed`.
- Refund: `POST /v1/payments/{id}/refund` with `X-Refund-Idempotency`.
- Settlements: `GET /v1/settlements` and `/v1/settlements/recon/combined`.
- Docs:
  - <https://razorpay.com/docs/api/payments/payment-links/create-standard>
  - <https://razorpay.com/docs/webhooks/validate-test>
  - <https://razorpay.com/docs/api/refunds/create-normal>
  - <https://razorpay.com/docs/api/settlements/fetch-recon>

**Cashfree PG**
- Base URLs: `sandbox.cashfree.com/pg` and `api.cashfree.com/pg`, with
  `x-api-version: 2026-01-01`.
- `POST /links` (rupees with two decimals, converted exactly from paise,
  `link_meta.notify_url` per link).
- Webhook `x-webhook-signature` = base64 HMAC-SHA256 of timestamp + raw body, keyed
  with the client secret. `x-idempotency-key` (or the body hash) is used for
  de-duplication.
- Refund: `POST /orders/{CFPay_…}/refunds` with our `refund_id`.
- Settlements: `POST /settlements` and `/settlement/recon`.
- Docs:
  - <https://www.cashfree.com/docs/api-reference/payments/latest/payment-links/create>
  - <https://www.cashfree.com/docs/api-reference/payments/latest/webhooks/signature-verification>
  - <https://www.cashfree.com/docs/api-reference/payments/latest/refunds/create>
  - <https://www.cashfree.com/docs/api-reference/payments/latest/settlement-reconciliation/settlement-reconciliation>

Each mutt's Cashfree account must whitelist the platform domain (Cashfree dashboard →
Developers → Whitelisting).

## Sandbox testing

- Adapter tests replay recorded API shapes with `httpx.MockTransport`; no network is
  needed.
- To exercise the real Razorpay sandbox, set `RAZORPAY_SANDBOX_KEY_ID` and
  `RAZORPAY_SANDBOX_KEY_SECRET` (test keys only; never commit them) and run
  `pytest tests/unit/test_payment_providers.py`.
- Test UPI handles: Razorpay `success@razorpay` / `failure@razorpay`; Cashfree
  `testsuccess@gocash` / `testfailure@gocash`.
- Locally, the sample mutt has UPI (with a placeholder QR marked "NOT A REAL UPI QR")
  and the built-in test gateway switched on.

## Going live with a mutt (checklist)

1. The mutt opens its own Razorpay or Cashfree account (or uses its bank's merchant
   UPI QR). It is never the platform's account.
2. Assign a paid plan (Platform → Plans) if they will use a gateway.
3. The owner or accounts approver enters test keys, copies the webhook URL into the
   gateway dashboard, and makes one test payment.
4. Switch to live keys (Razorpay live keys must start `rzp_live_`).
5. Set `PAYMENTS_MOCK_ENABLED=False` (production refuses to start otherwise).
