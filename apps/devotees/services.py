"""Find or record devotees. Counter staff look up by exact mobile number."""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext as _

from apps.identity.normalize import normalize_phone
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant

from .models import Devotee


def clean_phone(raw: str) -> str:
    raw = (raw or "").strip()
    return normalize_phone(raw) if raw else ""


def find_by_phone(tenant: Tenant, phone: str) -> Devotee | None:
    phone = clean_phone(phone)
    if not phone:
        return None
    with tenant_context(tenant):
        return Devotee.objects.filter(phone=phone).first()


@transaction.atomic
def find_or_create(
    *,
    tenant: Tenant,
    name: str,
    phone: str = "",
    email: str = "",
    gotra: str = "",
    nakshatra: str = "",
    actor: Any = None,
    update_existing: bool = False,
) -> Devotee:
    """Match by mobile number. Staff (``update_existing``) may correct an existing
    record; anonymous website visitors never change someone's stored details."""
    name = (name or "").strip()[:150]
    if not name:
        raise ValidationError(_("Please give the devotee's name."))
    phone = clean_phone(phone)
    with tenant_context(tenant):
        devotee = Devotee.objects.select_for_update().filter(phone=phone).first() if phone else None
        if devotee is None:
            return Devotee.objects.create(
                name=name,
                phone=phone,
                email=(email or "").strip()[:254],
                gotra=gotra.strip()[:80],
                nakshatra=nakshatra.strip()[:80],
                created_by=actor if getattr(actor, "pk", None) else None,
            )
        if update_existing:
            devotee.name = name
            if email:
                devotee.email = email.strip()[:254]
            if gotra:
                devotee.gotra = gotra.strip()[:80]
            if nakshatra:
                devotee.nakshatra = nakshatra.strip()[:80]
            devotee.save()
        return devotee
