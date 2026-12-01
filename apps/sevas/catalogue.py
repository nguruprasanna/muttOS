"""Maintaining the seva catalogue (``seva.manage``)."""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from apps.audit import service as audit
from apps.identity.permissions import require_capability
from apps.identity.roles import Capability
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant

from .models import SankalpaFieldDefinition, Seva, SevaTranslation

DEFAULT_FIELDS = ["Gotra", "Nakshatra"]


@transaction.atomic
def save_seva(*, actor: Any, tenant: Tenant, seva: Seva) -> Seva:
    require_capability(actor, tenant, Capability.SEVA_MANAGE)
    if seva.weekdays and any(d not in range(7) for d in seva.weekdays):
        raise ValidationError(_("Unknown day of the week."))
    with tenant_context(tenant):
        seva.save()
    ensure_default_fields(tenant)
    audit.record(
        "seva.saved",
        tenant=tenant,
        actor=actor,
        obj=seva,
        metadata={"amount_paise": seva.amount_paise, "active": seva.active},
    )
    return seva


@transaction.atomic
def save_field(*, actor: Any, tenant: Tenant, field: SankalpaFieldDefinition) -> None:
    require_capability(actor, tenant, Capability.SEVA_MANAGE)
    if field.kind == "CHOICE" and not field.choice_list:
        raise ValidationError(_("Add the choices, one per line."))
    with tenant_context(tenant):
        field.save()
    audit.record("seva.field_saved", tenant=tenant, actor=actor, obj=field, metadata={})


def delete_field(*, actor: Any, tenant: Tenant, field_id: Any) -> None:
    require_capability(actor, tenant, Capability.SEVA_MANAGE)
    with tenant_context(tenant):
        field = (
            SankalpaFieldDefinition.objects.filter(pk=int(field_id)).first()
            if str(field_id).isdigit()
            else None
        )
        if field is None:
            raise ValidationError(_("That field was not found."))
        field.active = False  # kept: old bookings refer to it
        field.save(update_fields=["active"])
    audit.record("seva.field_removed", tenant=tenant, actor=actor, obj=field, metadata={})


@transaction.atomic
def save_translation(
    *, actor: Any, tenant: Tenant, seva: Seva, language: str, name: str, description: str
) -> None:
    from django.conf import settings

    require_capability(actor, tenant, Capability.SEVA_MANAGE)
    if language not in dict(settings.LANGUAGES):
        raise ValidationError(_("Unknown language."))
    with tenant_context(tenant):
        if not name.strip():
            SevaTranslation.objects.filter(seva=seva, language=language).delete()
            return
        SevaTranslation.objects.update_or_create(
            seva=seva,
            language=language,
            defaults={"name": name.strip()[:120], "description": description.strip()},
        )
    audit.record(
        "seva.translation_saved",
        tenant=tenant,
        actor=actor,
        obj=seva,
        metadata={"language": language},
    )


def ensure_default_fields(tenant: Tenant) -> None:
    """Optional gotra/nakshatra fields for a new catalogue (the mutt can change them)."""
    with tenant_context(tenant):
        if SankalpaFieldDefinition.objects.exists():
            return
        for i, label in enumerate(DEFAULT_FIELDS):
            SankalpaFieldDefinition.objects.create(label=label, position=i)


def translated(seva: Seva, language: str) -> tuple[str, str]:
    with tenant_context(seva.tenant):
        t = SevaTranslation.objects.filter(seva=seva, language=language).first()
    return (t.name, t.description or seva.description) if t else (seva.name, seva.description)
