"""Reports (``report.view``): on-screen totals and CSV exports. Every export is
audited. Cells that a spreadsheet could treat as a formula are neutralised."""

from __future__ import annotations

import csv
from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from django.db.models import Count, Sum
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.utils import timezone

from apps.audit import service as audit
from apps.core.money import format_inr
from apps.identity.decorators import tenant_capability_required
from apps.identity.roles import Capability
from apps.tenants.context import tenant_context

from .models import Receipt

REPORTS = {
    "collection": "Daily collection",
    "sevas": "Seva bookings",
    "donations": "Donations",
    "campaigns": "Campaigns",
}


def _range(request: HttpRequest) -> tuple[date, date]:
    today = timezone.localdate()
    try:
        start = date.fromisoformat(request.GET.get("from") or "")
    except ValueError:
        start = today.replace(day=1)
    try:
        end = date.fromisoformat(request.GET.get("to") or "")
    except ValueError:
        end = today
    if end < start:
        start, end = end, start
    return start, min(end, start + timedelta(days=366))


def _cell(value: Any) -> Any:
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


def _rupees(paise: int) -> str:
    return f"{paise / 100:.2f}"


@tenant_capability_required(Capability.REPORT_VIEW)
def reports_page(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    start, end = _range(request)
    with tenant_context(tenant):
        receipts = Receipt.objects.filter(
            issued_at__date__gte=start, issued_at__date__lte=end, void=False
        )
        by_mode = list(
            receipts.values("payment_mode")
            .annotate(total=Sum("amount_paise"), n=Count("id"))
            .order_by("-total")
        )
        by_kind = {
            row["kind"]: row
            for row in receipts.values("kind").annotate(total=Sum("amount_paise"), n=Count("id"))
        }
        total = sum(r["total"] or 0 for r in by_mode)
    return render(
        request,
        "console/reports.html",
        {
            "nav": "reports",
            "start": start,
            "end": end,
            "by_mode": by_mode,
            "by_kind": by_kind,
            "total": total,
            "reports": REPORTS,
        },
    )


@tenant_capability_required(Capability.REPORT_VIEW)
def report_csv(request: HttpRequest, kind: str) -> HttpResponse:
    if kind not in REPORTS:
        raise Http404
    tenant = request.tenant  # type: ignore[attr-defined]
    start, end = _range(request)
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{kind}-{start}-to-{end}.csv"'
    response["Cache-Control"] = "private, no-store"
    response.write("﻿")  # Excel opens UTF-8 (Kannada/Tamil/Telugu names) correctly
    writer = csv.writer(response)
    with tenant_context(tenant):
        rows = _rows(kind, start, end)
    for row in rows:
        writer.writerow([_cell(v) for v in row])
    audit.record(
        "report.exported",
        tenant=tenant,
        actor=request.user,
        metadata={
            "report": kind,
            "from": str(start),
            "to": str(end),
            "rows": max(len(rows) - 1, 0),
        },
    )
    return response


def _rows(kind: str, start: date, end: date) -> list[list[Any]]:
    if kind == "collection":
        rows: list[list[Any]] = [
            [
                "Date",
                "Receipt",
                "Type",
                "Received from",
                "For",
                "Paid by",
                "Reference",
                "Amount (INR)",
                "Void",
            ]
        ]
        for r in Receipt.objects.filter(
            issued_at__date__gte=start, issued_at__date__lte=end
        ).order_by("issued_at"):
            rows.append(
                [
                    f"{timezone.localtime(r.issued_at):%Y-%m-%d %H:%M}",
                    r.number,
                    r.get_kind_display(),
                    r.payer_name,
                    r.description,
                    r.payment_mode,
                    r.payment_reference,
                    _rupees(r.amount_paise),
                    "yes" if r.void else "",
                ]
            )
        return rows
    if kind == "sevas":
        from apps.sevas.models import SevaBooking

        rows = [
            [
                "Seva date",
                "Seva",
                "Devotee",
                "In the name of",
                "Qty",
                "Amount (INR)",
                "Status",
                "Channel",
                "Receipt",
            ]
        ]
        bookings = (
            SevaBooking.objects.filter(instance__date__gte=start, instance__date__lte=end)
            .select_related("instance", "receipt")
            .order_by("instance__date", "seva_name")
        )
        for b in bookings:
            receipt = getattr(b, "receipt", None)
            rows.append(
                [
                    f"{b.instance.date:%Y-%m-%d}",
                    b.seva_name,
                    b.devotee_name,
                    b.performed_for,
                    b.quantity,
                    _rupees(b.amount_paise),
                    b.get_status_display(),
                    b.get_channel_display(),
                    receipt.number if receipt else "",
                ]
            )
        return rows
    if kind == "donations":
        from apps.donations.models import Donation

        rows = [
            [
                "Date",
                "Receipt",
                "Donor",
                "Fund",
                "Campaign",
                "Amount (INR)",
                "Paid by",
                "Status",
                "80G statement printed",
                "Foreign",
            ]
        ]
        for d in (
            Donation.objects.filter(received_at__date__gte=start, received_at__date__lte=end)
            .select_related("fund", "campaign", "receipt")
            .order_by("received_at")
        ):
            receipt = getattr(d, "receipt", None)
            rows.append(
                [
                    f"{timezone.localtime(d.received_at):%Y-%m-%d %H:%M}",
                    receipt.number if receipt else "",
                    d.donor_name,
                    d.fund.name,
                    d.campaign.title if d.campaign else "",
                    _rupees(d.amount_paise),
                    d.payment_mode,
                    d.get_status_display(),
                    "yes" if receipt and receipt.tax_statement else "",
                    "yes" if d.is_foreign_contribution else "",
                ]
            )
        return rows
    from apps.campaigns.models import Campaign

    rows = [
        [
            "Campaign",
            "Fund",
            "Status",
            "Target (INR)",
            "Raised in period (INR)",
            "Donations in period",
        ]
    ]
    totals: dict[Any, list[int]] = defaultdict(lambda: [0, 0])
    from apps.donations.models import Donation, DonationStatus

    for d in Donation.objects.filter(
        status=DonationStatus.RECORDED,
        campaign__isnull=False,
        received_at__date__gte=start,
        received_at__date__lte=end,
    ):
        totals[d.campaign_id][0] += d.amount_paise
        totals[d.campaign_id][1] += 1
    for c in Campaign.objects.select_related("fund"):
        raised, count = totals[c.pk]
        rows.append(
            [
                c.title,
                c.fund.name,
                c.get_status_display(),
                _rupees(c.target_paise) if c.target_paise else "",
                _rupees(raised),
                count,
            ]
        )
    return rows


def summary_line(paise: int) -> str:
    return format_inr(paise)
