"""After a receipt is issued: keep a PDF copy in the mutt's storage, and email the
devotee if an address is known. Failures here never undo the booking or donation."""

from __future__ import annotations

import logging
from typing import Any

from celery import shared_task
from django.conf import settings
from django.core.mail import EmailMessage

from apps.core.context import job_id_var, source_var
from apps.documents.backends.base import StorageError, StorageTemporaryError
from apps.documents.tasks import retry_countdown
from apps.plans.services import QuotaError
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant

from .models import Receipt

logger = logging.getLogger("muttos.receipts")
MAX_RETRIES = 5


def _load(tenant_id: str, receipt_id: str) -> tuple[Tenant, Receipt | None]:
    tenant = Tenant.objects.get(pk=tenant_id)
    with tenant_context(tenant):
        receipt = (
            Receipt.objects.select_related(
                "booking__devotee", "donation__devotee", "reservation__devotee"
            )
            .filter(pk=receipt_id)
            .first()
        )
    return tenant, receipt


@shared_task(
    bind=True, name="receipts.archive", max_retries=MAX_RETRIES, acks_late=True, ignore_result=True
)
def archive_receipt(self: Any, tenant_id: str, receipt_id: str) -> str:
    from apps.documents.models import FileSource
    from apps.documents.services import store_file

    from .services import pdf_for

    tokens = job_id_var.set(self.request.id or ""), source_var.set("SYSTEM")
    try:
        tenant, receipt = _load(tenant_id, receipt_id)
        if receipt is None:
            return "gone"
        try:
            stored = store_file(
                tenant=tenant,
                folder_key="finance_receipts",
                name=f"Receipt {receipt.number.replace('/', '-')}.pdf",
                content=pdf_for(receipt),
                mime_type="application/pdf",
                source=FileSource.SYSTEM,
                owner_type="receipts.receipt",
                owner_id=str(receipt.pk),
                day=receipt.issued_at.date(),
            )
        except StorageTemporaryError as exc:
            if self.request.retries >= self.max_retries:
                return "failed"
            raise self.retry(exc=exc, countdown=retry_countdown(self.request.retries)) from exc
        except (StorageError, QuotaError):
            return "failed"
        with tenant_context(tenant):
            Receipt.objects.filter(pk=receipt.pk).update(stored_file=stored)
        return "stored"
    finally:
        job_id_var.reset(tokens[0])
        source_var.reset(tokens[1])


@shared_task(bind=True, name="receipts.email", max_retries=3, acks_late=True, ignore_result=True)
def email_receipt(self: Any, tenant_id: str, receipt_id: str) -> str:
    from .services import pdf_for

    tenant, receipt = _load(tenant_id, receipt_id)
    if receipt is None:
        return "gone"
    owner = receipt.booking or receipt.donation or receipt.reservation
    devotee = getattr(owner, "devotee", None)
    address = getattr(devotee, "email", "") if devotee else ""
    if not address:
        with tenant_context(tenant):
            Receipt.objects.filter(pk=receipt.pk).update(email_status="SKIPPED")
        return "skipped"
    message = EmailMessage(
        subject=f"Receipt {receipt.number} – {tenant.name}",
        body=(
            f"Namaskara {receipt.payer_name},\n\n"
            f"Thank you. Your receipt {receipt.number} from {tenant.name} is attached.\n\n"
            f"View it online: {settings.PLATFORM_PUBLIC_URL}/r/{receipt.public_token}/\n"
        ),
        to=[address],
    )
    message.attach(
        f"Receipt {receipt.number.replace('/', '-')}.pdf", pdf_for(receipt), "application/pdf"
    )
    try:
        message.send(fail_silently=False)
    except Exception as exc:  # SMTP/network errors of every flavour
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=60 * (self.request.retries + 1)) from exc
        logger.error("Receipt email failed", extra={"receipt": str(receipt.pk)})
        with tenant_context(tenant):
            Receipt.objects.filter(pk=receipt.pk).update(email_status="FAILED")
        return "failed"
    with tenant_context(tenant):
        Receipt.objects.filter(pk=receipt.pk).update(email_status="SENT")
    return "sent"
