# ADR 0009: One reservation engine, overlap prevented by a PostgreSQL exclusion constraint

- Status: accepted (Phase F, 2026-12-01)
- Deciders: product owner (Sri Rayaru team), engineering

## Context

The blueprint asks for halls and other bookable resources with:
- availability, deposits and cancellation policies;
- "absolute prevention of double booking";
- a temporary hold that expires automatically;
- a test that 20+ simultaneous requests for one slot give exactly one confirmed
  booking.

Mutts let halls by session (morning, evening, full day) and rooms by the night.
Mantralayam's own rules show how much these vary between institutions (advance
windows, online vs walk-in, deposits, cancellation).

## Decision

1. **One engine.** `Resource` serves halls, rooms, venues, vehicles and equipment. A
   reservation is a `tstzrange` on one resource. A hall's sessions and a room's
   check-in / check-out are just ways of computing that range.
2. **The database enforces no overlap.** An `ExclusionConstraint` (`btree_gist`) on
   `(resource =, period &&)` applies while a reservation is `RESERVED`, `CONFIRMED` or
   `COMPLETED`. Holds are rows in the same table, so a hold blocks the time exactly as
   a confirmed booking does. Expiring or cancelling frees it.

   No application lock, advisory lock or capacity counter is needed. The service's
   pre-check is only for the error message.
3. **Sessions may overlap** (Full day overlaps Morning and Evening). The range
   constraint handles this naturally; no "conflicts with" table is needed.
4. **Payments reuse Phase E.** The new purpose `RESOURCE` and `PaymentOrder.reservation`
   are added. The payment service treats a seva booking and a reservation the same way
   (`held(order)`); only the confirm / reinstate calls differ.
5. **Rent and deposit** are kept apart on the reservation and on the receipt. Deposit
   returns and cancellation refunds use fixed idempotency keys (`deposit-<id>`,
   `cancel-<id>`).
6. **No speculative models.** `ResourceType`, `AvailabilityRule`, `ResourceRate`,
   `ReservationHold` and `Deposit` from the blueprint's list are fields or states, not
   tables, until a real need appears.

## Consequences

- Double booking is impossible even for code that bypasses the service (tested with a
  raw insert).
- A room's check-out time must not be later than its check-in time (DB `CHECK`), so
  consecutive guests never clash.
- Long phone holds block the time; holds are limited to 7 days and expire
  automatically.
- Partial advance payments (e.g. 50 % now, the rest later) are not supported. The
  full rent and deposit are paid together (decision F1).
