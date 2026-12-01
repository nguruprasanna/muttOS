"""Tenant-controlled religious calendars.

The platform never calculates or decides religious dates. Each mutt chooses its own
sources: dates it enters itself, an imported CSV/ICS file, or (later) a published
source. For any date, the entry from the highest-priority active source wins, and the
mutt's own manual source always has the highest priority. That is the
"tenant overrides always win" rule.
"""

import uuid

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from apps.tenants.models import TenantOwnedModel


class SourceKind(models.TextChoices):
    MANUAL = "MANUAL", _("Entered by the mutt")
    CSV = "CSV", _("Imported CSV file")
    ICS = "ICS", _("Imported calendar file (ICS)")
    OFFICIAL_MUTT_SOURCE = "OFFICIAL_MUTT_SOURCE", _("Published by a mutt (imported)")
    CALCULATED_PROVIDER = "CALCULATED_PROVIDER", _("Calculated by a provider (not authoritative)")


MANUAL_PRIORITY = 1000  # the mutt's own entries always win


class CalendarSource(TenantOwnedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(_("name"), max_length=120)
    kind = models.CharField(max_length=24, choices=SourceKind.choices)
    version = models.CharField(_("version / year"), max_length=60, blank=True)
    notes = models.TextField(_("notes"), blank=True)
    priority = models.PositiveSmallIntegerField(default=100)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-priority", "name"]
        constraints = [
            # One "entered by the mutt" source per tenant.
            models.UniqueConstraint(
                fields=["tenant"], condition=Q(kind="MANUAL"), name="one_manual_calendar_source"
            ),
        ]

    def __str__(self) -> str:
        return self.name


class ReligiousDate(TenantOwnedModel):
    """One day in one source. Text fields hold what the source says; nothing is derived."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    source = models.ForeignKey(CalendarSource, on_delete=models.CASCADE, related_name="dates")
    date = models.DateField(_("date"))
    festival_name = models.CharField(_("festival / observance"), max_length=160, blank=True)
    tithi = models.CharField(_("tithi"), max_length=60, blank=True)
    nakshatra = models.CharField(_("nakshatra"), max_length=60, blank=True)
    paksha = models.CharField(_("paksha"), max_length=30, blank=True)
    masa = models.CharField(_("masa"), max_length=40, blank=True)
    samvatsara = models.CharField(_("samvatsara"), max_length=40, blank=True)
    # Words such as "Ekadashi" or "Eclipse" that seva rules can refer to.
    tags = ArrayField(models.CharField(max_length=40), blank=True, default=list)
    # None = the source says nothing; False = no sevas this day (as the source states).
    seva_allowed = models.BooleanField(_("sevas allowed"), null=True, blank=True)
    show_publicly = models.BooleanField(_("show on the website"), default=True)
    notes = models.CharField(_("notes"), max_length=300, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        ordering = ["date", "festival_name"]
        indexes = [models.Index(fields=["tenant", "date"])]
        constraints = [
            models.UniqueConstraint(
                fields=["source", "date", "festival_name"], name="one_entry_per_source_day_name"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.date} {self.festival_name}".strip()


class BlackoutRule(TenantOwnedModel):
    """Dates on which no booking is taken: for every seva, or for one seva."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    seva = models.ForeignKey(
        "sevas.Seva", null=True, blank=True, on_delete=models.CASCADE, related_name="blackouts"
    )
    start_date = models.DateField(_("from"))
    end_date = models.DateField(_("to"))
    reason = models.CharField(_("reason"), max_length=200, blank=True)

    class Meta:
        ordering = ["start_date"]
        constraints = [
            models.CheckConstraint(
                condition=Q(end_date__gte=models.F("start_date")), name="blackout_dates_in_order"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.start_date}–{self.end_date}"
