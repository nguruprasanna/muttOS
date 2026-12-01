"""PaymentService: payment methods, orders, direct-UPI claims, gateway checkout,
webhooks, applying provider payments, refunds and late/duplicate payments.

Rules that never bend:
* Money is marked received ONLY from (a) a signed gateway webhook, (b) a server-side
  fetch from the gateway's API, or (c) a person with ``payment.verify`` confirming
  the money is in the mutt's bank. A browser returning to our site proves nothing.
* Every change is idempotent: the same event, fetch or click applied twice changes
  nothing the second time (unique provider ids + row locks + monotonic statuses).
* A payment that cannot be applied cleanly (wrong amount, paid twice, booking lapsed)
  is never forced through; it becomes a ``ReconciliationException`` for the accounts
  team.
"""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import uuid
from datetime import timedelta
from typing import Any

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, connection, transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.audit import service as audit
from apps.core.crypto import encrypt
from apps.core.ids import as_uuid
from apps.core.money import format_inr
from apps.identity.permissions import has_capability, require_capability
from apps.identity.roles import Capability
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant

from .models import (
    GATEWAYS,
    HOLDING_PURPOSES,
    STATUS_RANK,
    AttemptStatus,
    ExceptionKind,
    ExceptionStatus,
    OrderStatus,
    Payment,
    PaymentAccount,
    PaymentAttempt,
    PaymentOrder,
    PaymentStatus,
    PaymentWebhook,
    Provider,
    Purpose,
    ReconciliationException,
    Refund,
    RefundStatus,
)
from .providers import ProviderError, for_account, secret_context
from .providers.base import ProviderPayment, ProviderRefund, WebhookEvent

logger = logging.getLogger("muttos.payments")

C = Capability
UTR_RE = re.compile(r"^\d{12}$")  # UPI transaction reference (RRN): 12 digits
UPI_ID_RE = re.compile(r"^[A-Za-z0-9.\-_]{2,256}@[A-Za-z][A-Za-z0-9.\-]{1,64}$")
REFERENCE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O/1/I/L confusion
METHOD_TO_MODE = {"upi": "UPI", "card": "CARD", "netbanking": "BANK_TRANSFER"}


class RetryLater(Exception):
    """The event cannot be applied yet (e.g. a refund before its payment); the stored
    webhook is processed again later."""


def held(order: PaymentOrder) -> Any:
    """The seva booking or hall / room booking this order holds while it is paid for
    (None for donations). Both are 'RESERVED' while waiting for payment."""
    if order.booking_id:
        return order.booking
    if order.reservation_id:
        return order.reservation
    return None


def _held_model(order: PaymentOrder) -> Any:
    if order.booking_id:
        from apps.sevas.models import SevaBooking

        return SevaBooking.objects.filter(pk=order.booking_id)
    if order.reservation_id:
        from apps.reservations.models import Reservation

        return Reservation.objects.filter(pk=order.reservation_id)
    return None


# --- Payment methods --------------------------------------------------------------------------


def gateways_allowed(tenant: Tenant) -> bool:
    from apps.plans.services import plan_for

    return bool(plan_for(tenant).allow_gateways)


def accounts(tenant: Tenant) -> dict[str, PaymentAccount]:
    with tenant_context(tenant):
        return {a.provider: a for a in PaymentAccount.objects.all()}


def usable(account: PaymentAccount, *, gateways_ok: bool) -> bool:
    if not account.enabled:
        return False
    if account.provider == Provider.UPI_DIRECT:
        return bool(account.upi_id or account.qr_image)
    if account.provider == Provider.MOCK:
        return bool(settings.PAYMENTS_MOCK_ENABLED and account.webhook_secret_enc)
    return gateways_ok and bool(account.key_id and account.secret_enc)


def methods(tenant: Tenant) -> list[PaymentAccount]:
    """Payment methods devotees can use right now, UPI first."""
    ok = gateways_allowed(tenant)
    order = {Provider.UPI_DIRECT: 0, Provider.RAZORPAY: 1, Provider.CASHFREE: 2, Provider.MOCK: 3}
    found = [a for a in accounts(tenant).values() if usable(a, gateways_ok=ok)]
    return sorted(found, key=lambda a: order[Provider(a.provider)])


def online_payment_ready(tenant: Tenant) -> bool:
    return bool(methods(tenant))


def _account_row(tenant: Tenant, provider: str) -> PaymentAccount:
    account, _created = PaymentAccount.objects.get_or_create(provider=provider)
    return account


def _notify_change(tenant: Tenant, actor: Any, what: str) -> None:
    """Where devotees' money goes is changing: tell every owner and accounts approver,
    so a takeover of one account cannot silently redirect donations."""
    from django.core.mail import send_mail

    from apps.identity.models import TenantMembership

    with tenant_context(tenant):
        emails = sorted(
            {
                m.user.email
                for m in TenantMembership.objects.select_related("user").filter(
                    role__in=["TENANT_OWNER", "FINANCE_APPROVER"], is_active=True
                )
                if m.user.email
            }
        )
    if not emails:
        return
    who = getattr(actor, "email", "") or _("someone")
    transaction.on_commit(
        lambda: send_mail(
            _("Payment settings changed – %(mutt)s") % {"mutt": tenant.name},
            _(
                "%(who)s changed: %(what)s.\n\nIf you did not expect this, sign in and check "
                "Payments → Settings at once, and contact the Sri Rayaru team."
            )
            % {"who": who, "what": what},
            None,
            emails,
            fail_silently=True,
        )
    )


@transaction.atomic
def save_upi(
    *,
    actor: Any,
    tenant: Tenant,
    enabled: bool,
    upi_id: str,
    payee_name: str,
    instructions: str = "",
    qr_with_amount: bool = False,
    qr_upload: Any = None,
    remove_qr: bool = False,
) -> PaymentAccount:
    require_capability(actor, tenant, C.PAYMENT_CONFIGURE)
    upi_id = (upi_id or "").strip()
    if upi_id and not UPI_ID_RE.match(upi_id):
        raise ValidationError(_("That UPI ID does not look right (e.g. mutt@okbank)."))
    if qr_with_amount and not upi_id:
        raise ValidationError(_("Enter the UPI ID to show a QR code with the amount filled in."))
    qr_bytes, qr_type = None, ""
    if qr_upload is not None:
        qr_bytes, qr_type = _clean_qr(qr_upload)
    with tenant_context(tenant):
        account = _account_row(tenant, Provider.UPI_DIRECT)
        before = (account.upi_id, bool(account.qr_image), account.enabled)
        account.upi_id = upi_id
        account.payee_name = (payee_name or "").strip()[:100]
        account.instructions = (instructions or "").strip()[:300]
        account.qr_with_amount = qr_with_amount
        if qr_bytes is not None:
            account.qr_image, account.qr_content_type = qr_bytes, qr_type
        elif remove_qr:
            account.qr_image, account.qr_content_type = None, ""
        if enabled and not (account.upi_id or account.qr_image):
            raise ValidationError(
                _("Add the mutt's UPI QR code or UPI ID before switching UPI on.")
            )
        account.enabled = enabled
        account.updated_by = actor
        account.save()
    changed = []
    if before[0] != upi_id:
        changed.append(_("UPI ID is now %(id)s") % {"id": upi_id or "–"})
    if qr_bytes is not None or remove_qr:
        changed.append(
            _("the UPI QR code was replaced") if qr_bytes else _("the UPI QR code was removed")
        )
    if before[2] != enabled:
        changed.append(_("UPI payments switched %(s)s") % {"s": _("on") if enabled else _("off")})
    audit.record(
        "payment.upi_saved",
        tenant=tenant,
        actor=actor,
        obj=account,
        metadata={"upi_id": upi_id, "qr_replaced": qr_bytes is not None, "enabled": enabled},
    )
    if changed:
        _notify_change(tenant, actor, "; ".join(changed))
    return account


