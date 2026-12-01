"""Reading and maintaining a mutt's religious calendar. Nothing here calculates a
religious date: entries come from the mutt or from files the mutt imports."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.audit import service as audit
from apps.core.ids import as_uuid
from apps.identity.permissions import require_capability
from apps.identity.roles import Capability
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant

from .models import MANUAL_PRIORITY, BlackoutRule, CalendarSource, ReligiousDate, SourceKind

MAX_IMPORT_ROWS = 3000
CSV_COLUMNS = [
    "date",
    "festival",
    "tithi",
    "nakshatra",
    "paksha",
    "masa",
    "samvatsara",
    "tags",
    "seva_allowed",
    "notes",
]


@dataclass
class DayInfo:
    day: date
    entries: list[ReligiousDate] = field(default_factory=list)
    source: CalendarSource | None = None

    @property
    def seva_allowed(self) -> bool | None:
        for entry in self.entries:
            if entry.seva_allowed is not None:
                return entry.seva_allowed
        return None

    @property
    def tags(self) -> set[str]:
        return {t.lower() for e in self.entries for t in e.tags}

    @property
    def festivals(self) -> list[str]:
        return [e.festival_name for e in self.entries if e.festival_name]


def manual_source(tenant: Tenant) -> CalendarSource:
    with tenant_context(tenant):
        source, _created = CalendarSource.objects.get_or_create(
            kind=SourceKind.MANUAL,
            defaults={"name": "Mutt calendar", "priority": MANUAL_PRIORITY},
        )
        return source


def days(
    tenant: Tenant, start: date, end: date, *, public_only: bool = False
) -> dict[date, DayInfo]:
    """For each date, the entries of the highest-priority active source that has any."""
    with tenant_context(tenant):
        rows = (
            ReligiousDate.objects.filter(source__active=True, date__gte=start, date__lte=end)
            .select_related("source")
            .order_by("date", "-source__priority", "festival_name")
        )
        if public_only:
            rows = rows.filter(show_publicly=True)
        result: dict[date, DayInfo] = {}
        for row in rows:
            info = result.setdefault(row.date, DayInfo(row.date, source=row.source))
            if info.source is not None and row.source_id == info.source.pk:
                info.entries.append(row)
        return result


def day(tenant: Tenant, on: date) -> DayInfo:
    return days(tenant, on, on).get(on) or DayInfo(on)


def upcoming(tenant: Tenant, *, within_days: int = 60) -> list[ReligiousDate]:
    today = timezone.localdate()
    found = days(tenant, today, today + timedelta(days=within_days), public_only=True)
    return [e for info in found.values() for e in info.entries if e.festival_name]


def _tags(value: str) -> list[str]:
    return [t.strip()[:40] for t in re.split(r"[;,|]", value or "") if t.strip()][:10]


def _bool(value: str) -> bool | None:
    v = (value or "").strip().lower()
    if v in ("yes", "y", "true", "1", "allowed"):
        return True
    if v in ("no", "n", "false", "0", "not allowed", "none"):
        return False
    return None


@transaction.atomic
def add_entry(
    *,
    actor: Any,
    tenant: Tenant,
    on: date,
    festival_name: str = "",
    tithi: str = "",
    nakshatra: str = "",
    tags: str = "",
    seva_allowed: bool | None = None,
    notes: str = "",
    show_publicly: bool = True,
) -> ReligiousDate:
    require_capability(actor, tenant, Capability.CALENDAR_MANAGE)
    if not (festival_name or tithi or nakshatra or tags or seva_allowed is not None or notes):
        raise ValidationError(_("Write at least a festival name, a tithi or a note."))
    source = manual_source(tenant)
    with tenant_context(tenant):
        entry, _created = ReligiousDate.objects.update_or_create(
            source=source,
            date=on,
            festival_name=festival_name.strip()[:160],
            defaults={
                "tithi": tithi.strip()[:60],
                "nakshatra": nakshatra.strip()[:60],
                "tags": _tags(tags),
                "seva_allowed": seva_allowed,
                "notes": notes.strip()[:300],
                "show_publicly": show_publicly,
                "created_by": actor,
            },
        )
    audit.record("calendar.entry_saved", tenant=tenant, actor=actor, obj=entry, metadata={})
    return entry


def delete_entry(*, actor: Any, tenant: Tenant, entry_id: Any) -> None:
    require_capability(actor, tenant, Capability.CALENDAR_MANAGE)
    with tenant_context(tenant):
        entry = ReligiousDate.objects.filter(pk=as_uuid(entry_id)).first()
        if entry is None:
            raise ValidationError(_("That entry was not found."))
        audit.record("calendar.entry_deleted", tenant=tenant, actor=actor, obj=entry, metadata={})
        entry.delete()


def _parse_date(value: str) -> date:
    value = value.strip()
    for pattern in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            from datetime import datetime

            return datetime.strptime(value, pattern).date()
        except ValueError:
            continue
    raise ValueError(value)


@transaction.atomic
def import_file(
    *, actor: Any, tenant: Tenant, name: str, kind: str, content: bytes, version: str = ""
) -> tuple[CalendarSource, int]:
    """Import a CSV or ICS file as one source. Importing again under the same name
    replaces that source's dates. The mutt's own entries still win on any day."""
    require_capability(actor, tenant, Capability.CALENDAR_MANAGE)
    if kind not in (SourceKind.CSV, SourceKind.ICS):
        raise ValidationError(_("Choose a CSV or ICS file."))
    name = (name or "").strip()[:120] or _("Imported calendar")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValidationError(_("The file must be saved as UTF-8 text.")) from exc
    rows = _read_csv(text) if kind == SourceKind.CSV else _read_ics(text)
    if not rows:
        raise ValidationError(_("No dates were found in this file."))
    if len(rows) > MAX_IMPORT_ROWS:
        raise ValidationError(
            _("Please import at most %(n)s dates at a time.") % {"n": MAX_IMPORT_ROWS}
        )
    with tenant_context(tenant):
        source, _created = CalendarSource.objects.get_or_create(
            name=name, kind=kind, defaults={"priority": 100, "version": version[:60]}
        )
        source.version = version[:60] or source.version
        source.save()
        source.dates.all().delete()
        seen: set[tuple[date, str]] = set()
        objs = []
        for row in rows:
            key = (row["date"], row["festival_name"])
            if key in seen:
                continue
            seen.add(key)
            objs.append(ReligiousDate(tenant=tenant, source=source, created_by=actor, **row))
        ReligiousDate.objects.bulk_create(objs)
    audit.record(
        "calendar.imported",
        tenant=tenant,
        actor=actor,
        obj=source,
        metadata={"kind": kind, "count": len(objs)},
    )
    return source, len(objs)


def _read_csv(text: str) -> list[dict[str, Any]]:
    reader = csv.DictReader(io.StringIO(text))
    headers = [h.strip().lower() for h in (reader.fieldnames or [])]
    if "date" not in headers:
        raise ValidationError(
            _("The first row must name the columns, starting with 'date'. Allowed: %(cols)s")
            % {"cols": ", ".join(CSV_COLUMNS)}
        )
    rows = []
    for number, raw in enumerate(reader, start=2):
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        if not any(row.values()):
            continue
        try:
            on = _parse_date(row.get("date", ""))
        except ValueError as exc:
            raise ValidationError(
                _("Row %(n)s: '%(v)s' is not a date (use YYYY-MM-DD).")
                % {"n": number, "v": row.get("date", "")}
            ) from exc
        rows.append(
            {
                "date": on,
                "festival_name": row.get("festival", "")[:160],
                "tithi": row.get("tithi", "")[:60],
                "nakshatra": row.get("nakshatra", "")[:60],
                "paksha": row.get("paksha", "")[:30],
                "masa": row.get("masa", "")[:40],
                "samvatsara": row.get("samvatsara", "")[:40],
                "tags": _tags(row.get("tags", "")),
                "seva_allowed": _bool(row.get("seva_allowed", "")),
                "notes": row.get("notes", "")[:300],
            }
        )
    return rows


def _read_ics(text: str) -> list[dict[str, Any]]:
    """Minimal iCalendar reader: all-day or timed VEVENTs → date + summary."""
    unfolded = re.sub(r"\r?\n[ \t]", "", text)
    rows = []
    event: dict[str, str] | None = None
    for line in unfolded.splitlines():
        if line == "BEGIN:VEVENT":
            event = {}
        elif line == "END:VEVENT" and event is not None:
            start = event.get("DTSTART", "")
            match = re.match(r"(\d{4})(\d{2})(\d{2})", start)
            if match:
                y, m, d = (int(g) for g in match.groups())
                summary = event.get("SUMMARY", "").replace("\\,", ",").replace(r"\;", ";")
                rows.append(
                    {
                        "date": date(y, m, d),
                        "festival_name": summary[:160],
                        "notes": event.get("DESCRIPTION", "").replace("\\n", " ")[:300],
                    }
                )
            event = None
        elif event is not None and ":" in line:
            key, value = line.split(":", 1)
            event[key.split(";", 1)[0].upper()] = value.strip()
    return rows


@transaction.atomic
def add_blackout(
    *, actor: Any, tenant: Tenant, start: date, end: date, reason: str = "", seva: Any = None
) -> BlackoutRule:
    require_capability(actor, tenant, Capability.CALENDAR_MANAGE)
    if end < start:
        raise ValidationError(_("The end date must not be before the start date."))
    with tenant_context(tenant):
        rule = BlackoutRule.objects.create(
            start_date=start, end_date=end, reason=reason.strip()[:200], seva=seva
        )
    audit.record("calendar.blackout_added", tenant=tenant, actor=actor, obj=rule, metadata={})
    return rule


def delete_blackout(*, actor: Any, tenant: Tenant, rule_id: Any) -> None:
    require_capability(actor, tenant, Capability.CALENDAR_MANAGE)
    with tenant_context(tenant):
        rule = BlackoutRule.objects.filter(pk=as_uuid(rule_id)).first()
        if rule is None:
            raise ValidationError(_("That rule was not found."))
        audit.record("calendar.blackout_deleted", tenant=tenant, actor=actor, obj=rule, metadata={})
        rule.delete()


def toggle_source(*, actor: Any, tenant: Tenant, source_id: Any) -> CalendarSource:
    require_capability(actor, tenant, Capability.CALENDAR_MANAGE)
    with tenant_context(tenant):
        source = (
            CalendarSource.objects.filter(pk=as_uuid(source_id))
            .exclude(kind=SourceKind.MANUAL)
            .first()
        )
        if source is None:
            raise ValidationError(_("That calendar was not found."))
        source.active = not source.active
        source.save(update_fields=["active"])
    audit.record(
        "calendar.source_toggled",
        tenant=tenant,
        actor=actor,
        obj=source,
        metadata={"active": source.active},
    )
    return source
