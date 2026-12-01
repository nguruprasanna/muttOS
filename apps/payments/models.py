"""Payments: each mutt is paid DIRECTLY (its own UPI QR / UPI ID, or its own Razorpay
or Cashfree merchant account). The platform never holds a mutt's money.

* ``PaymentAccount``   – a mutt's payment method and (encrypted) credentials.
* ``PaymentOrder``     – what is being paid for (a seva booking, a hall / room
  booking or a donation).
* ``PaymentAttempt``   – one try to pay an order (a gateway checkout or a UPI claim).
* ``Payment``          – money the provider (or the mutt, for direct UPI) says moved.
* ``PaymentWebhook``   – every provider event, stored raw BEFORE processing; immutable.
* ``Refund``           – partial or full, idempotent by our own key.
* ``Settlement`` / ``SettlementItem`` – gateway payouts to the mutt's bank.
* ``BankCredit``       – a credit seen on the mutt's bank statement (direct UPI).
* ``ReconciliationException`` – any discrepancy; a task for the accounts team.

Money is integer paise in INR only. State changes go through ``apps.payments.services``.
"""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from apps.tenants.models import TenantOwnedModel

CURRENCY = "INR"


class Provider(models.TextChoices):
    UPI_DIRECT = "UPI_DIRECT", _("UPI to the mutt's own account (QR / UPI ID)")
    RAZORPAY = "RAZORPAY", _("Razorpay")
    CASHFREE = "CASHFREE", _("Cashfree")
    MOCK = "MOCK", _("Test gateway (development only)")


GATEWAYS = (Provider.RAZORPAY, Provider.CASHFREE, Provider.MOCK)


class AccountMode(models.TextChoices):
    TEST = "TEST", _("Test / sandbox")
    LIVE = "LIVE", _("Live")


class PaymentAccount(TenantOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    provider = models.CharField(max_length=10, choices=Provider.choices)
    enabled = models.BooleanField(default=False)
    mode = models.CharField(max_length=4, choices=AccountMode.choices, default=AccountMode.TEST)
    # Gateways: the mutt's OWN merchant credentials. Secrets are encrypted, bound to
    # this row, and never shown again or logged.
    key_id = models.CharField(_("key / client id"), max_length=120, blank=True)
    secret_enc = models.BinaryField(null=True, blank=True, editable=False)
    webhook_secret_enc = models.BinaryField(null=True, blank=True, editable=False)
    # Direct UPI
    upi_id = models.CharField(_("UPI ID"), max_length=100, blank=True)
    payee_name = models.CharField(_("account name shown in UPI apps"), max_length=100, blank=True)
    qr_image = models.BinaryField(null=True, blank=True, editable=False)
    qr_content_type = models.CharField(max_length=20, blank=True)
    qr_with_amount = models.BooleanField(
        _("also show a QR code with the amount filled in (made from the UPI ID)"), default=False
    )
    instructions = models.CharField(_("note for devotees"), max_length=300, blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["tenant", "provider"], name="one_account_per_provider")
        ]

    def __str__(self) -> str:
        return self.get_provider_display()

    @property
    def has_secret(self) -> bool:
        return bool(self.secret_enc)

    @property
    def has_qr(self) -> bool:
        return bool(self.qr_image)


class Purpose(models.TextChoices):
    SEVA = "SEVA", _("Seva booking")
    DONATION = "DONATION", _("Donation")
    RESOURCE = "RESOURCE", _("Hall / room booking")


# Orders that hold something (a seva place, a hall's time) while the devotee pays.
HOLDING_PURPOSES = ("SEVA", "RESOURCE")


class OrderStatus(models.TextChoices):
    CREATED = "ORDER_CREATED", _("Waiting for payment")
    PENDING = "PAYMENT_PENDING", _("Payment being checked")
    PAID = "PAID", _("Paid")
    EXPIRED = "EXPIRED", _("Expired")
    CANCELLED = "CANCELLED", _("Cancelled")