def _clean_qr(upload: Any) -> tuple[bytes, str]:
    from PIL import Image

    from apps.core.uploads import validate_upload

    checked = validate_upload(
        upload, allowed=("png", "jpg", "jpeg", "webp"), max_bytes=2 * 1024 * 1024
    )
    data = upload.read()
    try:
        import io

        with Image.open(io.BytesIO(data)) as img:
            img.verify()
        with Image.open(io.BytesIO(data)) as img:
            if img.width * img.height > 25_000_000:
                raise ValidationError(_("That picture is too large."))
    except ValidationError:
        raise
    except Exception as exc:
        raise ValidationError(_("That file is not a picture we can read.")) from exc
    return data, checked.content_type


@transaction.atomic
def save_gateway(
    *,
    actor: Any,
    tenant: Tenant,
    provider: str,
    enabled: bool,
    mode: str,
    key_id: str,
    secret: str = "",
    webhook_secret: str = "",
) -> PaymentAccount:
    """The mutt's OWN gateway account. Secrets are write-only: blank keeps the old one."""
    require_capability(actor, tenant, C.PAYMENT_CONFIGURE)
    if provider not in GATEWAYS:
        raise ValidationError(_("Unknown payment gateway."))
    if provider == Provider.MOCK and not settings.PAYMENTS_MOCK_ENABLED:
        raise ValidationError(_("The test gateway is not available here."))
    if provider != Provider.MOCK and enabled and not gateways_allowed(tenant):
        raise ValidationError(
            _(
                "Razorpay and Cashfree are available on paid plans. "
                "Please contact the Sri Rayaru team."
            )
        )
    key_id = (key_id or "").strip()
    if provider == Provider.RAZORPAY and key_id:
        expected = "rzp_live_" if mode == "LIVE" else "rzp_test_"
        if not key_id.startswith(expected):
            raise ValidationError(
                _("A %(mode)s Razorpay key starts with %(prefix)s.")
                % {"mode": mode.lower(), "prefix": expected}
            )
    with tenant_context(tenant):
        account = _account_row(tenant, provider)
        if account.pk and account.mode != mode and account.enabled and enabled:
            pass  # switching test ↔ live is allowed; it is audited and notified below
        before = (account.key_id, account.mode, account.enabled)
        account.key_id = key_id[:120]
        account.mode = mode
        if secret.strip():
            account.secret_enc = encrypt(secret.strip(), context=secret_context(account, "secret"))
        if webhook_secret.strip():
            account.webhook_secret_enc = encrypt(
                webhook_secret.strip(), context=secret_context(account, "webhook")
            )
        if provider == Provider.MOCK and not account.webhook_secret_enc:
            generated = secrets.token_urlsafe(24)
            account.secret_enc = encrypt(generated, context=secret_context(account, "secret"))
            account.webhook_secret_enc = encrypt(
                generated, context=secret_context(account, "webhook")
            )
            account.key_id = account.key_id or "mock_key"
        if enabled and provider != Provider.MOCK and not (account.key_id and account.secret_enc):
            raise ValidationError(
                _("Enter the key id and secret before switching this gateway on.")
            )
        if enabled and provider == Provider.RAZORPAY and not account.webhook_secret_enc:
            raise ValidationError(_("Enter the Razorpay webhook secret before switching it on."))
        account.enabled = enabled
        account.updated_by = actor
        account.save()
    audit.record(
        "payment.gateway_saved",
        tenant=tenant,
        actor=actor,
        obj=account,
        metadata={  # never the secrets themselves
            "provider": provider,
            "mode": mode,
            "enabled": enabled,
            "key_id": key_id,
            "secret_changed": bool(secret.strip()),
            "webhook_secret_changed": bool(webhook_secret.strip()),
        },
    )
    if before != (account.key_id, account.mode, account.enabled) or secret.strip():
        _notify_change(
            tenant,
            actor,
            _("%(gw)s: %(state)s, %(mode)s, key %(key)s")
            % {
                "gw": account.get_provider_display(),
                "state": _("on") if enabled else _("off"),
                "mode": account.get_mode_display(),
                "key": key_id or "–",
            },
        )
    return account


# --- Orders ----------------------------------------------------------------------------------


def _reference() -> str:
    return "".join(secrets.choice(REFERENCE_ALPHABET) for _ in range(8))


def _new_order(tenant: Tenant, **fields: Any) -> PaymentOrder:
    for _attempt in range(5):
        try:
            with transaction.atomic():
                return PaymentOrder.objects.create(reference=_reference(), **fields)
        except IntegrityError as exc:
            if "order_reference_unique" not in str(exc):
                raise
    raise RuntimeError("could not allocate an order reference")


def booking_description(booking: Any) -> str:
    text = f"{booking.seva_name} × {booking.quantity} – {booking.instance.date:%d %b %Y}"
    return text[:200]


def open_seva_order(booking: Any) -> PaymentOrder:
    """Called in the same transaction as a website booking of a paid seva."""
    tenant = booking.tenant
    with tenant_context(tenant):
        existing = PaymentOrder.objects.filter(booking=booking).first()
        if existing is not None:
            return existing
        devotee = booking.devotee
        return _new_order(
            tenant,
            idempotency_key=f"booking:{booking.pk}",
            purpose=Purpose.SEVA,
            booking=booking,
            description=booking_description(booking),
            amount_paise=booking.amount_paise,
            payer_name=booking.devotee_name,
            payer_phone=devotee.phone,
            payer_email=devotee.email,
            expires_at=booking.hold_expires_at
            or timezone.now() + timedelta(minutes=settings.PAYMENT_HOLD_MINUTES),
        )


