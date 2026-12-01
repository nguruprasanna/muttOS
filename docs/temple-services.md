# Temple services: calendar, sevas, donations, campaigns, receipts (Phase D)

Everything here is tenant-owned (Row-Level Security on every table) and changes state
only through domain services:
- `apps.sevas.services` (SevaBookingService);
- `apps.donations.services` (DonationService);
- `apps.calendars.services`, `apps.campaigns.services`, `apps.receipts.services`.

Money is integer paise.

## Religious calendar (`apps.calendars`)

- **Never calculated by the platform.** A mutt enters its own dates, or imports
  CSV/ICS files such as its Panchanga.
- **Sources** have a priority. For any date, the entries of the highest-priority
  active source win. The mutt's own source ("Mutt calendar") has the highest priority,
  so **tenant overrides always win**. Imported calendars can be switched off.
- **Each entry** holds what its source says: festival, tithi, nakshatra, paksha, masa,
  samvatsara, tags (e.g. `Ekadashi`) and an optional "sevas allowed" yes/no.
- **CSV import:** columns `date, festival, tithi, nakshatra, paksha, masa, samvatsara,
  tags, seva_allowed, notes`. Dates are `YYYY-MM-DD` (also `DD-MM-YYYY` or
  `DD/MM/YYYY`). Re-importing under the same name replaces that source.
- **ICS import:** a minimal VEVENT reader (date + summary).
- **Blackouts:** date ranges with no bookings, for every seva or one seva.
- **Public calendar:** `/{slug}/calendar/` shows public entries, each with its source
  named. The next festival also fills the home page's "next important day" when none
  is set.

## Sevas (`apps.sevas`)

- **Catalogue (`seva.manage`):**
  - amount (0 = free), usual time and capacity per day;
  - days of the week, booking window and online cut-off;
  - offered-from/until dates;
  - calendar rules: skip "no sevas" days, and skip days with chosen tags;
  - presence required, prasada by post, a note printed on the receipt;
  - available online and/or at the counter;
  - names in other languages, written by hand (no machine translation).
- **Booking details ("sankalpa"):** configurable per mutt, as text, list or date fields,
  optional or required, for all sevas or one. Gotra and Nakshatra are added as optional
  defaults.
- **Capacity:** one `SevaInstance` per seva per day. The count of places is updated
  under a row lock and protected by a database check constraint, so the last place
  can't be sold twice.
- **State machine:**

  ```text
  RESERVED  → CONFIRMED | CANCELLED | EXPIRED
  CONFIRMED → COMPLETED | CANCELLED
  ```

  Any other transition is refused.
- **Channels:**

  | Channel | Who | What happens |
  |---|---|---|
  | `COUNTER` | `seva.operate` | Paid now (cash, UPI, card, cheque, bank transfer); CONFIRMED with a receipt |
  | `PHONE` | `seva.operate` | Place held; RESERVED until paid at the counter |
  | `WEBSITE` | Anyone | Free sevas are confirmed at once. Paid sevas are RESERVED for 30 minutes while the devotee pays (UPI or gateway, see [payments.md](payments.md)); without a payment method they show "Book at the mutt" |

  Payment is never inferred from a browser.
- **Cancelling (`seva.manage`)** frees the place. A paid booking is marked
  `refund_due` (refunded by the accounts team in Payments, see [payments.md](payments.md)) and its receipt stays valid.
- **Expiry:** unpaid reservations expire after their day (Celery beat, hourly).

## Counter (`/{slug}/manage/counter/`)

Mobile number → devotee (found, or created with name, optional gotra, nakshatra and
email) → seva or donation → payment method → receipt. That's about four interactions.
Targets are large and plain-language, with dates chosen from big day buttons (no tiny
calendars).

## Donations and campaigns (`apps.donations`, `apps.campaigns`)

- **Funds:**
  - a general fund is created automatically;
  - funds can be **restricted** to a purpose;
  - **80G-eligible** is set only by the accountant or owner (`tax.configure`, on the
    Receipts & tax page).
- **Campaigns:**
  - belong to a fund, with a target, dates, a story and a status
    (draft/active/closed);
  - an active campaign appears on `/{slug}/donate/` and `/{slug}/campaigns/<slug>/`
    with its progress;
  - donors are thanked by name only if they agreed.
- **Recording (`donation.record`)** issues a receipt. **Voiding** needs
  `finance.approve`: entry and approval are separate roles. It needs a reason and
  marks the receipt VOID.
- **Tax profile (`tax.configure`):** legal name, PAN, registration, 80G status, URN and
  validity, FCRA status and number, and receipt footer.
  - **A receipt mentions 80G only when all of these hold:** the profile says APPROVED
    with a URN and is valid on the day, the fund is marked eligible, and the donation
    isn't foreign. The wording states what the mutt recorded; it makes no legal
    conclusion.
  - **Seva payments never carry an 80G statement.**
  - **Foreign contributions are refused** unless an FCRA basis is recorded. This is
    enforced in the service and by a database constraint.
- **No online giving yet:** the public pages ask devotees to give at the counter.

## Receipts (`apps.receipts`)

- **Numbering:** gapless per mutt per Indian financial year (`2026-27/00001`), using
  a locked sequence row inside the issuing transaction. Unique constraints back this
  up.
- **Snapshot:** each receipt records the payer, the description, the amount, the
  payment method and the exact 80G statement printed. Receipts are voided, never
  edited or deleted.
- **PDF (A5, ReportLab):** downloadable by staff and through the devotee's unguessable
  link `/r/<token>/`, which is `noindex` and private.
  - Indian-script names appear correctly on the web receipt.
  - The built-in PDF fonts are Latin-only, so those letters are replaced in the PDF
    (decision D2).
- **After issue (Celery, never rolls back the sale):**
  - a PDF copy goes to the mutt's storage at `Finance/<FY>/Receipts` (their Google
    Drive or the server);
  - the receipt is emailed when the devotee gave an email address.

## Reports (`report.view`)

- **On screen:** totals by payment method and type for a date range.
- **CSV exports:** daily collection, seva bookings, donations, campaigns.
  - UTF-8 with BOM, so Excel shows Indian scripts correctly.
  - Cells that a spreadsheet could treat as a formula are neutralised.
  - Every export is audited.

## Who can do what

| Role | Counter | Bookings | Catalogue | Calendar | Donations list / void | Campaigns | Receipts & tax | Reports |
|---|---|---|---|---|---|---|---|---|
| Owner | ✓ | ✓ (cancel) | ✓ | ✓ | ✓ / ✓ | ✓ | ✓ | ✓ |
| Manager | ✓ | ✓ (cancel) | ✓ | ✓ | ✓ / – | ✓ | – | ✓ |
| Seva counter | ✓ | ✓ | – | – | – | – | – | – |
| Accounts – entry | donations | – | – | – | ✓ / – | – | – | ✓ |
| Accounts – approval | – | – | – | – | ✓ / ✓ | – | ✓ | ✓ |
| Auditor | – | – | – | – | ✓ (read) | – | – | ✓ |
| Website editor | – | – | – | – | – | – | – | – |
