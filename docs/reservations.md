# Halls and rooms (Phase F)

One booking engine for everything a mutt lets out: a hall, guest rooms, an open space,
a vehicle or equipment. The mutt sets everything: sessions, rents, deposit, rules and
cancellation policy. Nothing about pricing or policy is hard-coded.

## Concepts

| Model | What it is |
|---|---|
| `Resource` | A hall, room, venue, vehicle or equipment. Holds capacity, facilities, deposit, how far ahead it can be booked (`advance_days`), the online notice period (`notice_hours`), rules text, and website/office switches. It is let **by session** (`SLOT`) or **by the night** (`NIGHT`: check-in / check-out time, rent per night, longest stay) |
| `ResourceSlot` | A session a hall is let for: name, from–to time, days of the week offered, and rent. Sessions may overlap (Morning 6–14, Evening 16–22:30, Full day 6–22:30). Booking one blocks every session it overlaps |
| `CancellationRule` | "Cancelled N or more days before → X % of the rent back". The largest N that applies wins; if none applies, no rent comes back |
| `ResourceBlackout` | Dates when a resource (or every resource) is not let, e.g. festivals or repairs |
| `Reservation` | One booking: a time range `[start, end)` on one resource, with snapshots of names and amounts, rent + deposit, state, channel, hold expiry, refund due, and deposit state |

Blueprint mapping:
- `ResourceType` is the `kind` field.
- `AvailabilityRule` and `ResourceRate` are combined in `ResourceSlot` (rooms use `nightly_rate_paise`).
- `Blackout` is `ResourceBlackout`.
- `ReservationHold` is a `RESERVED` reservation with `hold_expires_at`.
- `Deposit` is the reservation's deposit fields.
- `CancellationPolicy` is the set of `CancellationRule` rows.

## No double booking: guaranteed by the database

```sql
EXCLUDE USING gist (resource_id WITH =, period WITH &&)
  WHERE (status IN ('RESERVED', 'CONFIRMED', 'COMPLETED'))
```

`period` is a `tstzrange` with `[)` bounds, so back-to-back bookings (one ends at
14:00, the next starts at 14:00) do not clash. The `btree_gist` extension lets the
constraint compare the resource's uuid. It is a trusted extension, so the database
owner role creates it in the first migration.

The service checks for overlap first only to give a friendly message. Under a race,
the constraint decides: the losing insert gets an `IntegrityError`, which is turned
into "Sorry, that time has just been booked." A hold that lapses, or a booking that is
cancelled, leaves the constraint's condition, so the time is free again at once.

**Tested** (`tests/concurrency`, real parallel connections as the restricted app
role):
- 24 simultaneous bookings of one session give exactly one booking and one receipt.
- Morning and Full day racing each other give exactly one booking.
- Simultaneous phone holds give exactly one hold.
- A raw insert that skips the service is still refused.

## States

```text
RESERVED ──pay──> CONFIRMED ──after the event──> COMPLETED ──> deposit settled
   │                  │
   ├─hold lapses─> EXPIRED (time freed; a late payment can be reinstated if still free)
   └──────cancel──> CANCELLED (time freed; refund due per policy)
```

Transitions go only through `apps.reservations.services` (`_move` refuses anything
else). `REINSTATE` (EXPIRED → CONFIRMED) is allowed only for money that arrived late,
needs accounts approval, and is refused if the time has been taken or has passed.

Blueprint mapping:
- `AVAILABLE` means no occupying reservation.
- "Temporary hold" and "payment initiated" are `RESERVED` (plus the payment order's
  `ORDER_CREATED` / `PAYMENT_PENDING`).
- `CONFIRMED` and `COMPLETED` are states of their own.
- `HOLD_EXPIRED` is `EXPIRED`.
- `PAYMENT_FAILED` is the payment's own state; the hold stays until it lapses.
- `CANCELLED` is a state of its own.
- `REFUNDED` is a cancelled booking with `refund_due_paise = 0` and the refund rows in
  Payments.

## Channels

| Channel | Who | What happens |
|---|---|---|
| Office (`OFFICE`) | `reservation.operate` | Paid now (cash, UPI, card, cheque, bank) → confirmed and a receipt |
| Phone (`PHONE`) | `reservation.operate` | Held until a chosen date (at most 7 days, never past the start). Released at 8 pm that day if unpaid. The office can take the money, or make a **payment link** (UPI / gateway) to send to the devotee |
| Website (`WEBSITE`) | anyone | Held for `PAYMENT_HOLD_MINUTES` (30) while the devotee pays on the Phase E pay page. Needs a working payment method |
| Mutt's own use (`MUTT_USE`) | `reservation.manage` | Blocks the time without a charge or receipt |

The public page shows each day and session as "Free", "Booked" or why it is closed.
It never shows who booked.

## Money

- **Amount** = rent + refundable deposit (`CHECK amount = rent + deposit`).
- The receipt (kind `RESOURCE`) shows both: "Rent ₹8,000 + refundable deposit ₹5,000".
- **Online payment** reuses Phase E unchanged:
  - `PaymentOrder.purpose = RESOURCE`, one order per reservation;
  - UPI claim and verification, gateways, signed webhooks, the 5-minute check with the
    gateway before a hold lapses;
  - "paid after the hold lapsed" exceptions;
  - linking a bank credit to a held hall booking.
- **Cancellation**: `refund_quote` applies the policy (or everything back when the
  mutt cancels). The amount is stored as `refund_due_paise`. Accounts approval then
  refunds it:
  - online / UPI payments go through `payments.refund` with the fixed key
    `cancel-<id>`, so a double click is one refund;
  - office payments are recorded by hand with how the money was returned.
- **Deposit**:
  - after the booking is marked completed, accounts approval returns it, less anything
    kept (with a reason);
  - online payments are refunded with the key `deposit-<id>`;
  - a generic refund of a completed booking is refused, so the deposit can only be
    returned once and only through this step.
- A confirmed booking must be cancelled before any refund.

## Permissions

| Action | Capability |
|---|---|
| See bookings, book at the office or by phone, take payment, payment link, mark completed | `reservation.operate` (counter, manager, owner) |
| Set up halls and rooms, sessions, policy, closed dates; block for the mutt's use; cancel | `reservation.manage` (manager, owner) |
| Refund a cancellation, settle the deposit, confirm a late payment | `finance.approve` (accounts approval, owner) |

## Plans

`StoragePlan.max_resources` limits how many halls or rooms can be **offered** at once
(empty = no limit). Migration `plans.0004` sets free plans to 1, as in the blueprint
("— or 1 hall"); paid plans have no limit. Resources that are switched off do not
count.

## Jobs

`reservations.expire_holds` runs every 5 minutes. For each lapsed hold it first asks
the gateway (the payment may have succeeded), keeps holds with a UPI claim being
checked, then expires the rest and frees the time.

## Reports

Reports → "Hall & room bookings (occupancy and rent)" CSV lists every booking in the
period, then bookings and rent per hall. The Reports page shows hall receipts
(including deposits) separately.

## Screens

- Website: `/<mutt>/halls/` and `/<mutt>/halls/<id>/` (free dates, rules, policy,
  book and pay). Linked from the site menu when a hall is offered.
- Console:
  - **Hall bookings**: week board, on hold / refunds due / deposits to return, the
    list, new booking, and the booking's page;
  - **Halls & rooms**: set-up and closed dates.