class PaymentOrder(TenantOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    reference = models.CharField(max_length=12)  # short code devotees write in the UPI note
    public_token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    idempotency_key = models.CharField(max_length=64)
    purpose = models.CharField(max_length=8, choices=Purpose.choices)
    booking = models.OneToOneField(
        "sevas.SevaBooking",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="payment_order",
    )
    reservation = models.OneToOneField(
        "reservations.Reservation",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="payment_order",
    )
    donation = models.OneToOneField(  # set when the payment is captured
        "donations.Donation",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="payment_order",
    )
    # What to record once paid (donations): fund, campaign, donor details. No secrets.
    intent = models.JSONField(default=dict, blank=True)
    description = models.CharField(max_length=200)
    amount_paise = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3, default=CURRENCY, editable=False)
    status = models.CharField(
        max_length=16, choices=OrderStatus.choices, default=OrderStatus.CREATED
    )
    payer_name = models.CharField(max_length=150)
    payer_phone = models.CharField(max_length=20, blank=True)
    payer_email = models.EmailField(blank=True)
    expires_at = models.DateTimeField()
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["tenant", "status"]),
            models.Index(fields=["tenant", "created_at"]),
        ]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "reference"], name="order_reference_unique"),
            models.UniqueConstraint(
                fields=["tenant", "idempotency_key"], name="order_idempotency_unique"
            ),
            models.CheckConstraint(condition=Q(amount_paise__gt=0), name="order_amount_positive"),
            models.CheckConstraint(condition=Q(currency="INR"), name="order_currency_inr"),
            models.CheckConstraint(
                condition=~Q(purpose="SEVA") | Q(booking__isnull=False),
                name="seva_order_has_booking",
            ),
            models.CheckConstraint(
                condition=~Q(purpose="RESOURCE") | Q(reservation__isnull=False),
                name="resource_order_has_reservation",
            ),
        ]

    def __str__(self) -> str:
        return self.reference


class AttemptStatus(models.TextChoices):
    STARTED = "STARTED", _("Started")
    CLAIMED = "CLAIMED", _("Devotee says paid – to verify")
    VERIFIED = "VERIFIED", _("Verified")
    REJECTED = "REJECTED", _("Not received")
    CLOSED = "CLOSED", _("Closed")


class PaymentAttempt(TenantOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(PaymentOrder, on_delete=models.PROTECT, related_name="attempts")
    provider = models.CharField(max_length=10, choices=Provider.choices)
    provider_order_id = models.CharField(max_length=80, blank=True)
    checkout_url = models.URLField(max_length=500, blank=True)
    status = models.CharField(
        max_length=8, choices=AttemptStatus.choices, default=AttemptStatus.STARTED
    )
    # Direct UPI: what the devotee told us; verified by the accounts team.
    claimed_utr = models.CharField(_("UPI transaction ID (UTR)"), max_length=22, blank=True)
    claimed_at = models.DateTimeField(null=True, blank=True)
    payer_vpa = models.CharField(max_length=100, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["tenant", "status"])]
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "provider_order_id"],
                condition=~Q(provider_order_id=""),
                name="attempt_provider_order_unique",
            ),
            models.CheckConstraint(
                condition=~Q(status="CLAIMED") | ~Q(claimed_utr=""), name="claim_has_utr"
            ),
        ]


class PaymentStatus(models.TextChoices):
    # Provider truth only moves forward: PENDING → FAILED → CAPTURED (a late success
    # may follow a failure; nothing moves a captured payment backwards).
    PENDING = "PAYMENT_PENDING", _("Pending")
    FAILED = "PAYMENT_FAILED", _("Failed")
    CAPTURED = "PAYMENT_CAPTURED", _("Received")


STATUS_RANK = {PaymentStatus.PENDING: 0, PaymentStatus.FAILED: 1, PaymentStatus.CAPTURED: 2}