@transaction.atomic
def open_donation_order(
    *,
    tenant: Tenant,
    idempotency_key: str,
    amount_paise: int,
    fund: Any,
    campaign: Any = None,
    name: str,
    phone: str = "",
    email: str = "",
    pan: str = "",
    show_name: bool = False,
    note: str = "",
) -> PaymentOrder:
    from apps.donations.services import PAN_RE

    if not online_payment_ready(tenant):
        raise ValidationError(_("This mutt does not take donations online yet."))
    if amount_paise < 100:
        raise ValidationError(_("The smallest online donation is ₹1."))
    if amount_paise > 10_00_000_00:
        raise ValidationError(_("For donations above ₹10,00,000 please contact the mutt."))
    if fund is None or fund.tenant_id != tenant.pk or not fund.active:
        raise ValidationError(_("Choose one of this mutt's funds."))
    if campaign is not None and (campaign.tenant_id != tenant.pk or campaign.fund_id != fund.pk):
        raise ValidationError(_("This campaign belongs to another fund."))
    pan = (pan or "").strip().upper()
    if pan and not re.match(PAN_RE, pan):
        raise ValidationError(_("That PAN does not look right (e.g. ABCDE1234F)."))
    with tenant_context(tenant):
        existing = PaymentOrder.objects.filter(idempotency_key=idempotency_key).first()
        if existing is not None:  # the same form submitted twice
            return existing
        purpose = campaign.title if campaign else fund.name
        return _new_order(
            tenant,
            idempotency_key=idempotency_key,
            purpose=Purpose.DONATION,
            intent={
                "fund": str(fund.pk),
                "campaign": str(campaign.pk) if campaign else "",
                "pan": pan,
                "show_name": bool(show_name),
                "note": (note or "").strip()[:200],
            },
            description=(_("Donation – %(p)s") % {"p": purpose})[:200],
            amount_paise=amount_paise,
            payer_name=(name or "").strip()[:150] or _("Anonymous"),
            payer_phone=(phone or "").strip()[:20],
            payer_email=(email or "").strip()[:254],
            expires_at=timezone.now() + timedelta(hours=settings.PAYMENT_DONATION_ORDER_HOURS),
        )


def order_by_token(tenant: Tenant, token: Any) -> PaymentOrder | None:
    with tenant_context(tenant):
        return (
            PaymentOrder.objects.select_related("booking", "reservation", "donation")
            .filter(public_token=as_uuid(token))
            .first()
        )


def payable(order: PaymentOrder) -> str:
    """Why this order cannot be paid now ("" = it can)."""
    if order.status == OrderStatus.PAID:
        return _("This has already been paid.")
    if order.status in (OrderStatus.EXPIRED, OrderStatus.CANCELLED):
        return _("The time to pay for this has passed. Please book again.")
    item = held(order)
    if item is not None and item.status != "RESERVED":
        return _("This booking is no longer waiting for payment.")
    if order.expires_at < timezone.now() and order.purpose in HOLDING_PURPOSES:
        return _("The time to pay for this has passed. Please book again.")
    return ""


def upi_link(account: PaymentAccount, order: PaymentOrder) -> str:
    """NPCI UPI deep link with the amount and our reference (opens the devotee's UPI
    app on a phone; also encoded in the amount QR)."""
    from urllib.parse import quote

    params = {
        "pa": account.upi_id,
        "pn": account.payee_name or order.tenant.name,
        "am": f"{order.amount_paise // 100}.{order.amount_paise % 100:02d}",
        "cu": "INR",
        "tn": f"{order.reference} {order.description}"[:60],
    }
    return "upi://pay?" + "&".join(f"{k}={quote(str(v), safe='@.')}" for k, v in params.items())


# --- Direct UPI: claim, verify, reject --------------------------------------------------------


def _clean_utr(utr: str) -> str:
    utr = re.sub(r"\s+", "", utr or "")
    if not UTR_RE.match(utr):
        raise ValidationError(
            _(
                "The UPI transaction ID (UTR) is the 12-digit number "
                "in your UPI app's payment details."
            )
        )
    return utr


@transaction.atomic
def claim_upi(*, tenant: Tenant, order_id: Any, utr: str, payer_vpa: str = "") -> PaymentAttempt:
    """The devotee says they paid by UPI and gives the UTR. Nothing is confirmed until
    the accounts team sees the money in the bank."""
    utr = _clean_utr(utr)
    with tenant_context(tenant):
        order = (
            PaymentOrder.objects.select_for_update(of=("self",))
            .select_related("booking", "reservation")
            .get(pk=as_uuid(order_id))
        )
        item = held(order)
        if order.status == OrderStatus.PAID:
            raise ValidationError(_("This has already been paid."))
        if order.status in (OrderStatus.EXPIRED, OrderStatus.CANCELLED) or (
            item is not None and item.status != "RESERVED"
        ):
            raise ValidationError(_("The time to pay for this has passed. Please book again."))
        if Payment.objects.filter(
            provider=Provider.UPI_DIRECT, provider_payment_id=f"UTR:{utr}"
        ).exists():
            raise ValidationError(_("This UPI transaction ID has already been used."))
        if (
            PaymentAttempt.objects.filter(
                provider=Provider.UPI_DIRECT, claimed_utr=utr, status=AttemptStatus.CLAIMED
            )
            .exclude(order=order)
            .exists()
        ):
            raise ValidationError(_("This UPI transaction ID has already been used."))
        attempt = order.attempts.filter(
            provider=Provider.UPI_DIRECT, status=AttemptStatus.CLAIMED, claimed_utr=utr
        ).first()
        if attempt is None:
            attempt = PaymentAttempt.objects.create(
                order=order,
                provider=Provider.UPI_DIRECT,
                status=AttemptStatus.CLAIMED,
                claimed_utr=utr,
                claimed_at=timezone.now(),
                payer_vpa=(payer_vpa or "").strip()[:100],
            )
        order.status = OrderStatus.PENDING
        order.save(update_fields=["status"])
        rows = _held_model(order)
        if rows is not None:  # keep the place / time while the accounts team checks
            rows.update(hold_expires_at=None)
    audit.record(
        "payment.upi_claimed",
        tenant=tenant,
        obj=attempt,
        metadata={"order": order.reference, "amount_paise": order.amount_paise},
    )
    return attempt


@transaction.atomic
def verify_claim(*, actor: Any, tenant: Tenant, attempt_id: Any, note: str = "") -> Payment:
    """Accounts team: "the money is in our bank" → payment received; booking or
    donation confirmed with a receipt."""
    require_capability(actor, tenant, C.PAYMENT_VERIFY)
    with tenant_context(tenant):
        attempt = (
            PaymentAttempt.objects.select_for_update()
            .filter(pk=as_uuid(attempt_id), provider=Provider.UPI_DIRECT)
            .first()
        )
        if attempt is None:
            raise ValidationError(_("That payment was not found."))
        if attempt.status == AttemptStatus.VERIFIED:
            return attempt.payments.get()
        if attempt.status != AttemptStatus.CLAIMED:
            raise ValidationError(_("This payment is not waiting to be checked."))
        order = PaymentOrder.objects.select_for_update().get(pk=attempt.order_id)
        payment = _record_direct(
            order,
            attempt=attempt,
            utr=attempt.claimed_utr,
            amount_paise=order.amount_paise,
            actor=actor,
        )
        attempt.status = AttemptStatus.VERIFIED
        attempt.reviewed_by, attempt.reviewed_at = actor, timezone.now()
        attempt.review_note = (note or "").strip()[:200]
        attempt.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_note"])
    audit.record(
        "payment.upi_verified",
        tenant=tenant,
        actor=actor,
        obj=payment,
        metadata={"order": order.reference, "amount_paise": payment.amount_paise},
    )
    return payment


