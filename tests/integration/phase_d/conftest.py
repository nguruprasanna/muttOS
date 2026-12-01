"""Fixtures for Phase D (calendar, sevas, donations, receipts)."""

from datetime import time, timedelta

import pytest
from django.utils import timezone

from apps.identity.roles import Role
from apps.tenants.context import tenant_context
from tests.factories import add_member, make_cms_tenant, make_user


@pytest.fixture
def mutt(db):  # type: ignore[no-untyped-def]
    return make_cms_tenant("temple-a", name="Temple A", owner_email="owner@a.example.test")


@pytest.fixture
def other(db):  # type: ignore[no-untyped-def]
    return make_cms_tenant("temple-b", name="Temple B", owner_email="owner@b.example.test")


def member(tenant, role, email):  # type: ignore[no-untyped-def]
    user = make_user(email)
    add_member(tenant, user, role)
    return user


@pytest.fixture
def staff(mutt):  # type: ignore[no-untyped-def]
    tenant, owner = mutt
    return {
        "owner": owner,
        "manager": member(tenant, Role.TENANT_MANAGER, "manager@a.example.test"),
        "operator": member(tenant, Role.SEVA_OPERATOR, "counter@a.example.test"),
        "editor": member(tenant, Role.CONTENT_EDITOR, "editor@a.example.test"),
        "accounts": member(tenant, Role.FINANCE_APPROVER, "accounts@a.example.test"),
        "finance": member(tenant, Role.FINANCE_OPERATOR, "finance@a.example.test"),
        "auditor": member(tenant, Role.AUDITOR, "auditor@a.example.test"),
    }


def make_seva(tenant, **fields):  # type: ignore[no-untyped-def]
    from apps.sevas.models import Seva

    defaults = {"name": "Abhisheka", "amount_paise": 10_000, "advance_days": 60}
    defaults.update(fields)
    with tenant_context(tenant):
        return Seva.objects.create(**defaults)


def tomorrow():  # type: ignore[no-untyped-def]
    return timezone.localdate() + timedelta(days=1)


@pytest.fixture
def devotee(mutt):  # type: ignore[no-untyped-def]
    from apps.devotees.services import find_or_create

    return find_or_create(
        tenant=mutt[0], name="Ramesh", phone="9876543210", email="ramesh@example.test"
    )


__all__ = ["make_seva", "member", "time", "tomorrow"]