class Payment(TenantOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    order = models.ForeignKey(
        PaymentOrder, null=True, blank=True, on_delete=models.PROTECT, related_name="payments"
    )
    attempt = models.ForeignKey(
        PaymentAttempt, null=True, blank=True, on_delete=models.PROTECT, related_name="payments"
    )
    provider = models.CharField(max_length=10, choices=Provider.choices)
    # Gateways: their payment id. Direct UPI: "UTR:<12 digits>" – so one UTR can never
    # pay for two things.
    provider_payment_id = models.CharField(max_length=80)
    amount_paise = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3, default=CURRENCY)
    status = models.CharField(max_length=16, choices=PaymentStatus.choices)
    # Some gateways refund against their own order id (Cashfree: CFPay_…).
    gateway_order_id = models.CharField(max_length=80, blank=True)
    method = models.CharField(max_length=20, blank=True)  # upi, card, netbanking, wallet…
    bank_reference = models.CharField(_("UTR / bank reference"), max_length=40, blank=True)
    captured_at = models.DateTimeField(null=True, blank=True)
    refunded_paise = models.PositiveBigIntegerField(default=0)
    fulfilled = models.BooleanField(default=False)  # booking confirmed / donation recorded
    settled_at = models.DateTimeField(null=True, blank=True)
    settlement = models.ForeignKey(
        "Settlement", null=True, blank=True, on_delete=models.SET_NULL, related_name="payments"
    )
    verified_by = models.ForeignKey(  # direct UPI: who checked the bank
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    raw_status = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["tenant", "status"]),
            models.Index(fields=["tenant", "captured_at"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "provider", "provider_payment_id"],
                name="payment_provider_id_unique",
            ),
            models.CheckConstraint(condition=Q(currency="INR"), name="payment_currency_inr"),
            models.CheckConstraint(
                condition=Q(refunded_paise__lte=F("amount_paise")), name="refund_not_above_payment"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.get_provider_display()} {self.provider_payment_id}"

    @property
    def refundable_paise(self) -> int:
        return (
            self.amount_paise - self.refunded_paise if self.status == PaymentStatus.CAPTURED else 0
        )


class PaymentWebhook(TenantOwnedModel):
    """The raw provider event, stored before anything is done with it. A database
    trigger refuses changes to the raw columns and refuses deletes."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    account = models.ForeignKey(PaymentAccount, on_delete=models.PROTECT, related_name="webhooks")
    provider = models.CharField(max_length=10, choices=Provider.choices)
    provider_event_id = models.CharField(max_length=120)
    event_type = models.CharField(max_length=60, blank=True)
    payload_hash = models.CharField(max_length=64)
    raw_body = models.TextField()
    headers = models.JSONField(default=dict)  # signature headers only (no cookies/auth)
    received_at = models.DateTimeField(auto_now_add=True)
    verified = models.BooleanField(default=False)
    processed_at = models.DateTimeField(null=True, blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["-received_at"]
        constraints = [
            # Only VERIFIED events reserve an event id, so a forged request can never
            # "use up" the id of a real event that arrives later.
            models.UniqueConstraint(
                fields=["provider", "provider_event_id"],
                condition=Q(verified=True),
                name="webhook_event_unique",
            )
        ]


class RefundStatus(models.TextChoices):
    PENDING = "PENDING", _("Refund in progress")
    PROCESSED = "PROCESSED", _("Refunded")
    FAILED = "FAILED", _("Refund failed")


class Refund(TenantOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name="refunds")
    idempotency_key = models.CharField(max_length=64)
    amount_paise = models.PositiveBigIntegerField()
    status = models.CharField(
        max_length=9, choices=RefundStatus.choices, default=RefundStatus.PENDING
    )
    provider_refund_id = models.CharField(max_length=80, blank=True)
    reference = models.CharField(_("refund reference (UTR)"), max_length=80, blank=True)
    reason = models.CharField(max_length=200)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "idempotency_key"], name="refund_idempotency_unique"
            ),
            models.UniqueConstraint(
                fields=["payment", "provider_refund_id"],
                condition=~Q(provider_refund_id=""),
                name="refund_provider_id_unique",
            ),
            models.CheckConstraint(condition=Q(amount_paise__gt=0), name="refund_amount_positive"),
        ]


class Settlement(TenantOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    provider = models.CharField(max_length=10, choices=Provider.choices)
    provider_settlement_id = models.CharField(max_length=80)
    utr = models.CharField(max_length=40, blank=True)
    amount_paise = models.BigIntegerField()  # credited to the mutt's bank
    fees_paise = models.BigIntegerField(default=0)
    tax_paise = models.BigIntegerField(default=0)
    settled_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-settled_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "provider", "provider_settlement_id"], name="settlement_unique"
            )
        ]


class SettlementItem(TenantOwnedModel):
    settlement = models.ForeignKey(Settlement, on_delete=models.CASCADE, related_name="items")
    payment = models.ForeignKey(
        Payment, null=True, blank=True, on_delete=models.SET_NULL, related_name="settlement_items"
    )
    provider_payment_id = models.CharField(max_length=80)
    kind = models.CharField(max_length=12, default="payment")  # payment / refund / adjustment
    amount_paise = models.BigIntegerField()
    fee_paise = models.BigIntegerField(default=0)
    tax_paise = models.BigIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["settlement", "provider_payment_id", "kind"], name="settlement_item_unique"
            )
        ]


class CreditSource(models.TextChoices):
    STATEMENT = "STATEMENT", _("Bank statement")
    MANUAL = "MANUAL", _("Entered by hand")


class BankCredit(TenantOwnedModel):
    """Money seen arriving in the mutt's own account (direct UPI / transfers)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.CharField(max_length=9, choices=CreditSource.choices)
    credited_on = models.DateField()
    amount_paise = models.PositiveBigIntegerField()
    utr = models.CharField(_("UTR / reference"), max_length=40, blank=True)
    narration = models.CharField(max_length=300, blank=True)
    payment = models.OneToOneField(
        Payment, null=True, blank=True, on_delete=models.SET_NULL, related_name="bank_credit"
    )
    ignored = models.BooleanField(default=False)  # not a devotee payment (interest, etc.)
    import_batch = models.UUIDField(null=True, blank=True)
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-credited_on", "-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "utr", "amount_paise", "credited_on"],
                condition=~Q(utr=""),
                name="bank_credit_once",
            ),
            models.CheckConstraint(condition=Q(amount_paise__gt=0), name="credit_amount_positive"),
        ]


