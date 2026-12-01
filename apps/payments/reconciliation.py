"""Reconciliation: does what we recorded match the gateway and the bank?

Nightly (``payments.reconcile_all``), per mutt and gateway:
1. Catch missed webhooks: ask the gateway about recent unpaid orders.
2. Refresh refunds still in progress.
3. Fetch yesterday's payouts (settlements) and their per-payment lines; mark our
   payments SETTLED; anything that does not match becomes an exception.
4. Captured payments not paid out after ``PAYMENT_SETTLEMENT_GRACE_DAYS`` → exception.

Direct UPI is reconciled against the mutt's BANK STATEMENT (CSV export), imported by
the accounts team: credits whose UTR matches a devotee's claim confirm it; credits
nobody claimed can be linked to a booking or recorded as a donation by hand.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.audit import service as audit
from apps.core.ids import as_uuid
from apps.core.money import format_inr
from apps.identity.permissions import require_capability
from apps.identity.roles import Capability
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant

from . import services
from .models import (
    GATEWAYS,
    AttemptStatus,
    BankCredit,
    CreditSource,
    ExceptionKind,
    OrderStatus,
    Payment,
    PaymentAccount,
    PaymentAttempt,
    PaymentOrder,
    PaymentStatus,
    Provider,
    Purpose,
    Settlement,
    SettlementItem,
)
from .providers import for_account

logger = logging.getLogger("muttos.payments")
C = Capability


# --- Gateways --------------------------------------------------------------------------------


def reconcile(tenant: Tenant, *, day: date | None = None) -> dict[str, int]:
    day = day or timezone.localdate() - timedelta(days=1)
    stats = {"synced": 0, "settlements": 0, "exceptions_before": _open_count(tenant)}
    _sync_recent_orders(tenant)
    services.refresh_pending_refunds(tenant)
    ok = services.gateways_allowed(tenant)
    with tenant_context(tenant):
        accts = [
            a
            for a in PaymentAccount.objects.filter(provider__in=GATEWAYS)
            if services.usable(a, gateways_ok=ok or a.provider == Provider.MOCK)
        ]
    for account in accts:
        try:
            found = for_account(account).fetch_settlements(day)
        except Exception as exc:
            logger.warning("settlements for %s failed: %s", account.pk, type(exc).__name__)
            continue
        for settlement in found:
            _store_settlement(account, settlement)
            stats["settlements"] += 1
    _flag_unsettled(tenant)
    stats["exceptions"] = _open_count(tenant)
    return stats


def _open_count(tenant: Tenant) -> int:
    from .models import ReconciliationException

    with tenant_context(tenant):
        return ReconciliationException.objects.filter(status="OPEN").count()


def _sync_recent_orders(tenant: Tenant) -> None:
    since = timezone.now() - timedelta(days=3)
    with tenant_context(tenant):
        orders = list(
            PaymentOrder.objects.filter(
                created_at__gte=since,
                attempts__provider__in=GATEWAYS,
            )
            .exclude(status=OrderStatus.PAID)
            .distinct()
        )
    for order in orders:
        services.sync_order(tenant, order)


def _store_settlement(account: PaymentAccount, ps: Any) -> None:
    tenant = account.tenant
    with transaction.atomic(), tenant_context(tenant):
        settlement, created = Settlement.objects.get_or_create(
            provider=account.provider,
            provider_settlement_id=ps.settlement_id,
            defaults={
                "utr": ps.utr,
                "amount_paise": ps.amount_paise,
                "fees_paise": ps.fees_paise,
                "tax_paise": ps.tax_paise,
                "settled_at": ps.settled_at,
            },
        )
        net = 0
        for line in ps.lines:
            payment = Payment.objects.filter(
                provider=account.provider, provider_payment_id=line.payment_id
            ).first()
            SettlementItem.objects.get_or_create(
                settlement=settlement,
                provider_payment_id=line.payment_id,
                kind=line.kind,
                defaults={
                    "payment": payment,
                    "amount_paise": line.amount_paise,
                    "fee_paise": line.fee_paise,
                    "tax_paise": line.tax_paise,
                },
            )
            sign = -1 if line.kind.startswith("refund") else 1
            net += sign * line.amount_paise - line.fee_paise - line.tax_paise
            if line.kind == "payment":
                if payment is None:
                    services._exception(
                        ExceptionKind.MISSING_INTERNAL,
                        key=f"{account.provider}:{line.payment_id}",
                        settlement=settlement,
                        detail=_("%(gw)s paid out %(id)s (%(amt)s), which is not recorded here.")
                        % {
                            "gw": account.get_provider_display(),
                            "id": line.payment_id,
                            "amt": format_inr(line.amount_paise),
                        },
                    )
                elif payment.settled_at is None:
                    payment.settled_at, payment.settlement = ps.settled_at, settlement
                    payment.save(update_fields=["settled_at", "settlement", "updated_at"])
        if ps.lines and net != ps.amount_paise:
            services._exception(
                ExceptionKind.SETTLEMENT_MISMATCH,
                key=f"{account.provider}:{ps.settlement_id}",
                settlement=settlement,
                detail=_(
                    "Payout %(id)s credited %(paid)s but its lines add up to %(net)s (after fees)."
                )
                % {
                    "id": ps.settlement_id,
                    "paid": format_inr(ps.amount_paise),
                    "net": format_inr(net),
                },
            )
    if created:
        audit.record(
            "payment.settlement_recorded",
            tenant=tenant,
            obj=settlement,
            metadata={"provider": account.provider, "amount_paise": ps.amount_paise},
        )


def _flag_unsettled(tenant: Tenant) -> None:
    cutoff = timezone.now() - timedelta(days=settings.PAYMENT_SETTLEMENT_GRACE_DAYS)
    with transaction.atomic(), tenant_context(tenant):
        for payment in Payment.objects.filter(
            provider__in=[Provider.RAZORPAY, Provider.CASHFREE, Provider.MOCK],
            status=PaymentStatus.CAPTURED,
            settled_at__isnull=True,
            captured_at__lt=cutoff,
        ).exclude(refunded_paise=models_f_amount()):
            services._exception(
                ExceptionKind.NOT_SETTLED,
                key=str(payment.pk),
                payment=payment,
                detail=_(
                    "%(gw)s payment %(id)s of %(amt)s has not reached the bank after %(n)s days."
                )
                % {
                    "gw": payment.get_provider_display(),
                    "id": payment.provider_payment_id,
                    "amt": format_inr(payment.amount_paise),
                    "n": settings.PAYMENT_SETTLEMENT_GRACE_DAYS,
                },
            )


def models_f_amount() -> Any:
    from django.db.models import F

    return F("amount_paise")


# --- Bank statements (direct UPI) ------------------------------------------------------------

MAX_STATEMENT_BYTES = 2 * 1024 * 1024
MAX_STATEMENT_ROWS = 5000
DATE_HEADERS = ("txn date", "transaction date", "tran date", "date", "value date", "posting date")
CREDIT_HEADERS = (
    "credit",
    "credit amount",
    "deposit",
    "deposits",
    "deposit amt",
    "cr amount",
    "amount (cr)",
    "cr",
)
AMOUNT_HEADERS = ("amount", "transaction amount", "amount (inr)")
TYPE_HEADERS = ("type", "cr/dr", "dr/cr", "transaction type", "debit/credit")
REF_HEADERS = (
    "utr",
    "utr no",
    "utr number",
    "ref no",
    "ref no.",
    "reference",
    "reference no",
    "chq/ref no",
    "chq / ref no.",
    "cheque/ref no",
    "transaction id",
    "rrn",
)
NARRATION_HEADERS = (
    "narration",
    "description",
    "particulars",
    "remarks",
    "transaction remarks",
    "details",
)
DATE_FORMATS = (
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%d/%m/%y",
    "%d-%m-%y",
    "%d.%m.%Y",
    "%Y-%m-%d",
    "%d-%b-%Y",
    "%d %b %Y",
    "%d-%b-%y",
    "%d %b %y",
    "%d/%b/%Y",
)
UTR_IN_TEXT = re.compile(r"(?<!\d)(\d{12})(?!\d)")


@dataclass
class ImportResult:
    added: int = 0
    duplicates: int = 0
    skipped: int = 0
    matched: int = 0
    confirmed_existing: int = 0
    first_day: date | None = None
    last_day: date | None = None
    problems: list[str] = field(default_factory=list)


def _norm(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().lower())


def _find(header: list[str], names: tuple[str, ...]) -> int | None:
    normalised = [_norm(h) for h in header]
    for name in names:
        if name in normalised:
            return normalised.index(name)
    return None


def _parse_date(value: str) -> date | None:
    value = (value or "").strip().split(" ")[0] if ":" in (value or "") else (value or "").strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def _parse_amount(value: str) -> int | None:
    cleaned = re.sub(r"[^\d.\-]", "", (value or "").replace(",", ""))
    if not cleaned or cleaned in ("-", "."):
        return None
    try:
        amount = Decimal(cleaned)
    except InvalidOperation:
        return None
    if amount <= 0:
        return None
    return int((amount * 100).quantize(Decimal("1")))


def parse_statement(data: bytes) -> tuple[list[dict[str, Any]], list[str]]:
    """Credits from a bank statement CSV. Banks differ, so the header row is found by
    its column names (Date, Credit/Deposit, Narration, Ref No/UTR…)."""
    text = None
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    rows = list(csv.reader(io.StringIO(text or "")))
    header_at = None
    for i, row in enumerate(rows[:40]):
        if _find(row, DATE_HEADERS) is not None and (
            _find(row, CREDIT_HEADERS) is not None or _find(row, AMOUNT_HEADERS) is not None
        ):
            header_at = i
            break
    if header_at is None:
        raise ValidationError(
            _("Could not find the column headings (Date, Credit/Deposit, Narration) in this file.")
        )
    header = rows[header_at]
    i_date = _find(header, DATE_HEADERS)
    i_credit = _find(header, CREDIT_HEADERS)
    i_amount = _find(header, AMOUNT_HEADERS)
    i_type = _find(header, TYPE_HEADERS)
    i_ref = _find(header, REF_HEADERS)
    i_text = _find(header, NARRATION_HEADERS)
    credits: list[dict[str, Any]] = []
    problems: list[str] = []
    body = rows[header_at + 1 :]
    if len(body) > MAX_STATEMENT_ROWS:
        raise ValidationError(
            _("Please import at most %(n)s rows at a time.") % {"n": MAX_STATEMENT_ROWS}
        )

    def cell(row: list[str], idx: int | None) -> str:
        return row[idx].strip() if idx is not None and idx < len(row) else ""

    for n, row in enumerate(body, start=header_at + 2):
        if not any(c.strip() for c in row):
            continue
        day = _parse_date(cell(row, i_date))
        if day is None:
            continue  # footer / opening-balance lines
        if i_credit is not None:
            amount = _parse_amount(cell(row, i_credit))
        else:
            kind = _norm(cell(row, i_type))
            amount = _parse_amount(cell(row, i_amount)) if kind.startswith("c") else None
        if amount is None:
            continue  # a debit
        narration = cell(row, i_text)[:300]
        ref = re.sub(r"\s+", "", cell(row, i_ref))
        if not re.fullmatch(r"\d{12}", ref):
            found = UTR_IN_TEXT.search(f"{ref} {narration}")
            ref = found.group(1) if found else ref[:40]
        credits.append(
            {"day": day, "amount": amount, "utr": ref[:40], "narration": narration, "line": n}
        )
    if not credits:
        problems.append(_("No credits were found in this file."))
    return credits, problems


@transaction.atomic
def import_statement(*, actor: Any, tenant: Tenant, upload: Any) -> ImportResult:
    require_capability(actor, tenant, C.PAYMENT_VERIFY)
    name = (getattr(upload, "name", "") or "").lower()
    if not name.endswith(".csv"):
        raise ValidationError(_("Please export the statement from net banking as a CSV file."))
    if (upload.size or 0) > MAX_STATEMENT_BYTES:
        raise ValidationError(_("The file is too large (maximum 2 MB)."))
    credits, problems = parse_statement(upload.read())
    result = ImportResult(problems=problems)
    batch = uuid.uuid4()
    with tenant_context(tenant):
        for c in credits:
            try:
                with transaction.atomic():
                    BankCredit.objects.create(
                        source=CreditSource.STATEMENT,
                        credited_on=c["day"],
                        amount_paise=c["amount"],
                        utr=c["utr"],
                        narration=c["narration"],
                        import_batch=batch,
                        added_by=actor,
                    )
                result.added += 1
            except IntegrityError:
                result.duplicates += 1
        if credits:
            result.first_day = min(c["day"] for c in credits)
            result.last_day = max(c["day"] for c in credits)
    matched, existing = auto_match(actor=actor, tenant=tenant)
    result.matched, result.confirmed_existing = matched, existing
    if result.first_day and result.last_day:
        _flag_missing_in_bank(tenant, result.first_day, result.last_day)
    audit.record(
        "payment.statement_imported",
        tenant=tenant,
        actor=actor,
        metadata={
            "added": result.added,
            "duplicates": result.duplicates,
            "matched": result.matched,
            "from": str(result.first_day),
            "to": str(result.last_day),
        },
    )
    return result


def auto_match(*, actor: Any, tenant: Tenant) -> tuple[int, int]:
    """Credits whose UTR and amount match (a) a devotee's UPI claim → that claim is
    verified; (b) an already-verified UPI payment → the bank confirms it."""
    matched = existing = 0
    with tenant_context(tenant):
        open_credits = list(
            BankCredit.objects.filter(payment__isnull=True, ignored=False).exclude(utr="")
        )
    for credit in open_credits:
        with tenant_context(tenant):
            payment = Payment.objects.filter(
                provider=Provider.UPI_DIRECT, provider_payment_id=f"UTR:{credit.utr}"
            ).first()
            if payment is not None:
                if payment.amount_paise == credit.amount_paise and not hasattr_credit(payment):
                    with transaction.atomic():
                        credit.payment = payment
                        credit.save(update_fields=["payment"])
                        Payment.objects.filter(pk=payment.pk).update(settled_at=timezone.now())
                    existing += 1
                continue
            claim = (
                PaymentAttempt.objects.select_related("order")
                .filter(
                    provider=Provider.UPI_DIRECT,
                    status=AttemptStatus.CLAIMED,
                    claimed_utr=credit.utr,
                    order__amount_paise=credit.amount_paise,
                )
                .first()
            )
        if claim is None:
            continue
        try:
            with transaction.atomic():
                payment = services.verify_claim(
                    actor=actor,
                    tenant=tenant,
                    attempt_id=claim.pk,
                    note=_("Matched with the bank statement"),
                )
                with tenant_context(tenant):
                    credit.payment = payment
                    credit.save(update_fields=["payment"])
                    Payment.objects.filter(pk=payment.pk).update(settled_at=timezone.now())
            matched += 1
        except ValidationError:
            continue
    return matched, existing


def hasattr_credit(payment: Payment) -> bool:
    return BankCredit.objects.filter(payment=payment).exists()


def _flag_missing_in_bank(tenant: Tenant, first: date, last: date) -> None:
    """Verified UPI payments in the statement's period that the bank never showed."""
    with transaction.atomic(), tenant_context(tenant):
        for payment in Payment.objects.filter(
            provider=Provider.UPI_DIRECT,
            status=PaymentStatus.CAPTURED,
            captured_at__date__gte=first,
            captured_at__date__lte=last - timedelta(days=1),  # same-day credits may post tomorrow
            bank_credit__isnull=True,
        ):
            services._exception(
                ExceptionKind.NOT_IN_BANK,
                key=str(payment.pk),
                payment=payment,
                order=payment.order,
                detail=_(
                    "UPI %(utr)s (%(amt)s) was marked received but is not in the bank statement."
                )
                % {"utr": payment.bank_reference, "amt": format_inr(payment.amount_paise)},
            )