@transaction.atomic
def reject_claim(*, actor: Any, tenant: Tenant, attempt_id: Any, note: str) -> PaymentAttempt:
    require_capability(actor, tenant, C.PAYMENT_VERIFY)
    note = (note or "").strip()
    if not note:
        raise ValidationError(_("Please say why (e.g. not in the bank statement)."))
    with tenant_context(tenant):
        attempt = (
            PaymentAttempt.objects.select_for_update()
            .filter(
                pk=as_uuid(attempt_id), provider=Provider.UPI_DIRECT, status=AttemptStatus.CLAIMED
            )
            .first()
        )
        if attempt is None:
            raise ValidationError(_("This payment is not waiting to be checked."))
        attempt.status = AttemptStatus.REJECTED
        attempt.reviewed_by, attempt.reviewed_at, attempt.review_note = (
            actor,
            timezone.now(),
            note[:200],
        )
        attempt.save(update_fields=["status", "reviewed_by", "reviewed_at", "review_note"])
        order = PaymentOrder.objects.select_for_update().get(pk=attempt.order_id)
        if (
            order.status == OrderStatus.PENDING
            and not order.attempts.filter(status=AttemptStatus.CLAIMED).exists()
        ):
            order.status = OrderStatus.CREATED
            order.expires_at = max(
                order.expires_at, timezone.now() + timedelta(minutes=settings.PAYMENT_HOLD_MINUTES)
            )
            order.save(update_fields=["status", "expires_at"])
            rows = _held_model(order)
            if rows is not None:  # the devotee gets the usual time to pay again
                rows.filter(status="RESERVED").update(hold_expires_at=order.expires_at)
    audit.record("payment.upi_rejected", tenant=tenant, actor=actor, obj=attempt, metadata={})
    return attempt


def _record_direct(
    order: PaymentOrder,
    *,
    attempt: PaymentAttempt | None,
    utr: str,
    amount_paise: int,
    actor: Any,
    provider_payment_id: str = "",
) -> Payment:
    """Direct UPI / bank money the accounts team has seen in the bank."""
    pid = provider_payment_id or f"UTR:{utr}"
    try:
        with transaction.atomic():
            payment = Payment.objects.create(
                order=order,
                attempt=attempt,
                provider=Provider.UPI_DIRECT,
                provider_payment_id=pid,
                amount_paise=amount_paise,
                status=PaymentStatus.CAPTURED,
                method="upi",
                bank_reference=utr,
                captured_at=timezone.now(),
                verified_by=actor,
                raw_status="verified",
            )
    except IntegrityError as exc:
        raise ValidationError(_("This UPI transaction ID has already been used.")) from exc
    _handle_captured(order, payment)
    return payment


# --- Gateway checkout ------------------------------------------------------------------------


def start_checkout(
    *, tenant: Tenant, order_id: Any, provider: str, return_url: str, notify_url: str
) -> str:
    """Create the gateway's hosted payment page for this order; returns its URL."""
    with tenant_context(tenant):
        order = PaymentOrder.objects.select_related("booking", "reservation").get(
            pk=as_uuid(order_id)
        )
        account = PaymentAccount.objects.filter(provider=provider).first()
    if (
        account is None
        or provider not in GATEWAYS
        or not usable(account, gateways_ok=gateways_allowed(tenant))
    ):
        raise ValidationError(_("This way of paying is not available."))
    reason = payable(order)
    if reason:
        raise ValidationError(reason)
    with transaction.atomic(), tenant_context(tenant):
        attempt = PaymentAttempt.objects.create(order=order, provider=provider)
    gateway = for_account(account)
    try:
        checkout = gateway.create_order(
            order,
            attempt,
            return_url=return_url.replace("ATTEMPT", str(attempt.pk)),
            notify_url=notify_url,
        )
    except ProviderError as exc:
        logger.warning("checkout failed for %s: %s", provider, exc)
        raise ValidationError(
            _("%(gw)s could not start the payment. Please try again or pay by UPI.")
            % {"gw": account.get_provider_display()}
        ) from exc
    except Exception as exc:  # network errors (httpx.HTTPError) – never leak details
        logger.warning("checkout error for %s: %s", provider, type(exc).__name__)
        raise ValidationError(
            _("%(gw)s could not be reached. Please try again or pay by UPI.")
            % {"gw": account.get_provider_display()}
        ) from exc
    with transaction.atomic(), tenant_context(tenant):
        PaymentAttempt.objects.filter(pk=attempt.pk).update(
            provider_order_id=checkout.provider_order_id, checkout_url=checkout.redirect_url
        )
        PaymentOrder.objects.filter(pk=order.pk, status=OrderStatus.CREATED).update(
            status=OrderStatus.PENDING
        )
    audit.record(
        "payment.checkout_started",
        tenant=tenant,
        obj=order,
        metadata={"provider": provider, "attempt": str(attempt.pk)},
    )
    return checkout.redirect_url


def sync_order(tenant: Tenant, order: PaymentOrder) -> None:
    """Ask each gateway used for this order what happened (server-to-server; the
    browser's return is never trusted). Safe to call any number of times."""
    with tenant_context(tenant):
        attempts = list(order.attempts.filter(provider__in=GATEWAYS).exclude(provider_order_id=""))
        accts = {a.provider: a for a in PaymentAccount.objects.filter(provider__in=GATEWAYS)}
    for attempt in attempts:
        account = accts.get(attempt.provider)
        if account is None:
            continue
        try:
            found = for_account(account).order_payments(attempt)
        except Exception as exc:  # the nightly reconciliation tries again
            logger.info("sync of %s failed: %s", attempt.pk, type(exc).__name__)
            continue
        for provider_payment in found:
            try:
                apply_payment(account, provider_payment)
            except RetryLater:
                continue


# --- Webhooks --------------------------------------------------------------------------------


def account_tenant(account_id: Any) -> Tenant | None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT app_payment_account_tenant(%s)", [str(as_uuid(account_id))])
        row = cursor.fetchone()
    if not row or row[0] is None:
        return None
    return Tenant.objects.filter(pk=row[0]).first()