class ExceptionKind(models.TextChoices):
    AMOUNT_MISMATCH = "AMOUNT_MISMATCH", _("Amount paid differs from the amount due")
    DUPLICATE_PAYMENT = "DUPLICATE_PAYMENT", _("Paid more than once")
    PAID_AFTER_EXPIRY = "PAID_AFTER_EXPIRY", _("Paid after the booking had lapsed")
    MISSING_INTERNAL = "MISSING_INTERNAL", _("Provider has a payment we do not")
    NOT_SETTLED = "NOT_SETTLED", _("Received but not yet paid out to the bank")
    SETTLEMENT_MISMATCH = "SETTLEMENT_MISMATCH", _("Payout total does not add up")
    REFUND_FAILED = "REFUND_FAILED", _("Refund failed")
    NOT_IN_BANK = "NOT_IN_BANK", _("Verified UPI payment missing from the bank statement")


class ExceptionStatus(models.TextChoices):
    OPEN = "OPEN", _("Open")
    RESOLVED = "RESOLVED", _("Resolved")


class ReconciliationException(TenantOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    kind = models.CharField(max_length=20, choices=ExceptionKind.choices)
    status = models.CharField(
        max_length=8, choices=ExceptionStatus.choices, default=ExceptionStatus.OPEN
    )
    payment = models.ForeignKey(
        Payment, null=True, blank=True, on_delete=models.PROTECT, related_name="exceptions"
    )
    order = models.ForeignKey(
        PaymentOrder, null=True, blank=True, on_delete=models.PROTECT, related_name="exceptions"
    )
    settlement = models.ForeignKey(
        Settlement, null=True, blank=True, on_delete=models.PROTECT, related_name="exceptions"
    )
    key = models.CharField(max_length=120)  # de-duplicates repeated nightly runs
    detail = models.CharField(max_length=300)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    resolution = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "kind", "key"], name="exception_once"),
            models.CheckConstraint(
                condition=Q(status="OPEN") | ~Q(resolution=""), name="resolved_has_note"
            ),
        ]


class MockGatewayRecord(models.Model):
    """State of the built-in TEST gateway (development and tests only): its orders,
    payments, refunds and payouts, so the mock answers API calls like a real one."""

    account_id = models.UUIDField()
    kind = models.CharField(max_length=12)  # order / payment / refund / settlement
    key = models.CharField(max_length=80)
    data = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["kind", "key"], name="mock_record_unique")]

    def __str__(self) -> str:
        return f"{self.kind} {self.key}"
