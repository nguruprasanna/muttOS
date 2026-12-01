"""Issue, void and render receipts.

Numbers are gapless per mutt per Indian financial year: the sequence row is locked
for the rest of the transaction that issues the receipt.
"""

from __future__ import annotations

import io
from datetime import datetime
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.audit import service as audit
from apps.core.money import format_inr
from apps.documents.folders import financial_year
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant

from .models import Receipt, ReceiptKind, ReceiptSequence


def _next_number(tenant: Tenant, when: datetime) -> tuple[str, int, str]:
    fy = financial_year(timezone.localtime(when).date())
    sequence, _created = ReceiptSequence.objects.select_for_update().get_or_create(
        financial_year=fy
    )
    sequence.last_number += 1
    sequence.save(update_fields=["last_number"])
    return f"{fy}/{sequence.last_number:05d}", sequence.last_number, fy


def _issue(tenant: Tenant, **fields: Any) -> Receipt:
    when = fields.pop("issued_at", None) or timezone.now()
    number, seq, fy = _next_number(tenant, when)
    receipt = Receipt.objects.create(
        number=number, sequence=seq, financial_year=fy, issued_at=when, **fields
    )
    transaction.on_commit(lambda: _after_issue(receipt.pk, tenant.pk))
    return receipt


def _after_issue(receipt_id: Any, tenant_id: Any) -> None:
    from .tasks import archive_receipt, email_receipt

    archive_receipt.delay(str(tenant_id), str(receipt_id))
    email_receipt.delay(str(tenant_id), str(receipt_id))


def issue_for_booking(booking: Any) -> Receipt:
    tenant = booking.tenant
    with tenant_context(tenant):
        description = f"{booking.seva_name} × {booking.quantity}"
        if booking.performed_for:
            description += f" – for {booking.performed_for}"
        description += f" – {booking.instance.date:%d %b %Y}"
        return _issue(
            tenant,
            kind=ReceiptKind.SEVA,
            booking=booking,
            payer_name=booking.devotee_name,
            description=description[:300],
            amount_paise=booking.amount_paise,
            payment_mode=booking.payment_mode,
            payment_reference=booking.payment_reference,
            issued_at=booking.paid_at or timezone.now(),
            tax_statement="",  # seva/service payments: no 80G statement
        )


def issue_for_reservation(reservation: Any) -> Receipt:
    """Rent and the refundable deposit, shown separately on the receipt."""
    tenant = reservation.tenant
    with tenant_context(tenant):
        description = f"{reservation.resource_name} – {reservation.when}"
        if reservation.occasion:
            description += f" – {reservation.occasion}"
        description += f". Rent {format_inr(reservation.rent_paise)}"
        if reservation.deposit_paise:
            description += f" + refundable deposit {format_inr(reservation.deposit_paise)}"
        return _issue(
            tenant,
            kind=ReceiptKind.RESOURCE,
            reservation=reservation,
            payer_name=reservation.contact_name,
            description=description[:300],
            amount_paise=reservation.amount_paise,
            payment_mode=reservation.payment_mode,
            payment_reference=reservation.payment_reference,
            issued_at=reservation.paid_at or timezone.now(),
            tax_statement="",  # rent: no 80G statement
        )


def tax_statement_for(donation: Any, profile: Any) -> str:
    """Text printed about 80G, decided ONLY by the mutt's recorded configuration:
    the profile must be APPROVED with a URN and valid on the day, the fund must be
    marked eligible by the accountant, and the donation must not be foreign."""
    day = timezone.localtime(donation.received_at).date()
    if donation.is_foreign_contribution or not donation.fund.eligible_80g:
        return ""
    if profile is None or not profile.g80_valid_on(day):
        return ""
    validity = ""
    if profile.g80_valid_from or profile.g80_valid_to:
        start = f"{profile.g80_valid_from:%d %b %Y}" if profile.g80_valid_from else "…"
        end = f"{profile.g80_valid_to:%d %b %Y}" if profile.g80_valid_to else "…"
        validity = f", valid {start} to {end}"
    parts = [
        "80G: the mutt has recorded approval under section 80G of the Income-tax Act "
        f"(URN {profile.g80_urn}{validity}).",
    ]
    if profile.pan:
        parts.append(f"PAN of the mutt: {profile.pan}.")
    if donation.donor_pan:
        parts.append(f"Donor PAN: {donation.donor_pan}.")
    return " ".join(parts)


def issue_for_donation(donation: Any, profile: Any) -> Receipt:
    tenant = donation.tenant
    with tenant_context(tenant):
        description = f"Donation – {donation.fund.name}"
        if donation.campaign_id:
            description += f" – {donation.campaign.title}"
        return _issue(
            tenant,
            kind=ReceiptKind.DONATION,
            donation=donation,
            payer_name=donation.donor_name,
            description=description[:300],
            amount_paise=donation.amount_paise,
            payment_mode=donation.payment_mode,
            payment_reference=donation.payment_reference,
            issued_at=donation.received_at,
            tax_statement=tax_statement_for(donation, profile),
        )


