"""Plans decide how much SERVER (platform S3/disk) storage a mutt gets and the largest
file it may upload. Google Drive space is the mutt's own and does not count.

Plans are platform data (not tenant-owned): platform admins edit them; until online
payments arrive (Phase E) a platform admin assigns a mutt's plan by hand.
"""

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

MB = 1024 * 1024
GB = 1024 * MB


class StoragePlan(models.Model):
    code = models.SlugField(unique=True)
    name = models.CharField(max_length=80)
    monthly_price_paise = models.PositiveIntegerField(_("price per month (paise)"), default=0)
    storage_quota_bytes = models.PositiveBigIntegerField(_("server storage"))
    max_upload_bytes = models.PositiveBigIntegerField(_("largest single file"))
    allow_video = models.BooleanField(_("videos allowed"), default=True)
    # Razorpay / Cashfree checkout (the mutt's own merchant account). Direct UPI by
    # QR / UPI ID is available on every plan.
    allow_gateways = models.BooleanField(_("online payment gateways"), default=False)
    # Halls / rooms a mutt may offer for booking. Empty = no limit.
    max_resources = models.PositiveSmallIntegerField(
        _("halls / rooms offered (empty = no limit)"), null=True, blank=True
    )
    is_default = models.BooleanField(_("default for new mutts"), default=False)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "monthly_price_paise"]
        constraints = [
            models.UniqueConstraint(
                fields=["is_default"],
                condition=models.Q(is_default=True),
                name="single_default_plan",
            ),
        ]

    def __str__(self) -> str:
        return self.name

    @property
    def monthly_price_rupees(self) -> int:
        return self.monthly_price_paise // 100


class TenantPlan(models.Model):
    """Which plan a mutt is on. No row = the default plan."""

    tenant = models.OneToOneField(
        "tenants.Tenant", on_delete=models.CASCADE, related_name="plan_assignment"
    )
    plan = models.ForeignKey(StoragePlan, on_delete=models.PROTECT, related_name="+")
    valid_until = models.DateField(null=True, blank=True)
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    assigned_at = models.DateTimeField(auto_now=True)
    note = models.CharField(max_length=200, blank=True)

    def __str__(self) -> str:
        return f"{self.tenant_id} → {self.plan}"
