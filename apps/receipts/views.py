"""Receipts on screen and as PDF: for the devotee through the unguessable link
emailed/shown after booking, and for staff inside the mutt console."""

from __future__ import annotations

from typing import Any

from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render

from apps.identity.permissions import tenant_capabilities
from apps.identity.roles import Capability
from apps.tenants.context import tenant_context

from .models import Receipt
from .services import pdf_for

STAFF_CAPS = {
    Capability.SEVA_OPERATE,
    Capability.DONATION_RECORD,
    Capability.DONATION_VIEW,
    Capability.FINANCE_VIEW,
}


def _by_token(token: Any) -> Receipt:
    """The token is the only key. A narrow database function maps it to the tenant
    (see receipts migration 0004); the receipt is then read under normal RLS."""
    from django.db import connection

    from apps.tenants.models import Tenant

    with connection.cursor() as cursor:
        cursor.execute("SELECT app_receipt_tenant(%s)", [str(token)])
        row = cursor.fetchone()
    tenant = Tenant.objects.filter(pk=row[0]).first() if row and row[0] else None
    if tenant is None:
        raise Http404
    with tenant_context(tenant):
        receipt = (
            Receipt.objects.select_related("tenant", "booking__seva", "donation")
            .filter(public_token=token)
            .first()
        )
    if receipt is None:
        raise Http404
    return receipt


def _pdf_response(receipt: Receipt, *, inline: bool = True) -> HttpResponse:
    response = HttpResponse(pdf_for(receipt), content_type="application/pdf")
    name = f"Receipt {receipt.number.replace('/', '-')}.pdf"
    response["Content-Disposition"] = f'{"inline" if inline else "attachment"}; filename="{name}"'
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex"
    return response


def _render(request: HttpRequest, receipt: Receipt, pdf_url: str, staff: bool) -> HttpResponse:
    sankalpa = []
    if receipt.booking is not None:
        with tenant_context(receipt.tenant):
            sankalpa = list(receipt.booking.sankalpa.all())
    response = render(
        request,
        "receipts/receipt.html",
        {
            "receipt": receipt,
            "pdf_url": pdf_url,
            "staff": staff,
            "sankalpa": sankalpa,
            "mutt": receipt.tenant,
        },
    )
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex"
    return response


def public_receipt(request: HttpRequest, token: Any) -> HttpResponse:
    receipt = _by_token(token)
    return _render(request, receipt, f"/r/{token}/pdf/", staff=False)


def public_receipt_pdf(request: HttpRequest, token: Any) -> HttpResponse:
    return _pdf_response(_by_token(token))


def _staff_receipt(request: HttpRequest, receipt_id: Any) -> Receipt:
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        raise Http404
    if not request.user.is_authenticated or not (
        tenant_capabilities(request.user, tenant) & STAFF_CAPS
    ):
        raise PermissionDenied
    with tenant_context(tenant):
        receipt = (
            Receipt.objects.select_related("tenant", "booking", "donation")
            .filter(pk=receipt_id)
            .first()
        )
    if receipt is None:
        raise Http404
    return receipt


def staff_receipt(request: HttpRequest, receipt_id: Any) -> HttpResponse:
    receipt = _staff_receipt(request, receipt_id)
    return _render(request, receipt, "pdf/", staff=True)


def staff_receipt_pdf(request: HttpRequest, receipt_id: Any) -> HttpResponse:
    return _pdf_response(_staff_receipt(request, receipt_id))
