"""Mutt console: Payments.

* Payments (home)   – UPI payments devotees say they made, to check against the bank
* Bank              – import the bank statement; link credits to bookings / donations
* All payments      – every payment, with refunds
* Exceptions        – anything that did not add up (reconciliation)
* Settings          – the mutt's UPI QR / UPI ID and its own gateway accounts
"""

from __future__ import annotations

import secrets
from datetime import date
from typing import Any

from django import forms
from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy
from django.views.decorators.http import require_http_methods

from apps.core.ids import as_uuid
from apps.core.money import rupees_to_paise
from apps.identity.decorators import tenant_any_capability_required, tenant_capability_required
from apps.identity.permissions import tenant_capabilities
from apps.identity.roles import Capability
from apps.tenants.context import tenant_context

from . import reconciliation, services
from .models import (
    GATEWAYS,
    AccountMode,
    AttemptStatus,
    BankCredit,
    ExceptionStatus,
    Payment,
    PaymentAccount,
    PaymentAttempt,
    Provider,
    ReconciliationException,
)

C = Capability
VIEW_CAPS = (C.PAYMENT_VERIFY, C.FINANCE_VIEW, C.FINANCE_APPROVE, C.PAYMENT_CONFIGURE)


def _errors(request: HttpRequest, exc: ValidationError) -> None:
    for message in exc.messages:
        messages.error(request, message)


def _base(request: HttpRequest, nav_tab: str) -> dict[str, Any]:
    tenant = request.tenant  # type: ignore[attr-defined]
    caps = tenant_capabilities(request.user, tenant)
    with tenant_context(tenant):
        to_verify = PaymentAttempt.objects.filter(
            provider=Provider.UPI_DIRECT, status=AttemptStatus.CLAIMED
        ).count()
        open_exceptions = ReconciliationException.objects.filter(
            status=ExceptionStatus.OPEN
        ).count()
        unlinked = BankCredit.objects.filter(payment__isnull=True, ignored=False).count()
    return {
        "nav": "payments",
        "tab": nav_tab,
        "can_verify": C.PAYMENT_VERIFY in caps,
        "can_approve": C.FINANCE_APPROVE in caps,
        "can_configure": C.PAYMENT_CONFIGURE in caps,
        "to_verify": to_verify,
        "open_exceptions": open_exceptions,
        "unlinked": unlinked,
        "methods": services.methods(tenant),
    }