def receive_webhook(
    *, account_id: Any, provider: str, body: bytes, headers: dict[str, str], ip: str = ""
) -> int:
    """Store the raw event (always first), verify it, then apply it. Returns the HTTP
    status for the provider: 2xx once safely stored, so their retries stop."""
    tenant = account_tenant(account_id)
    if tenant is None:
        return 404
    with tenant_context(tenant):
        account = PaymentAccount.objects.filter(pk=as_uuid(account_id), provider=provider).first()
    if account is None or provider not in GATEWAYS:
        return 404
    if len(body) > settings.PAYMENT_WEBHOOK_MAX_BYTES:
        return 413
    try:
        gateway = for_account(account)
    except ProviderError:
        return 404
    lowered = {k.lower(): v for k, v in headers.items()}
    kept = {h: lowered.get(h, "")[:300] for h in gateway.webhook_headers}
    digest = hashlib.sha256(body).hexdigest()
    text = body.decode("utf-8", errors="replace")
    if not gateway.verify_webhook(body, lowered):
        from apps.core.ratelimit import hit

        if hit("payment-webhook-bad", ip or "-", limit=30, window_seconds=3600):
            with transaction.atomic(), tenant_context(tenant):
                PaymentWebhook.objects.create(
                    account=account,
                    provider=provider,
                    provider_event_id=f"unverified:{uuid.uuid4().hex}",
                    payload_hash=digest,
                    raw_body=text[:20000],
                    headers=kept,
                    verified=False,
                    error="signature did not verify",
                )
        logger.warning("payment webhook with a bad signature for account %s", account.pk)
        return 401
    try:
        event = gateway.parse_webhook(body, lowered)
    except (ValueError, KeyError, TypeError, ProviderError) as exc:
        with transaction.atomic(), tenant_context(tenant):
            PaymentWebhook.objects.create(
                account=account,
                provider=provider,
                provider_event_id=f"unparsed:{digest}",
                payload_hash=digest,
                raw_body=text,
                headers=kept,
                verified=False,
                error=f"could not read event: {type(exc).__name__}",
            )
        return 400
    try:
        with transaction.atomic(), tenant_context(tenant):
            hook = PaymentWebhook.objects.create(
                account=account,
                provider=provider,
                provider_event_id=event.event_id[:120],
                event_type=event.event_type[:60],
                payload_hash=digest,
                raw_body=text,
                headers=kept,
                verified=True,
            )
    except IntegrityError:
        with tenant_context(tenant):
            hook = PaymentWebhook.objects.get(
                provider=provider, provider_event_id=event.event_id[:120], verified=True
            )
        if hook.payload_hash != digest:
            logger.warning("payment event %s re-sent with a different body", event.event_id)
        if hook.processed_at is not None:
            return 200  # duplicate delivery: already done
    process_webhook(tenant, hook.pk, event=event, gateway_account=account)
    return 200


def process_webhook(
    tenant: Tenant,
    webhook_id: Any,
    *,
    event: WebhookEvent | None = None,
    gateway_account: PaymentAccount | None = None,
) -> bool:
    """Apply a stored, verified event. Idempotent; errors are recorded on the row and
    the event is retried by ``retry_webhooks``."""
    with tenant_context(tenant):
        hook = PaymentWebhook.objects.select_related("account").get(pk=webhook_id)
    if not hook.verified or hook.processed_at is not None:
        return False
    account = gateway_account or hook.account
    try:
        if event is None:
            headers = dict(hook.headers)
            event = for_account(account).parse_webhook(hook.raw_body.encode("utf-8"), headers)
        if event.payment is not None:
            apply_payment(account, event.payment)
        if event.refund is not None:
            apply_refund(account, event.refund)
    except RetryLater as exc:
        _mark(tenant, hook.pk, error=f"waiting: {exc}"[:300])
        return False
    except Exception as exc:
        logger.exception("payment event %s failed", hook.pk)
        _mark(tenant, hook.pk, error=f"failed: {type(exc).__name__}: {exc}"[:300])
        return False
    _mark(tenant, hook.pk, done=True)
    return True


def _mark(tenant: Tenant, hook_id: Any, *, error: str = "", done: bool = False) -> None:
    from django.db.models import F

    with transaction.atomic(), tenant_context(tenant):
        PaymentWebhook.objects.filter(pk=hook_id).update(
            attempts=F("attempts") + 1,
            error=error,
            processed_at=timezone.now() if done else None,
        )


def retry_webhooks(tenant: Tenant, *, max_attempts: int = 12) -> int:
    with tenant_context(tenant):
        ids = list(
            PaymentWebhook.objects.filter(
                verified=True, processed_at__isnull=True, attempts__lt=max_attempts
            )
            .order_by("received_at")
            .values_list("pk", flat=True)[:200]
        )
    return sum(1 for pk in ids if process_webhook(tenant, pk))


# --- Applying provider payments --------------------------------------------------------------


def apply_payment(account: PaymentAccount, pp: ProviderPayment) -> Payment | None:
    """Bring our record of one gateway payment up to date. Statuses only move forward
    (PENDING → FAILED → CAPTURED), so late or repeated events cannot undo a success."""
    tenant = account.tenant
    with transaction.atomic(), tenant_context(tenant):
        attempt = (
            PaymentAttempt.objects.select_for_update()
            .filter(provider=account.provider, provider_order_id=pp.provider_order_id)
            .first()
            if pp.provider_order_id
            else None
        )
        if attempt is None:
            existing = Payment.objects.filter(
                provider=account.provider, provider_payment_id=pp.payment_id
            ).first()
            if existing is None and pp.status == PaymentStatus.CAPTURED:
                _exception(
                    ExceptionKind.MISSING_INTERNAL,
                    key=f"{account.provider}:{pp.payment_id}",
                    detail=_("%(gw)s payment %(id)s of %(amt)s is not linked to any order here.")
                    % {
                        "gw": account.get_provider_display(),
                        "id": pp.payment_id,
                        "amt": format_inr(pp.amount_paise),
                    },
                )
            return existing
        order = PaymentOrder.objects.select_for_update().get(pk=attempt.order_id)
        payment = (
            Payment.objects.select_for_update()
            .filter(provider=account.provider, provider_payment_id=pp.payment_id)
            .first()
        )
        new_rank = STATUS_RANK[PaymentStatus(pp.status)]
        news = True
        if payment is None:
            payment = Payment.objects.create(
                order=order,
                attempt=attempt,
                provider=account.provider,
                provider_payment_id=pp.payment_id,
                amount_paise=pp.amount_paise,
                currency=pp.currency or "INR",
                status=pp.status,
                method=pp.method[:20],
                bank_reference=pp.bank_reference,
                gateway_order_id=pp.gateway_order_id,
                captured_at=timezone.now() if pp.status == PaymentStatus.CAPTURED else None,
                raw_status=pp.raw_status[:40],
            )
        elif new_rank > STATUS_RANK[PaymentStatus(payment.status)]:
            payment.status = pp.status
            payment.raw_status = pp.raw_status[:40]
            payment.amount_paise = pp.amount_paise or payment.amount_paise
            payment.method = pp.method[:20] or payment.method
            payment.bank_reference = pp.bank_reference or payment.bank_reference
            payment.gateway_order_id = pp.gateway_order_id or payment.gateway_order_id
            if pp.status == PaymentStatus.CAPTURED:
                payment.captured_at = timezone.now()
            payment.save()
        else:  # same or older news: fill in details only
            news = False
            changed = False
            for field, value in (
                ("bank_reference", pp.bank_reference),
                ("gateway_order_id", pp.gateway_order_id),
                ("method", pp.method[:20]),
            ):
                if value and not getattr(payment, field):
                    setattr(payment, field, value)
                    changed = True
            if changed:
                payment.save()
        if payment.status == PaymentStatus.CAPTURED:
            _handle_captured(order, payment)
        if news:
            audit.record(
                "payment.updated",
                tenant=tenant,
                obj=payment,
                metadata={"status": payment.status, "provider": account.provider},
            )
        return payment