@transaction.atomic
def add_credit(
    *,
    actor: Any,
    tenant: Tenant,
    credited_on: date,
    amount_paise: int,
    utr: str,
    narration: str = "",
) -> BankCredit:
    """A payment seen in the bank / UPI app that nobody claimed online."""
    require_capability(actor, tenant, C.PAYMENT_VERIFY)
    if amount_paise <= 0:
        raise ValidationError(_("The amount must be more than zero."))
    utr = re.sub(r"\s+", "", utr or "")[:40]
    if credited_on > timezone.localdate():
        raise ValidationError(_("The date cannot be in the future."))
    with tenant_context(tenant):
        try:
            with transaction.atomic():
                credit = BankCredit.objects.create(
                    source=CreditSource.MANUAL,
                    credited_on=credited_on,
                    amount_paise=amount_paise,
                    utr=utr,
                    narration=(narration or "").strip()[:300],
                    added_by=actor,
                )
        except IntegrityError as exc:
            raise ValidationError(_("This payment has already been entered.")) from exc
    audit.record(
        "payment.credit_added",
        tenant=tenant,
        actor=actor,
        obj=credit,
        metadata={"amount_paise": amount_paise},
    )
    return credit


@transaction.atomic
def link_credit(
    *,
    actor: Any,
    tenant: Tenant,
    credit_id: Any,
    order_reference: str = "",
    booking_id: Any = None,
    reservation_id: Any = None,
    fund: Any = None,
    donor_name: str = "",
    donor_phone: str = "",
) -> Payment:
    """Say what a bank credit was for: an order (by its reference code), a seva or hall
    booking waiting for payment (phone bookings), or a donation to a fund. The booking or
    donation is then confirmed with a receipt – the same path as every other payment."""
    require_capability(actor, tenant, C.PAYMENT_VERIFY)
    with tenant_context(tenant):
        credit = BankCredit.objects.select_for_update().filter(pk=as_uuid(credit_id)).first()
        if credit is None or credit.payment_id or credit.ignored:
            raise ValidationError(_("This bank entry is already dealt with."))
        if order_reference:
            order = (
                PaymentOrder.objects.select_for_update()
                .filter(reference=order_reference.strip().upper())
                .first()
            )
            if order is None:
                raise ValidationError(_("No payment with that reference code."))
        elif booking_id:
            from apps.sevas.models import SevaBooking

            booking = SevaBooking.objects.filter(pk=as_uuid(booking_id), status="RESERVED").first()
            if booking is None:
                raise ValidationError(_("That booking is not waiting for payment."))
            order = PaymentOrder.objects.filter(booking=booking).first()
            if order is None:
                order = services._new_order(
                    tenant,
                    idempotency_key=f"booking:{booking.pk}",
                    purpose=Purpose.SEVA,
                    booking=booking,
                    description=services.booking_description(booking),
                    amount_paise=booking.amount_paise,
                    payer_name=booking.devotee_name,
                    payer_phone=booking.devotee.phone,
                    payer_email=booking.devotee.email,
                    expires_at=timezone.now() + timedelta(days=1),
                )
        elif reservation_id:
            from apps.reservations.models import Reservation
            from apps.reservations.services import open_order

            reservation = Reservation.objects.filter(
                pk=as_uuid(reservation_id), status="RESERVED"
            ).first()
            if reservation is None:
                raise ValidationError(_("That booking is not waiting for payment."))
            order = open_order(reservation)
        elif fund is not None:
            order = _donation_order_offline(tenant, credit, fund, donor_name, donor_phone)
        else:
            raise ValidationError(_("Choose what this payment was for."))
        order = PaymentOrder.objects.select_for_update().get(pk=order.pk)
        claim = order.attempts.filter(
            provider=Provider.UPI_DIRECT, status=AttemptStatus.CLAIMED
        ).first()
        payment = services._record_direct(
            order,
            attempt=claim,
            utr=credit.utr,
            amount_paise=credit.amount_paise,
            actor=actor,
            provider_payment_id=f"UTR:{credit.utr}" if credit.utr else f"CREDIT:{credit.pk}",
        )
        if claim is not None and claim.claimed_utr == credit.utr:
            claim.status = AttemptStatus.VERIFIED
            claim.reviewed_by, claim.reviewed_at = actor, timezone.now()
            claim.save(update_fields=["status", "reviewed_by", "reviewed_at"])
        credit.payment = payment
        credit.save(update_fields=["payment"])
        Payment.objects.filter(pk=payment.pk).update(settled_at=timezone.now())
    audit.record(
        "payment.credit_linked",
        tenant=tenant,
        actor=actor,
        obj=payment,
        metadata={"order": order.reference, "amount_paise": credit.amount_paise},
    )
    return payment