@tenant_any_capability_required(*VIEW_CAPS)
@require_http_methods(["GET", "POST"])
def verify_page(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    if request.method == "POST":
        attempt = request.POST.get("attempt")
        try:
            if request.POST.get("action") == "verify":
                services.verify_claim(actor=request.user, tenant=tenant, attempt_id=attempt)
                messages.success(request, _("Marked as received. The receipt has been sent."))
            elif request.POST.get("action") == "reject":
                services.reject_claim(
                    actor=request.user,
                    tenant=tenant,
                    attempt_id=attempt,
                    note=request.POST.get("note", ""),
                )
                messages.success(request, _("Marked as not received."))
        except ValidationError as exc:
            _errors(request, exc)
        except PermissionDenied:
            messages.error(request, _("Only the accounts team can do this."))
        return HttpResponseRedirect(request.path)
    context = _base(request, "verify")
    with tenant_context(tenant):
        claims = list(
            PaymentAttempt.objects.filter(
                provider=Provider.UPI_DIRECT, status=AttemptStatus.CLAIMED
            )
            .select_related("order", "order__booking", "order__reservation")
            .order_by("claimed_at")
        )
        recent = list(
            PaymentAttempt.objects.filter(
                provider=Provider.UPI_DIRECT,
                status__in=[AttemptStatus.VERIFIED, AttemptStatus.REJECTED],
            )
            .select_related("order", "reviewed_by")
            .order_by("-reviewed_at")[:15]
        )
    context.update({"claims": claims, "recent": recent})
    return render(request, "console/payments_verify.html", context)


class CreditForm(forms.Form):
    credited_on = forms.DateField(
        label=_lazy("Date"), widget=forms.DateInput(attrs={"type": "date"})
    )
    amount = forms.DecimalField(
        label=_lazy("Amount (₹)"), min_value=1, max_digits=12, decimal_places=2
    )
    utr = forms.CharField(label=_lazy("UTR / reference"), max_length=40, required=False)
    narration = forms.CharField(label=_lazy("From / note"), max_length=300, required=False)


@tenant_any_capability_required(*VIEW_CAPS)
@require_http_methods(["GET", "POST"])
def bank_page(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    form = CreditForm(prefix="c")
    if request.method == "POST":
        action = request.POST.get("action")
        try:
            if action == "import":
                upload = request.FILES.get("statement")
                if upload is None:
                    raise ValidationError(_("Choose the statement file."))
                result = reconciliation.import_statement(
                    actor=request.user, tenant=tenant, upload=upload
                )
                messages.success(
                    request,
                    _(
                        "%(added)s new credits (%(dup)s already imported). %(matched)s devotee "
                        "payments confirmed automatically; %(existing)s already-confirmed payments "
                        "found in the bank."
                    )
                    % {
                        "added": result.added,
                        "dup": result.duplicates,
                        "matched": result.matched,
                        "existing": result.confirmed_existing,
                    },
                )
                for problem in result.problems:
                    messages.warning(request, problem)
            elif action == "add":
                form = CreditForm(request.POST, prefix="c")
                if not form.is_valid():
                    raise ValidationError(_("Please check the payment details."))
                reconciliation.add_credit(
                    actor=request.user,
                    tenant=tenant,
                    credited_on=form.cleaned_data["credited_on"],
                    amount_paise=rupees_to_paise(form.cleaned_data["amount"]),
                    utr=form.cleaned_data["utr"],
                    narration=form.cleaned_data["narration"],
                )
                messages.success(request, _("Added. Now say what it was for."))
                form = CreditForm(prefix="c")
            elif action == "link":
                fund = None
                if request.POST.get("fund"):
                    from apps.campaigns.models import Fund

                    with tenant_context(tenant):
                        fund = Fund.objects.filter(pk=as_uuid(request.POST["fund"])).first()
                reconciliation.link_credit(
                    actor=request.user,
                    tenant=tenant,
                    credit_id=request.POST.get("credit"),
                    order_reference=request.POST.get("reference", "").strip(),
                    booking_id=request.POST.get("booking") or None,
                    reservation_id=request.POST.get("reservation") or None,
                    fund=fund,
                    donor_name=request.POST.get("donor_name", ""),
                    donor_phone=request.POST.get("donor_phone", ""),
                )
                messages.success(request, _("Linked. The receipt has been issued."))
            elif action == "ignore":
                reconciliation.ignore_credit(
                    actor=request.user, tenant=tenant, credit_id=request.POST.get("credit")
                )
                messages.success(request, _("Marked as not a devotee payment."))
            if action != "add" or not form.errors:
                return HttpResponseRedirect(request.path)
        except ValidationError as exc:
            _errors(request, exc)
            if action != "add":
                return HttpResponseRedirect(request.path)
        except PermissionDenied:
            messages.error(request, _("Only the accounts team can do this."))
            return HttpResponseRedirect(request.path)
    context = _base(request, "bank")
    from apps.campaigns.models import Fund
    from apps.sevas.models import SevaBooking

    with tenant_context(tenant):
        credits = list(
            BankCredit.objects.filter(payment__isnull=True, ignored=False).order_by("-credited_on")[
                :100
            ]
        )
        linked = list(
            BankCredit.objects.filter(payment__isnull=False)
            .select_related("payment__order")
            .order_by("-credited_on")[:20]
        )
        waiting = list(
            SevaBooking.objects.filter(status="RESERVED", amount_paise__gt=0)
            .select_related("instance")
            .order_by("instance__date")[:200]
        )
        from apps.reservations.models import Reservation

        waiting_halls = list(
            Reservation.objects.filter(status="RESERVED", amount_paise__gt=0).order_by("period")[
                :200
            ]
        )
        funds = list(Fund.objects.filter(active=True))
    context.update(
        {
            "credits": credits,
            "linked": linked,
            "waiting": waiting,
            "waiting_halls": waiting_halls,
            "funds": funds,
            "form": form,
        }
    )
    return render(request, "console/payments_bank.html", context)


@tenant_any_capability_required(*VIEW_CAPS)
def payment_list(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    context = _base(request, "list")
    q = request.GET.get("q", "").strip()
    with tenant_context(tenant):
        query = Payment.objects.select_related(
            "order", "order__booking", "order__reservation"
        ).order_by("-created_at")
        if q:
            query = query.filter(
                Q(order__reference__iexact=q)
                | Q(provider_payment_id__icontains=q)
                | Q(bank_reference__icontains=q)
                | Q(order__payer_name__icontains=q)
            )
        rows = list(query[:200])
        refunds_due = list(
            Payment.objects.filter(status="PAYMENT_CAPTURED")
            .filter(
                Q(order__booking__refund_due=True)
                | Q(
                    order__reservation__status="CANCELLED",
                    order__reservation__refund_due_paise__gt=0,
                )
            )
            .select_related("order", "order__booking", "order__reservation")
        )
    context.update({"rows": rows, "q": q, "refunds_due": refunds_due})
    return render(request, "console/payments_list.html", context)


@tenant_any_capability_required(*VIEW_CAPS)
@require_http_methods(["GET", "POST"])
def payment_detail(request: HttpRequest, payment_id: Any) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    with tenant_context(tenant):
        payment = (
            Payment.objects.select_related(
                "order",
                "order__booking",
                "order__reservation",
                "order__donation",
                "verified_by",
                "settlement",
            )
            .filter(pk=as_uuid(payment_id))
            .first()
        )
    if payment is None:
        raise Http404
    if request.method == "POST":
        try:
            services.refund(
                actor=request.user,
                tenant=tenant,
                payment_id=payment.pk,
                amount_paise=rupees_to_paise(request.POST.get("amount") or "0"),
                reason=request.POST.get("reason", ""),
                idempotency_key=request.POST.get("key", ""),
                reference=request.POST.get("reference", ""),
            )
            messages.success(request, _("Refund recorded."))
        except ValidationError as exc:
            _errors(request, exc)
        except PermissionDenied:
            messages.error(request, _("Refunds need the accounts approval role."))
        return HttpResponseRedirect(request.path)
    context = _base(request, "list")
    with tenant_context(tenant):
        refunds = list(payment.refunds.select_related("requested_by").order_by("-created_at"))
        exceptions = list(payment.exceptions.order_by("-created_at"))
        credit = BankCredit.objects.filter(payment=payment).first()
    context.update(
        {
            "payment": payment,
            "refunds": refunds,
            "exceptions": exceptions,
            "credit": credit,
            "refund_key": secrets.token_urlsafe(18),
        }
    )
    return render(request, "console/payment_detail.html", context)


@tenant_any_capability_required(*VIEW_CAPS)
@require_http_methods(["GET", "POST"])
def exceptions_page(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    if request.method == "POST":
        try:
            if request.POST.get("action") == "reconcile":
                if C.FINANCE_APPROVE not in tenant_capabilities(request.user, tenant):
                    raise PermissionDenied
                stats = reconciliation.reconcile(tenant)
                messages.success(
                    request,
                    _("Checked with the gateways: %(s)s payouts, %(e)s open items.")
                    % {"s": stats["settlements"], "e": stats["exceptions"]},
                )
            else:
                services.resolve_exception(
                    actor=request.user,
                    tenant=tenant,
                    exception_id=request.POST.get("exception"),
                    note=request.POST.get("note", ""),
                    action=request.POST.get("action", ""),
                )
                messages.success(request, _("Closed."))
        except ValidationError as exc:
            _errors(request, exc)
        except PermissionDenied:
            messages.error(request, _("This needs the accounts approval role."))
        return HttpResponseRedirect(request.path)
    context = _base(request, "exceptions")
    with tenant_context(tenant):
        open_rows = list(
            ReconciliationException.objects.filter(status=ExceptionStatus.OPEN)
            .select_related("payment", "order")
            .order_by("created_at")
        )
        closed = list(
            ReconciliationException.objects.filter(status=ExceptionStatus.RESOLVED)
            .select_related("resolved_by")
            .order_by("-resolved_at")[:20]
        )
    context.update({"open_rows": open_rows, "closed": closed})
    return render(request, "console/payments_exceptions.html", context)


class UpiForm(forms.Form):
    enabled = forms.BooleanField(label=_lazy("Accept UPI payments on the website"), required=False)
    upi_id = forms.CharField(
        label=_lazy("Mutt's UPI ID"),
        max_length=100,
        required=False,
        help_text=_lazy("Shown to devotees, e.g. srimutt@okbank"),
    )
    payee_name = forms.CharField(
        label=_lazy("Account name"),
        max_length=100,
        required=False,
        help_text=_lazy("As it appears in UPI apps"),
    )
    qr = forms.FileField(
        label=_lazy("UPI QR code picture (from your bank)"),
        required=False,
        help_text=_lazy("PNG or JPG, up to 2 MB. Leave empty to keep the current one."),
    )
    remove_qr = forms.BooleanField(label=_lazy("Remove the current QR picture"), required=False)
    qr_with_amount = forms.BooleanField(
        label=_lazy("Also show a QR code with the amount filled in"),
        required=False,
        help_text=_lazy(
            "Made from the UPI ID above. Check with your bank that your UPI ID accepts this."
        ),
    )
    instructions = forms.CharField(
        label=_lazy("Note for devotees (optional)"), max_length=300, required=False
    )


class GatewayForm(forms.Form):
    enabled = forms.BooleanField(label=_lazy("Switched on"), required=False)
    mode = forms.ChoiceField(label=_lazy("Mode"), choices=AccountMode.choices)
    key_id = forms.CharField(label=_lazy("Key id / client id"), max_length=120, required=False)
    secret = forms.CharField(
        label=_lazy("Key secret / client secret"),
        required=False,
        widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "off"}),
        help_text=_lazy("Write-only. Leave empty to keep the saved secret."),
    )
    webhook_secret = forms.CharField(
        label=_lazy("Webhook secret"),
        required=False,
        widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "off"}),
        help_text=_lazy("Razorpay only (Cashfree signs with the client secret)."),
    )


