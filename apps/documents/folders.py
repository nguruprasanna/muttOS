"""The folder layout used in every tenant's storage (blueprint layout)."""

from datetime import date
from typing import Any

from django.utils.translation import gettext_lazy as _

# key -> (path template, label, selectable by staff in the Files screen)
FOLDERS: dict[str, tuple[tuple[str, ...], Any, bool]] = {
    "documents": (("Mutt Documents",), _("Mutt documents"), True),
    "committees": (("Committees",), _("Committees"), True),
    "campaigns": (("Campaigns",), _("Campaigns"), True),
    "sevas": (("Sevas",), _("Sevas"), True),
    "gallery": (("Gallery", "{year}"), _("Website photos"), False),
    "website_documents": (("Website documents",), _("Website documents"), False),
    "finance_expenses": (("Finance", "{fy}", "Expenses"), _("Expenses"), False),
    "finance_donations": (("Finance", "{fy}", "Donations"), _("Donations"), False),
    "finance_receipts": (("Finance", "{fy}", "Receipts"), _("Receipts"), False),
    "whatsapp_inbox": (("WhatsApp Inbox",), _("WhatsApp inbox"), False),
}


def financial_year(day: date) -> str:
    """Indian financial year (April–March), e.g. 2026-27."""
    start = day.year if day.month >= 4 else day.year - 1
    return f"{start}-{str(start + 1)[-2:]}"


def resolve(key: str, day: date) -> tuple[str, ...]:
    template = FOLDERS[key][0]
    return tuple(part.format(year=day.year, fy=financial_year(day)) for part in template)


def staff_choices() -> list[tuple[str, str]]:
    return [(key, str(label)) for key, (_t, label, selectable) in FOLDERS.items() if selectable]