def _donation_order_offline(
    tenant: Tenant, credit: BankCredit, fund: Any, name: str, phone: str
) -> PaymentOrder:
    if fund.tenant_id != tenant.pk or not fund.active:
        raise ValidationError(_("Choose one of this mutt's funds."))
    existing = PaymentOrder.objects.filter(idempotency_key=f"credit:{credit.pk}").first()
    if existing is not None:
        return existing
    return services._new_order(
        tenant,
        idempotency_key=f"credit:{credit.pk}",
        purpose=Purpose.DONATION,
        intent={"fund": str(fund.pk), "campaign": "", "pan": "", "show_name": False, "note": ""},
        description=(_("Donation – %(p)s") % {"p": fund.name})[:200],
        amount_paise=credit.amount_paise,
        payer_name=(name or "").strip()[:150] or _("Anonymous"),
        payer_phone=(phone or "").strip()[:20],
        expires_at=timezone.now() + timedelta(days=1),
    )


@transaction.atomic
def ignore_credit(*, actor: Any, tenant: Tenant, credit_id: Any) -> None:
    """Not a devotee payment (interest, transfers between the mutt's accounts…)."""
    require_capability(actor, tenant, C.PAYMENT_VERIFY)
    with tenant_context(tenant):
        updated = BankCredit.objects.filter(pk=as_uuid(credit_id), payment__isnull=True).update(
            ignored=True
        )
    if not updated:
        raise ValidationError(_("This bank entry is already dealt with."))
    audit.record(
        "payment.credit_ignored", tenant=tenant, actor=actor, metadata={"credit": str(credit_id)}
    )
