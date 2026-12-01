"""Blueprint gate 3: 20+ simultaneous requests for one hall slot → exactly one
confirmed booking. Each request runs in its own thread with its own database
connection as the restricted runtime role (RLS applies), like real web workers."""

import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import time, timedelta
from typing import Any

import pytest
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import connection, connections
from django.db.backends.signals import connection_created
from django.utils import timezone

from apps.identity.roles import Role
from apps.reservations import services
from apps.reservations.models import Reservation, Resource, ResourceSlot
from apps.tenants.context import tenant_context
from tests.factories import add_member, make_tenant, make_user

REQUESTS = 24


def _worker_threads_use_app_role(sender: Any, connection: Any, **kwargs: Any) -> None:
    if threading.current_thread() is threading.main_thread():
        return
    with connection.cursor() as cursor:
        cursor.execute(f"SET ROLE {connection.ops.quote_name(settings.DB_APP_ROLE)}")


@pytest.fixture
def world(transactional_db: Any) -> Iterator[dict[str, Any]]:
    connection_created.connect(_worker_threads_use_app_role, dispatch_uid="concurrency-app-role")
    tenant = make_tenant("race-mutt", name="Race Mutt")
    owner = make_user("owner@race.example.test")
    add_member(tenant, owner, Role.TENANT_OWNER)
    clerks = []
    for i in range(REQUESTS):
        clerk = make_user(f"clerk{i}@race.example.test")
        add_member(tenant, clerk, Role.SEVA_OPERATOR)
        clerks.append(clerk)
    with tenant_context(tenant):
        hall = Resource.objects.create(name="Kalyana mantapa", deposit_paise=0)
        morning = ResourceSlot.objects.create(
            resource=hall, name="Morning", start_time=time(6), end_time=time(14), rent_paise=500000
        )
        full = ResourceSlot.objects.create(
            resource=hall, name="Full day", start_time=time(6), end_time=time(23), rent_paise=900000
        )
    yield {"tenant": tenant, "hall": hall, "morning": morning, "full": full, "clerks": clerks}
    connection_created.disconnect(dispatch_uid="concurrency-app-role")


def _race(world: dict[str, Any], slots: list[Any], channel: str = "OFFICE") -> list[Any]:
    day = timezone.localdate() + timedelta(days=10)
    barrier = threading.Barrier(REQUESTS)

    def attempt(i: int) -> Any:
        try:
            barrier.wait(timeout=30)
            return services.reserve(
                tenant=world["tenant"],
                resource=world["hall"],
                day=day,
                slot=slots[i % len(slots)],
                channel=channel,
                actor=world["clerks"][i],
                contact_name=f"Family {i}",
                payment=services.Payment("CASH") if channel == "OFFICE" else None,
                hold_until=timezone.now() + timedelta(days=2) if channel == "PHONE" else None,
            )
        except ValidationError as exc:
            return exc
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=REQUESTS) as pool:
        return list(pool.map(attempt, range(REQUESTS)))


def _occupying(world: dict[str, Any]) -> list[Reservation]:
    with tenant_context(world["tenant"]):
        return list(Reservation.objects.filter(status__in=["RESERVED", "CONFIRMED", "COMPLETED"]))


def test_twenty_four_simultaneous_bookings_of_one_slot_confirm_exactly_one(world) -> None:  # type: ignore[no-untyped-def]
    results = _race(world, [world["morning"]])
    booked = [r for r in results if isinstance(r, Reservation)]
    refused = [r for r in results if isinstance(r, ValidationError)]
    assert len(booked) == 1
    assert len(refused) == REQUESTS - 1
    assert all("just been booked" in " ".join(e.messages) for e in refused)
    rows = _occupying(world)
    assert len(rows) == 1 and rows[0].status == "CONFIRMED"
    with tenant_context(world["tenant"]):
        from apps.receipts.models import Receipt

        assert Receipt.objects.count() == 1  # one receipt, gapless numbering intact


def test_overlapping_sessions_race_morning_against_full_day(world) -> None:  # type: ignore[no-untyped-def]
    """Morning (6–14) and Full day (6–23) overlap: only one of all of them wins."""
    results = _race(world, [world["morning"], world["full"]])
    assert sum(isinstance(r, Reservation) for r in results) == 1
    assert len(_occupying(world)) == 1


def test_simultaneous_phone_holds_hold_the_slot_once(world) -> None:  # type: ignore[no-untyped-def]
    results = _race(world, [world["morning"]], channel="PHONE")
    assert sum(isinstance(r, Reservation) for r in results) == 1
    rows = _occupying(world)
    assert len(rows) == 1 and rows[0].status == "RESERVED"


def test_the_database_itself_refuses_an_overlap(world) -> None:  # type: ignore[no-untyped-def]
    """Even code that skips the service checks cannot double-book."""
    from django.db import IntegrityError, transaction
    from django.db.backends.postgresql.psycopg_any import DateTimeTZRange

    day = timezone.localdate() + timedelta(days=5)
    start = timezone.make_aware(timezone.datetime.combine(day, time(10)))
    common = {
        "resource": world["hall"],
        "start_date": day,
        "resource_name": "x",
        "contact_name": "x",
        "status": "CONFIRMED",
        "channel": "MUTT_USE",
    }
    with tenant_context(world["tenant"]):
        Reservation.objects.create(
            period=DateTimeTZRange(start, start + timedelta(hours=4), "[)"), **common
        )
        # back to back is fine ([) ranges)
        Reservation.objects.create(
            period=DateTimeTZRange(start + timedelta(hours=4), start + timedelta(hours=6), "[)"),
            **common,
        )
        with pytest.raises(IntegrityError, match="reservation_no_overlap"), transaction.atomic():
            Reservation.objects.create(
                period=DateTimeTZRange(
                    start + timedelta(hours=1), start + timedelta(hours=2), "[)"
                ),
                **common,
            )
    assert connection.vendor == "postgresql"
