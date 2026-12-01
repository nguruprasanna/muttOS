"""Devotee-facing payment pages (inside the mutt's website design) and the provider
webhook endpoint.

* /<mutt>/pay/<token>/            – pay by UPI (the mutt's own QR) or a gateway; status
* /<mutt>/pay/<token>/return/     – back from the gateway: we ASK the gateway, never trust
* /<mutt>/pay/<token>/qr.svg      – QR with the amount filled in (when the mutt allows)
* /<mutt>/pay/upi-qr/             – the mutt's uploaded UPI QR picture
* /webhooks/payments/<provider>/<account>/ – signed provider events
"""

from __future__ import annotations

from typing import Any

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404, HttpRequest, HttpResponse, HttpResponseRedirect
from django.shortcuts import render
from django.utils.translation import gettext as _
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods, require_POST

from apps.core.ratelimit import client_ip, hit
from apps.sevas.public_views import _site
from apps.tenants.context import tenant_context

from . import services
from .models import GATEWAYS, AttemptStatus, OrderStatus, PaymentAccount, Provider

# Hosted checkout pages our "Pay" form may post to (and be redirected through).
GATEWAY_FORM_ACTION = (
    "https://rzp.io https://*.razorpay.com https://payments.cashfree.com "
    "https://payments-test.cashfree.com https://*.cashfree.com"
)


def _order_or_404(request: HttpRequest, token: Any) -> Any:
    order = services.order_by_token(request.tenant, token)  # type: ignore[attr-defined]
    if order is None:
        raise Http404
    return order


def _with_gateway_csp(response: HttpResponse) -> HttpResponse:
    csp = settings.CONTENT_SECURITY_POLICY
    response["Content-Security-Policy"] = csp.replace(
        "form-action 'self'", f"form-action 'self' {GATEWAY_FORM_ACTION}"
    )
    return response


def _pay_url(request: HttpRequest, order: Any, suffix: str = "") -> str:
    base = request.path.split("/pay/")[0]
    return f"{base}/pay/{order.public_token}/{suffix}"


@require_http_methods(["GET", "POST"])
def pay_page(request: HttpRequest, token: Any) -> HttpResponse:
    context = _site(request, _("Make your offering"))
    tenant = context["tenant"]
    order = _order_or_404(request, token)
    if request.method == "POST":
        if not hit("upi-claim", client_ip(request), limit=20, window_seconds=3600):
            messages.error(request, _("Too many tries from this connection. Please try later."))
        else:
            try:
                services.claim_upi(
                    tenant=tenant, order_id=order.pk, utr=request.POST.get("utr", "")
                )
                messages.success(
                    request,
                    _("Thank you. The mutt will confirm once the money reaches its account."),
                )
            except ValidationError as exc:
                for message in exc.messages:
                    messages.error(request, message)
        return HttpResponseRedirect(_pay_url(request, order))
    with tenant_context(tenant):
        order.refresh_from_db()
        claims = list(order.attempts.filter(provider=Provider.UPI_DIRECT).order_by("-created_at"))
        receipt = None
        if order.status == OrderStatus.PAID:
            target = order.booking if order.booking_id else order.donation
            receipt = getattr(target, "receipt", None)
    methods = services.methods(tenant)
    upi = next((m for m in methods if m.provider == Provider.UPI_DIRECT), None)
    gateways = [m for m in methods if m.provider in GATEWAYS]
    context.update(
        {
            "order": order,
            "reason": services.payable(order),
            "upi": upi,
            "upi_link": services.upi_link(upi, order) if upi and upi.upi_id else "",
            "gateways": gateways,
            "pending_claim": next((c for c in claims if c.status == AttemptStatus.CLAIMED), None),
            "rejected": next((c for c in claims if c.status == AttemptStatus.REJECTED), None),
            "receipt": receipt,
            "pay_url": _pay_url(request, order),
        }
    )
    context["page"].title = _("Make your offering")
    response = render(request, "sites/pay.html", context)
    response["Cache-Control"] = "private, no-store"
    response["X-Robots-Tag"] = "noindex"
    return _with_gateway_csp(response)


