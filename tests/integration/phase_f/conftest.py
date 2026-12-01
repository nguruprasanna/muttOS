"""Fixtures for Phase F (halls and rooms). Reuses the Phase D/E fixtures."""

from datetime import time, timedelta
from typing import Any

import pytest
from django.utils import timezone

from apps.reservations.models import BookingUnit, CancellationRule, Resource, ResourceSlot
from apps.tenants.context import tenant_context
from tests.integration.phase_d import conftest as phase_d
from tests.integration.phase_e import conftest as phase_e

mutt = phase_d.mutt
other = phase_d.other
staff = phase_d.staff
devotee = phase_d.devotee
member = phase_d.member
upi = phase_e.upi
mock_gw = phase_e.mock_gw


def make_hall(tenant: Any, **fields: Any) -> Resource:
    defaults: dict[str, Any] = {
        "name": "Main hall",
        "capacity": 300,
        "deposit_paise": 2_000_00,
        "notice_hours": 24,
    }
    defaults.update(fields)
    with tenant_context(tenant):
        return Resource.objects.create(**defaults)


def make_slot(
    resource: Resource, name: str = "Morning", start: int = 6, end: int = 14, rent: int = 5_000_00
) -> ResourceSlot:
    with tenant_context(resource.tenant):
        return ResourceSlot.objects.create(
            resource=resource,
            name=name,
            start_time=time(start),
            end_time=time(end),
            rent_paise=rent,
        )


def make_room(tenant: Any, **fields: Any) -> Resource:
    defaults: dict[str, Any] = {
        "name": "Guest room 1",
        "kind": "ROOM",
        "unit": BookingUnit.NIGHT,
        "nightly_rate_paise": 800_00,
        "deposit_paise": 500_00,
        "check_in_time": time(12),
        "check_out_time": time(11),
        "max_nights": 3,
        "capacity": 4,
        "notice_hours": 2,
    }
    defaults.update(fields)
    with tenant_context(tenant):
        return Resource.objects.create(**defaults)


def policy(resource: Resource, *rules: tuple[int, int]) -> None:
    with tenant_context(resource.tenant):
        for days, percent in rules:
            CancellationRule.objects.create(
                resource=resource, days_before=days, refund_percent=percent
            )


def in_days(n: int) -> Any:
    return timezone.localdate() + timedelta(days=n)


@pytest.fixture
def hall(mutt):  # type: ignore[no-untyped-def]
    tenant, _owner = mutt
    resource = make_hall(tenant)
    morning = make_slot(resource, "Morning", 6, 14, 5_000_00)
    evening = make_slot(resource, "Evening", 15, 23, 5_000_00)
    full = make_slot(resource, "Full day", 6, 23, 9_000_00)
    return resource, {"morning": morning, "evening": evening, "full": full}


__all__ = ["in_days", "make_hall", "make_room", "make_slot", "policy"]