def _mode(payment: Payment) -> str:
    return METHOD_TO_MODE.get(payment.method.lower(), "ONLINE")


def _receipt_reference(payment: Payment) -> str:
    if payment.provider == Provider.UPI_DIRECT:
        return f"UPI UTR {payment.bank_reference}"
    ref = f"{payment.get_provider_display()} {payment.provider_payment_id}"
    if payment.bank_reference:
        ref += f" / UTR {payment.bank_reference}"
    return ref[:80]


def _handle_captured(order: PaymentOrder, payment: Payment) -> None:
    """Money is in. Confirm what it was for – unless something is wrong, in which case
    the accounts team gets an exception. Safe to repeat."""
    if payment.fulfilled:
        return
    tenant = order.tenant
    if payment.currency != "INR" or payment.amount_paise != order.amount_paise:
        _exception(
            ExceptionKind.AMOUNT_MISMATCH,
            key=str(payment.pk),
            payment=payment,
            order=order,
            detail=_("Received %(got)s for %(ref)s, which needed %(due)s.")
            % {
                "got": format_inr(payment.amount_paise),
                "ref": order.reference,
                "due": format_inr(order.amount_paise),
            },
        )
        return
    if order.payments.filter(fulfilled=True).exclude(pk=payment.pk).exists():
        _exception(
            ExceptionKind.DUPLICATE_PAYMENT,
            key=str(payment.pk),
            payment=payment,
            order=order,
            detail=_("%(ref)s was paid again (%(amt)s). Refund the extra payment.")
            % {"ref": order.reference, "amt": format_inr(payment.amount_paise)},
        )
        return
    if order.purpose in HOLDING_PURPOSES:
        paid: dict[str, Any] = {
            "tenant": tenant,
            "mode": _mode(payment),
            "reference": _receipt_reference(payment),
            "paid_at": payment.captured_at or timezone.now(),
        }
        if order.purpose == Purpose.SEVA:
            from apps.sevas.services import confirm_paid

            ok = confirm_paid(booking_id=order.booking_id, **paid)
        else:
            from apps.reservations import services as reservations

            ok = reservations.confirm_paid(reservation_id=order.reservation_id, **paid)
        if not ok:
            _exception(
                ExceptionKind.PAID_AFTER_EXPIRY,
                key=str(payment.pk),
                payment=payment,
                order=order,
                detail=_(
                    "%(ref)s (%(what)s) was paid after the booking lapsed or was cancelled. "
                    "Confirm it if a place is free, or refund."
                )
                % {"ref": order.reference, "what": order.description},
            )
            return
    else:
        donation = _record_donation(order, payment)
        order.donation = donation
    payment.fulfilled = True
    payment.save(update_fields=["fulfilled", "updated_at"])
    order.status = OrderStatus.PAID
    order.paid_at = payment.captured_at or timezone.now()
    order.save(update_fields=["status", "paid_at", "donation"])
    order.attempts.filter(status=AttemptStatus.STARTED).update(status=AttemptStatus.CLOSED)


def _record_donation(order: PaymentOrder, payment: Payment) -> Any:
    from apps.campaigns.models import Campaign, Fund
    from apps.devotees.services import find_or_create
    from apps.donations.services import record_online

    tenant = order.tenant
    intent = order.intent or {}
    fund = Fund.objects.get(pk=intent["fund"])
    campaign = Campaign.objects.filter(pk=as_uuid(intent.get("campaign"))).first()
    devotee = None
    if order.payer_phone:
        try:
            devotee = find_or_create(
                tenant=tenant,
                name=order.payer_name,
                phone=order.payer_phone,
                email=order.payer_email,
            )
        except ValidationError:
            devotee = None
    return record_online(
        tenant=tenant,
        amount_paise=payment.amount_paise,
        fund=fund,
        campaign=campaign if campaign and campaign.fund_id == fund.pk else None,
        payment_mode=_mode(payment),
        devotee=devotee,
        donor_name=order.payer_name,
        payment_reference=_receipt_reference(payment),
        donor_pan=intent.get("pan", ""),
        note=intent.get("note", ""),
        show_name_publicly=bool(intent.get("show_name")),
        received_at=payment.captured_at,
    )


def _exception(
    kind: str,
    *,
    key: str,
    detail: str,
    payment: Payment | None = None,
    order: PaymentOrder | None = None,
    settlement: Any = None,
) -> ReconciliationException:
    row, created = ReconciliationException.objects.get_or_create(
        kind=kind,
        key=key[:120],
        defaults={
            "detail": detail[:300],
            "payment": payment,
            "order": order,
            "settlement": settlement,
        },
    )
    if created:
        audit.record("payment.exception", obj=row, metadata={"kind": kind})
    return row