def void(receipt: Receipt, *, reason: str, actor: Any) -> None:
    with tenant_context(receipt.tenant):
        receipt.void, receipt.void_reason = True, reason[:200]
        receipt.save(update_fields=["void", "void_reason"])
    audit.record("receipt.voided", tenant=receipt.tenant, actor=actor, obj=receipt, metadata={})


# --- PDF ----------------------------------------------------------------------------------


def _pdf_text(value: str) -> str:
    """The built-in PDF fonts cover Latin text only. Other scripts are replaced so the
    PDF never shows broken boxes; the web receipt shows the original text."""
    out = []
    for ch in value or "":
        out.append(ch if ord(ch) < 0x250 or ch in "–—‘’“”•" else "?")
    return "".join(out).replace("₹", "INR ")


def render_pdf(
    receipt: Receipt, *, mutt_name: str, legal_name: str = "", footer: str = ""
) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A5
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    width, height = A5
    pdf = canvas.Canvas(buffer, pagesize=A5)
    pdf.setTitle(f"Receipt {receipt.number}")
    pdf.setAuthor(_pdf_text(mutt_name))
    saffron = colors.HexColor("#b4410a")

    pdf.setFillColor(saffron)
    pdf.rect(0, height - 28 * mm, width, 28 * mm, stroke=0, fill=1)
    pdf.setFillColor(colors.white)
    pdf.setFont("Helvetica-Bold", 14)
    pdf.drawString(12 * mm, height - 13 * mm, _pdf_text(mutt_name)[:60])
    pdf.setFont("Helvetica", 9)
    if legal_name and legal_name != mutt_name:
        pdf.drawString(12 * mm, height - 19 * mm, _pdf_text(legal_name)[:80])
    pdf.drawRightString(width - 12 * mm, height - 13 * mm, "RECEIPT")
    pdf.drawRightString(width - 12 * mm, height - 19 * mm, receipt.number)

    y = height - 40 * mm
    pdf.setFillColor(colors.black)

    def row(label: str, value: str, bold: bool = False) -> None:
        nonlocal y
        pdf.setFont("Helvetica", 9)
        pdf.setFillColor(colors.HexColor("#6b5d4f"))
        pdf.drawString(12 * mm, y, label)
        pdf.setFillColor(colors.black)
        pdf.setFont("Helvetica-Bold" if bold else "Helvetica", 11 if bold else 10)
        pdf.drawString(45 * mm, y, _pdf_text(value)[:70])
        y -= 8 * mm

    row("Date", f"{timezone.localtime(receipt.issued_at):%d %b %Y, %I:%M %p}")
    row("Received from", receipt.payer_name)
    row("For", receipt.description)
    row("Amount", _pdf_text(format_inr(receipt.amount_paise)), bold=True)
    mode = receipt.payment_mode.replace("_", " ").title() or "-"
    if receipt.payment_reference:
        mode += f" (ref. {receipt.payment_reference})"
    row("Paid by", mode)

    if receipt.tax_statement:
        y -= 2 * mm
        text = pdf.beginText(12 * mm, y)
        text.setFont("Helvetica", 8.5)
        for line in _wrap(_pdf_text(receipt.tax_statement), 90):
            text.textLine(line)
            y -= 4.5 * mm
        pdf.drawText(text)
    if footer:
        pdf.setFont("Helvetica-Oblique", 8)
        pdf.setFillColor(colors.HexColor("#6b5d4f"))
        pdf.drawString(12 * mm, 18 * mm, _pdf_text(footer)[:110])
    pdf.setFont("Helvetica", 7.5)
    pdf.setFillColor(colors.HexColor("#8a7a6a"))
    pdf.drawString(12 * mm, 12 * mm, "Issued through the Sri Rayaru Mutt Network platform.")

    if receipt.void:
        pdf.saveState()
        pdf.setFillColor(colors.HexColor("#b91c1c"))
        pdf.setFont("Helvetica-Bold", 60)
        pdf.translate(width / 2, height / 2)
        pdf.rotate(30)
        pdf.drawCentredString(0, 0, "VOID")
        pdf.restoreState()
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _wrap(text: str, width: int) -> list[str]:
    lines, current = [], ""
    for word in text.split():
        if len(current) + len(word) + 1 > width:
            lines.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    if current:
        lines.append(current)
    return lines


def pdf_for(receipt: Receipt) -> bytes:
    from apps.donations.models import TaxProfile

    with tenant_context(receipt.tenant):
        profile = TaxProfile.objects.filter().first()
    return render_pdf(
        receipt,
        mutt_name=receipt.tenant.name,
        legal_name=profile.legal_name if profile else "",
        footer=profile.receipt_footer if profile else "",
    )