@require_POST
def start_gateway(request: HttpRequest, token: Any, provider: str) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    order = _order_or_404(request, token)
    if provider not in GATEWAYS:
        raise Http404
    with tenant_context(tenant):
        account = PaymentAccount.objects.filter(provider=provider).first()
    if account is None:
        raise Http404
    try:
        url = services.start_checkout(
            tenant=tenant,
            order_id=order.pk,
            provider=provider,
            return_url=request.build_absolute_uri(_pay_url(request, order, "return/")),
            notify_url=request.build_absolute_uri(
                f"/webhooks/payments/{provider.lower()}/{account.pk}/"
            ),
        )
    except ValidationError as exc:
        for message in exc.messages:
            messages.error(request, message)
        return HttpResponseRedirect(_pay_url(request, order))
    return HttpResponseRedirect(url)


def gateway_return(request: HttpRequest, token: Any) -> HttpResponse:
    """The devotee is back from the gateway. Whatever the URL says, we ask the gateway
    ourselves; the webhook may also already have arrived."""
    tenant = request.tenant  # type: ignore[attr-defined]
    order = _order_or_404(request, token)
    services.sync_order(tenant, order)
    with tenant_context(tenant):
        order.refresh_from_db()
    if order.status == OrderStatus.PAID:
        messages.success(request, _("Payment received. Thank you!"))
    else:
        messages.info(
            request,
            _(
                "We have not heard from the payment service yet. "
                "This page updates once it confirms."
            ),
        )
    return HttpResponseRedirect(_pay_url(request, order))


def amount_qr(request: HttpRequest, token: Any) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    order = _order_or_404(request, token)
    upi = next((m for m in services.methods(tenant) if m.provider == Provider.UPI_DIRECT), None)
    if upi is None or not upi.upi_id or not upi.qr_with_amount or services.payable(order):
        raise Http404
    response = HttpResponse(qr_svg(services.upi_link(upi, order)), content_type="image/svg+xml")
    response["Cache-Control"] = "private, max-age=300"
    return response


def qr_svg(data: str, size: int = 280) -> str:
    from reportlab.graphics import renderSVG
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing

    widget = QrCodeWidget(data, barLevel="M")
    x1, y1, x2, y2 = widget.getBounds()
    drawing = Drawing(size, size, transform=[size / (x2 - x1), 0, 0, size / (y2 - y1), 0, 0])
    drawing.add(widget)
    return str(renderSVG.drawToString(drawing))


def upi_qr_image(request: HttpRequest) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    with tenant_context(tenant):
        account = PaymentAccount.objects.filter(provider=Provider.UPI_DIRECT, enabled=True).first()
    if account is None or not account.qr_image:
        raise Http404
    response = HttpResponse(bytes(account.qr_image), content_type=account.qr_content_type)
    response["Cache-Control"] = "private, max-age=300"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@require_http_methods(["GET", "POST"])
def test_checkout(request: HttpRequest, token: Any, attempt_id: Any) -> HttpResponse:
    """The built-in TEST gateway's payment page (development only)."""
    if not settings.PAYMENTS_MOCK_ENABLED:
        raise Http404
    from apps.core.ids import as_uuid

    from .models import PaymentAttempt
    from .providers import for_account
    from .providers.mock import MockProvider

    tenant = request.tenant  # type: ignore[attr-defined]
    order = _order_or_404(request, token)
    with tenant_context(tenant):
        attempt = PaymentAttempt.objects.filter(
            pk=as_uuid(attempt_id), order=order, provider=Provider.MOCK
        ).first()
        account = PaymentAccount.objects.filter(provider=Provider.MOCK).first()
    if attempt is None or account is None:
        raise Http404
    if request.method == "POST":
        gateway = for_account(account)
        assert isinstance(gateway, MockProvider)
        outcome = "failed" if request.POST.get("outcome") == "fail" else "captured"
        body = gateway.simulate(attempt, outcome=outcome)
        # Delivered exactly like a real gateway's signed webhook.
        services.receive_webhook(
            account_id=account.pk,
            provider=Provider.MOCK,
            body=body,
            headers=gateway.sign(body),
            ip=client_ip(request),
        )
        return HttpResponseRedirect(_pay_url(request, order, "return/"))
    context = _site(request, _("Test payment"))
    context.update({"order": order})
    return render(request, "sites/test_checkout.html", context)


@csrf_exempt
@require_POST
def webhook(request: HttpRequest, provider: str, account_id: Any) -> HttpResponse:
    provider = provider.upper()
    if provider not in GATEWAYS:
        raise Http404
    status = services.receive_webhook(
        account_id=account_id,
        provider=provider,
        body=request.body,
        headers={k: v for k, v in request.headers.items()},
        ip=client_ip(request),
    )
    if status == 404:
        raise Http404
    return HttpResponse(status=status)
