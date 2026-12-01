"""Funds (where money goes) and campaigns (time-bound appeals for a fund)."""

import uuid

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils.translation import gettext_lazy as _

from apps.tenants.models import TenantOwnedModel


class Fund(TenantOwnedModel):
    """A purpose money is kept for: general, annadhana, renovation, goshala …

    ``eligible_80g`` is set ONLY by the mutt's accountant (``tax.configure``); the
    platform never infers it from the fund's name or purpose."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(_("name"), max_length=120)
    purpose = models.CharField(_("purpose"), max_length=300, blank=True)
    restricted = models.BooleanField(
        _("restricted (money may be used only for this purpose)"), default=False
    )
    eligible_80g = models.BooleanField(
        _("donations to this fund may get an 80G receipt"), default=False
    )
    is_general = models.BooleanField(default=False)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-is_general", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["tenant"], condition=Q(is_general=True), name="one_general_fund"
            ),
            models.UniqueConstraint(fields=["tenant", "name"], name="unique_fund_name"),
        ]

    def __str__(self) -> str:
        return self.name


class CampaignStatus(models.TextChoices):
    DRAFT = "DRAFT", _("Draft (not on the website)")
    ACTIVE = "ACTIVE", _("Active")
    CLOSED = "CLOSED", _("Closed")


class Campaign(TenantOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    fund = models.ForeignKey(Fund, on_delete=models.PROTECT, related_name="campaigns")
    title = models.CharField(_("title"), max_length=150)
    slug = models.SlugField(max_length=80)
    summary = models.CharField(_("one-line summary"), max_length=250, blank=True)
    story = models.TextField(_("story"), blank=True)
    target_paise = models.PositiveBigIntegerField(_("target (paise)"), null=True, blank=True)
    starts_on = models.DateField(_("starts"), null=True, blank=True)
    ends_on = models.DateField(_("ends"), null=True, blank=True)
    status = models.CharField(
        max_length=8, choices=CampaignStatus.choices, default=CampaignStatus.DRAFT
    )
    cover = models.ForeignKey(
        settings.WAGTAILIMAGES_IMAGE_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(fields=["tenant", "slug"], name="unique_campaign_slug"),
            models.CheckConstraint(
                condition=Q(ends_on__isnull=True)
                | Q(starts_on__isnull=True)
                | Q(ends_on__gte=F("starts_on")),
                name="campaign_dates_in_order",
            ),
        ]

    def __str__(self) -> str:
        return self.title