@transaction.atomic
def resolve_exception(
    *, actor: Any, tenant: Tenant, exception_id: Any, note: str, action: str = ""
) -> ReconciliationException:
    """Close a discrepancy. ``action="confirm"`` puts a late-paid booking back (if a
    place is free) or records a donation; refunds are made with ``refund``."""
    require_capability(actor, tenant, C.FINANCE_APPROVE)
    note = (note or "").strip()
    if not note:
        raise ValidationError(_("Please write what was done."))
    with tenant_context(tenant):
        row = (
            ReconciliationException.objects.select_for_update(of=("self",))
            .select_related("payment", "order")
            .filter(pk=as_uuid(exception_id))
            .first()
        )
        if row is None or row.status != ExceptionStatus.OPEN:
            raise ValidationError(_("This item is already closed."))
        if action == "confirm":
            if row.kind != ExceptionKind.PAID_AFTER_EXPIRY or row.payment is None:
                raise ValidationError(_("Only a late payment can be confirmed this way."))
            payment = Payment.objects.select_for_update().get(pk=row.payment.pk)
            if payment.order is None:
                raise ValidationError(_("This payment is not linked to a booking."))
            order = PaymentOrder.objects.select_for_update().get(pk=payment.order.pk)
            paid: dict[str, Any] = {
                "actor": actor,
                "tenant": tenant,
                "mode": _mode(payment),
                "reference": _receipt_reference(payment),
                "paid_at": payment.captured_at or timezone.now(),
            }
            if order.reservation_id:
                from apps.reservations import services as reservations

                reservations.reinstate_paid(reservation_id=order.reservation_id, **paid)
            else:
                from apps.sevas.services import reinstate_paid

                reinstate_paid(booking_id=order.booking_id, **paid)
            payment.fulfilled = True
            payment.save(update_fields=["fulfilled", "updated_at"])
            order.status, order.paid_at = OrderStatus.PAID, payment.captured_at
            order.save(update_fields=["status", "paid_at"])
        row.status = ExceptionStatus.RESOLVED
        row.resolved_by, row.resolved_at, row.resolution = actor, timezone.now(), note[:300]
        row.save()
    audit.record(
        "payment.exception_resolved",
        tenant=tenant,
        actor=actor,
        obj=row,
        metadata={"action": action},
    )
    return row


# --- Refunds ---------------------------------------------------------------------------------


def refund(
    *,
    actor: Any,
    tenant: Tenant,
    payment_id: Any,
    amount_paise: int,
    reason: str,
    idempotency_key: str,
    reference: str = "",
    deposit_return: bool = False,
) -> Refund:
    """Partial or full refund. The same ``idempotency_key`` always means the same
    refund (a double click or a retry never refunds twice).

    * Gateway: the gateway is asked to refund; its webhook / fetch completes it.
    * Direct UPI: the mutt sends the money back itself and records the UTR here.
    """
    require_capability(actor, tenant, C.FINANCE_APPROVE)
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError(_("Please give a reason for the refund."))
    if not re.match(r"^[A-Za-z0-9_-]{10,64}$", idempotency_key or ""):
        raise ValidationError(_("Please reload the page and try again."))
    with transaction.atomic(), tenant_context(tenant):
        existing = Refund.objects.filter(idempotency_key=idempotency_key).first()
        if existing is not None:
            return existing
        payment = (
            Payment.objects.select_for_update(of=("self",))
            .select_related("order", "order__booking", "order__reservation", "order__donation")
            .filter(pk=as_uuid(payment_id))
            .first()
        )
        if payment is None:
            raise ValidationError(_("That payment was not found."))
        if payment.status != PaymentStatus.CAPTURED:
            raise ValidationError(_("Only money that was received can be refunded."))
        if amount_paise <= 0 or amount_paise > payment.refundable_paise:
            raise ValidationError(
                _("You can refund at most %(n)s.") % {"n": format_inr(payment.refundable_paise)}
            )
        order = payment.order
        if payment.fulfilled and order is not None:
            if order.booking is not None and order.booking.status in ("CONFIRMED", "COMPLETED"):
                raise ValidationError(_("Cancel the booking first; then refund it."))
            reservation = order.reservation
            if reservation is not None:
                if reservation.status == "CONFIRMED":
                    raise ValidationError(_("Cancel the booking first; then refund it."))
                if reservation.status == "COMPLETED" and not deposit_return:
                    raise ValidationError(
                        _("After the booking, return the deposit from the booking's page.")
                    )
            if order.donation_id and amount_paise != payment.refundable_paise:
                raise ValidationError(_("A donation can only be refunded in full."))
        direct = payment.provider == Provider.UPI_DIRECT
        if direct and not reference.strip():
            raise ValidationError(
                _("Send the money back from the mutt's account first, then enter its UTR here.")
            )
        row = Refund.objects.create(
            payment=payment,
            idempotency_key=idempotency_key,
            amount_paise=amount_paise,
            status=RefundStatus.PROCESSED if direct else RefundStatus.PENDING,
            reference=reference.strip()[:80],
            reason=reason[:200],
            requested_by=actor,
            processed_at=timezone.now() if direct else None,
        )
        payment.refunded_paise += amount_paise  # reserved now; released if it fails
        payment.save(update_fields=["refunded_paise", "updated_at"])
        _after_refund_requested(payment, actor, amount_paise)
    audit.record(
        "payment.refund_requested",
        tenant=tenant,
        actor=actor,
        obj=row,
        metadata={"amount_paise": amount_paise, "payment": str(payment.pk)},
    )
    if not direct:
        _send_refund(tenant, row.pk)
    with tenant_context(tenant):
        row.refresh_from_db()
    return row


def _after_refund_requested(payment: Payment, actor: Any, amount_paise: int = 0) -> None:
    order = payment.order
    if order is None:
        return
    if order.booking_id:
        from apps.sevas.services import clear_refund_due

        clear_refund_due(order.tenant, order.booking_id)
    if order.reservation_id and amount_paise:
        from apps.reservations.services import refund_requested

        refund_requested(order.tenant, order.reservation_id, amount_paise)
    if order.donation_id and payment.fulfilled and payment.refunded_paise >= payment.amount_paise:
        from apps.donations.models import DonationStatus
        from apps.donations.services import void

        if order.donation is not None and order.donation.status == DonationStatus.RECORDED:
            void(
                actor=actor,
                tenant=order.tenant,
                donation_id=order.donation_id,
                reason=_("Refunded to the donor"),
            )


def _send_refund(tenant: Tenant, refund_id: Any) -> None:
    with tenant_context(tenant):
        row = Refund.objects.select_related("payment").get(pk=refund_id)
        account = PaymentAccount.objects.get(provider=row.payment.provider)
    try:
        result = for_account(account).refund(row.payment, row)
    except ProviderError as exc:
        _refund_failed(tenant, row.pk, str(exc))
        return
    except Exception as exc:  # network: leave PENDING; reconciliation asks again
        logger.warning("refund %s not sent: %s", row.pk, type(exc).__name__)
        return
    apply_refund(account, result, refund_row_id=row.pk)


def _refund_failed(tenant: Tenant, refund_id: Any, why: str) -> None:
    with transaction.atomic(), tenant_context(tenant):
        row = Refund.objects.select_for_update().get(pk=refund_id)
        if row.status != RefundStatus.PENDING:
            return
        row.status = RefundStatus.FAILED
        row.save(update_fields=["status"])
        payment = Payment.objects.select_for_update().get(pk=row.payment_id)
        payment.refunded_paise = max(payment.refunded_paise - row.amount_paise, 0)
        payment.save(update_fields=["refunded_paise", "updated_at"])
        _exception(
            ExceptionKind.REFUND_FAILED,
            key=str(row.pk),
            payment=payment,
            detail=(
                _("Refund of %(amt)s failed: %(why)s")
                % {"amt": format_inr(row.amount_paise), "why": why}
            )[:300],
        )