def _recent_auth(request: HttpRequest) -> bool:
    import time

    from apps.identity.decorators import AUTH_TIME_SESSION_KEY

    auth_at = request.session.get(AUTH_TIME_SESSION_KEY, 0)
    return time.time() - auth_at <= settings.RECENT_AUTH_MAX_AGE_SECONDS


@tenant_capability_required(C.PAYMENT_CONFIGURE)
@require_http_methods(["GET", "POST"])
def settings_page(request: HttpRequest) -> HttpResponse:
    """Where devotees' money goes: changing it needs a fresh sign-in."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if request.method == "POST" and not _recent_auth(request):
        from django.contrib.auth.views import redirect_to_login

        messages.info(request, _("For safety, please sign in again to change payment settings."))
        return redirect_to_login(request.get_full_path())
    accts = services.accounts(tenant)
    upi = accts.get(Provider.UPI_DIRECT)
    upi_form = UpiForm(
        prefix="upi",
        initial={
            "enabled": bool(upi and upi.enabled),
            "upi_id": upi.upi_id if upi else "",
            "payee_name": upi.payee_name if upi else tenant.name,
            "qr_with_amount": bool(upi and upi.qr_with_amount),
            "instructions": upi.instructions if upi else "",
        },
    )
    shown = [Provider.RAZORPAY, Provider.CASHFREE] + (
        [Provider.MOCK] if settings.PAYMENTS_MOCK_ENABLED else []
    )
    gw_forms = {
        p: GatewayForm(
            prefix=p.lower(),
            initial={
                "enabled": bool(accts.get(p) and accts[p].enabled),
                "mode": accts[p].mode if accts.get(p) else AccountMode.TEST,
                "key_id": accts[p].key_id if accts.get(p) else "",
            },
        )
        for p in shown
    }
    if request.method == "POST":
        which = request.POST.get("which", "")
        try:
            if which == "upi":
                upi_form = UpiForm(request.POST, request.FILES, prefix="upi")
                if upi_form.is_valid():
                    d = upi_form.cleaned_data
                    services.save_upi(
                        actor=request.user,
                        tenant=tenant,
                        enabled=d["enabled"],
                        upi_id=d["upi_id"],
                        payee_name=d["payee_name"],
                        instructions=d["instructions"],
                        qr_with_amount=d["qr_with_amount"],
                        qr_upload=d["qr"],
                        remove_qr=d["remove_qr"],
                    )
                    messages.success(request, _("UPI settings saved."))
                    return HttpResponseRedirect(request.path)
            elif which in [p.value for p in shown]:
                form = GatewayForm(request.POST, prefix=which.lower())
                gw_forms[Provider(which)] = form
                if form.is_valid():
                    d = form.cleaned_data
                    services.save_gateway(
                        actor=request.user,
                        tenant=tenant,
                        provider=which,
                        enabled=d["enabled"],
                        mode=d["mode"],
                        key_id=d["key_id"],
                        secret=d["secret"],
                        webhook_secret=d["webhook_secret"],
                    )
                    messages.success(request, _("Saved."))
                    return HttpResponseRedirect(request.path)
        except ValidationError as exc:
            _errors(request, exc)
    context = _base(request, "settings")
    accts = services.accounts(tenant)
    gateways = []
    for p in shown:
        account = accts.get(p)
        gateways.append(
            {
                "provider": p,
                "label": Provider(p).label,
                "form": gw_forms[p],
                "account": account,
                "webhook_url": request.build_absolute_uri(
                    f"/webhooks/payments/{p.lower()}/{account.pk}/"
                )
                if account
                else "",
            }
        )
    context.update(
        {
            "upi_form": upi_form,
            "upi": accts.get(Provider.UPI_DIRECT),
            "gateways": gateways,
            "gateways_allowed": services.gateways_allowed(tenant),
            "mock_enabled": settings.PAYMENTS_MOCK_ENABLED,
        }
    )
    return render(request, "console/payments_settings.html", context)


@tenant_any_capability_required(*VIEW_CAPS)
def staff_upi_qr(request: HttpRequest) -> HttpResponse:
    """The QR picture for the settings page preview (even while UPI is switched off)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    with tenant_context(tenant):
        account = PaymentAccount.objects.filter(provider=Provider.UPI_DIRECT).first()
    if account is None or not account.qr_image:
        raise Http404
    response = HttpResponse(bytes(account.qr_image), content_type=account.qr_content_type)
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def today() -> date:
    return timezone.localdate()


__all__ = ["GATEWAYS"]