def apply_refund(
    account: PaymentAccount, pr: ProviderRefund, *, refund_row_id: Any = None
) -> Refund | None:
    """Bring a refund up to date from the gateway. PENDING → PROCESSED / FAILED; a
    processed refund never goes back. Unknown refunds (made in the gateway's own
    dashboard) are recorded too."""
    tenant = account.tenant
    with transaction.atomic(), tenant_context(tenant):
        payment = (
            Payment.objects.select_for_update()
            .filter(provider=account.provider, provider_payment_id=pr.payment_id)
            .first()
            if pr.payment_id
            else None
        )
        row = None
        if refund_row_id is not None:
            row = Refund.objects.select_for_update().get(pk=refund_row_id)
            payment = payment or Payment.objects.select_for_update().get(pk=row.payment_id)
        if payment is None:
            raise RetryLater(f"payment {pr.payment_id} not known yet")
        if row is None and pr.refund_id:
            row = (
                Refund.objects.select_for_update()
                .filter(payment=payment, provider_refund_id=pr.refund_id)
                .first()
            )
        if row is None and pr.our_key:
            row = Refund.objects.select_for_update().filter(idempotency_key=pr.our_key).first()
        if row is None:  # refunded outside MuttOS
            if pr.amount_paise > payment.amount_paise - payment.refunded_paise:
                _exception(
                    ExceptionKind.REFUND_FAILED,
                    key=f"external:{pr.refund_id}",
                    payment=payment,
                    detail=_("A refund made at %(gw)s is larger than what is left on the payment.")
                    % {"gw": account.get_provider_display()},
                )
                return None
            row = Refund.objects.create(
                payment=payment,
                idempotency_key=f"ext-{pr.refund_id}"[:64],
                amount_paise=pr.amount_paise,
                provider_refund_id=pr.refund_id,
                reason=_("Refunded in the %(gw)s dashboard")
                % {"gw": account.get_provider_display()},
            )
            payment.refunded_paise += pr.amount_paise
            payment.save(update_fields=["refunded_paise", "updated_at"])
        if pr.refund_id and not row.provider_refund_id:
            row.provider_refund_id = pr.refund_id
        if pr.reference and not row.reference:
            row.reference = pr.reference
        if row.status == RefundStatus.PENDING and pr.status == RefundStatus.PROCESSED:
            row.status, row.processed_at = RefundStatus.PROCESSED, timezone.now()
        elif row.status == RefundStatus.PENDING and pr.status == RefundStatus.FAILED:
            row.save()
            _refund_failed(tenant, row.pk, _("the gateway reported it failed"))
            row.refresh_from_db()
            return row
        elif (
            row.status == RefundStatus.FAILED
            and pr.status == RefundStatus.PROCESSED
            and payment.refunded_paise + row.amount_paise <= payment.amount_paise
        ):
            # a late success after a reported failure: the money did go back
            payment.refunded_paise += row.amount_paise
            payment.save(update_fields=["refunded_paise", "updated_at"])
            row.status, row.processed_at = RefundStatus.PROCESSED, timezone.now()
        row.save()
    audit.record(
        "payment.refund_updated",
        tenant=tenant,
        obj=row,
        metadata={"status": row.status, "amount_paise": row.amount_paise},
    )
    return row


def refresh_pending_refunds(tenant: Tenant) -> None:
    with tenant_context(tenant):
        rows = list(
            Refund.objects.filter(status=RefundStatus.PENDING)
            .exclude(payment__provider=Provider.UPI_DIRECT)
            .select_related("payment")
        )
        accts = {a.provider: a for a in PaymentAccount.objects.all()}
    for row in rows:
        account = accts.get(row.payment.provider)
        if account is None:
            continue
        try:
            gateway = for_account(account)
            result = (
                gateway.get_refund(row.payment, row)
                if row.provider_refund_id
                else gateway.refund(
                    row.payment, row
                )  # never reached the gateway: send again (same key)
            )
        except Exception as exc:
            logger.info("refund %s refresh failed: %s", row.pk, type(exc).__name__)
            continue
        apply_refund(account, result, refund_row_id=row.pk)


# --- Expiry ----------------------------------------------------------------------------------


def expire_holds(tenant: Tenant) -> int:
    """Website bookings whose time to pay ran out. A gateway is asked first (a payment
    may have succeeded while its webhook is still on the way)."""
    from apps.sevas.models import SevaBooking
    from apps.sevas.services import expire_hold

    now = timezone.now()
    with tenant_context(tenant):
        due = list(
            SevaBooking.objects.filter(
                status="RESERVED", channel="WEBSITE", hold_expires_at__lt=now
            ).values_list("pk", flat=True)
        )
    count = 0
    for booking_id in due:
        with tenant_context(tenant):
            order = PaymentOrder.objects.filter(booking_id=booking_id).first()
        if order is not None:
            sync_order(tenant, order)
            with tenant_context(tenant):
                order.refresh_from_db()
                if (
                    order.status == OrderStatus.PAID
                    or order.attempts.filter(status=AttemptStatus.CLAIMED).exists()
                ):
                    continue
        if expire_hold(tenant, booking_id):
            count += 1
            if order is not None:
                with transaction.atomic(), tenant_context(tenant):
                    PaymentOrder.objects.filter(pk=order.pk).exclude(
                        status=OrderStatus.PAID
                    ).update(status=OrderStatus.EXPIRED)
    with transaction.atomic(), tenant_context(tenant):  # bookings that lapsed / were cancelled
        PaymentOrder.objects.filter(
            purpose=Purpose.SEVA,
            status__in=[OrderStatus.CREATED, OrderStatus.PENDING],
            booking__status__in=["EXPIRED", "CANCELLED"],
        ).update(status=OrderStatus.EXPIRED)
        PaymentOrder.objects.filter(
            purpose=Purpose.RESOURCE,
            status__in=[OrderStatus.CREATED, OrderStatus.PENDING],
            reservation__status__in=["EXPIRED", "CANCELLED"],
        ).update(status=OrderStatus.EXPIRED)
    with transaction.atomic(), tenant_context(tenant):  # donation orders nobody paid
        PaymentOrder.objects.filter(
            purpose=Purpose.DONATION,
            status=OrderStatus.CREATED,
            expires_at__lt=now - timedelta(days=1),
        ).update(status=OrderStatus.EXPIRED)
    return count


# --- Reading ---------------------------------------------------------------------------------


def can_view(actor: Any, tenant: Tenant) -> bool:
    return any(
        has_capability(actor, tenant, cap)
        for cap in (C.PAYMENT_VERIFY, C.FINANCE_VIEW, C.FINANCE_APPROVE, C.PAYMENT_CONFIGURE)
    )


def require_view(actor: Any, tenant: Tenant) -> None:
    if not can_view(actor, tenant):
        raise PermissionDenied("payments")
