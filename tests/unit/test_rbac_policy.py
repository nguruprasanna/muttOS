"""The role policy, stated independently of apps/identity/roles.py.

If you change ROLE_CAPABILITIES you must also change EXPECTED here – deliberately.
Every (role, capability) pair is asserted both positively and negatively.
"""

import pytest

from apps.identity.roles import ROLE_CAPABILITIES, Capability, Role

C = Capability
ALL = set(C)
GRIEVANCE = {C.GRIEVANCE_VIEW, C.GRIEVANCE_MANAGE}

EXPECTED: dict[Role, set[Capability]] = {
    Role.TENANT_OWNER: ALL - GRIEVANCE,
    Role.TENANT_MANAGER: ALL
    - GRIEVANCE
    - {C.FINANCE_APPROVE, C.INTEGRATION_MANAGE, C.TAX_CONFIGURE, C.PAYMENT_CONFIGURE},
    Role.CONTENT_EDITOR: {C.TENANT_VIEW_DASHBOARD, C.CONTENT_EDIT},
    Role.SEVA_OPERATOR: {
        C.TENANT_VIEW_DASHBOARD,
        C.SEVA_OPERATE,
        C.DONATION_RECORD,
        C.RESERVATION_OPERATE,
    },
    Role.FINANCE_OPERATOR: {
        C.TENANT_VIEW_DASHBOARD,
        C.FINANCE_RECORD,
        C.FINANCE_VIEW,
        C.PAYMENT_VERIFY,
        C.DONATION_RECORD,
        C.DONATION_VIEW,
        C.REPORT_VIEW,
        C.DOCUMENT_VIEW,
    },
    Role.FINANCE_APPROVER: {
        C.TENANT_VIEW_DASHBOARD,
        C.FINANCE_VIEW,
        C.FINANCE_APPROVE,
        C.DONATION_VIEW,
        C.REPORT_VIEW,
        C.DOCUMENT_VIEW,
        C.TAX_CONFIGURE,
        C.PAYMENT_CONFIGURE,
        C.PAYMENT_VERIFY,
    },
    Role.AUDITOR: {
        C.TENANT_VIEW_DASHBOARD,
        C.AUDIT_VIEW,
        C.FINANCE_VIEW,
        C.DONATION_VIEW,
        C.REPORT_VIEW,
        C.DOCUMENT_VIEW,
    },
    Role.VOLUNTEER_COORDINATOR: {C.TENANT_VIEW_DASHBOARD, C.VOLUNTEER_MANAGE},
    Role.GRIEVANCE_OFFICER: {C.TENANT_VIEW_DASHBOARD, C.GRIEVANCE_VIEW, C.GRIEVANCE_MANAGE},
}

PAIRS = [(role, cap) for role in Role for cap in Capability]


def test_every_role_has_a_policy() -> None:
    assert set(ROLE_CAPABILITIES) == set(Role) == set(EXPECTED)


@pytest.mark.parametrize(("role", "cap"), PAIRS, ids=[f"{r.value}-{c.value}" for r, c in PAIRS])
def test_role_capability_matrix(role: Role, cap: Capability) -> None:
    assert (cap in ROLE_CAPABILITIES[role]) is (cap in EXPECTED[role])


def test_only_grievance_officer_can_see_complaints() -> None:
    holders = {r for r, caps in ROLE_CAPABILITIES.items() if caps & GRIEVANCE}
    assert holders == {Role.GRIEVANCE_OFFICER}


def test_finance_entry_and_approval_are_separate_roles() -> None:
    assert C.FINANCE_APPROVE not in ROLE_CAPABILITIES[Role.FINANCE_OPERATOR]
    assert C.FINANCE_RECORD not in ROLE_CAPABILITIES[Role.FINANCE_APPROVER]


def test_auditor_is_read_only() -> None:
    writes = {
        C.TENANT_MANAGE_PROFILE,
        C.TENANT_PUBLISH,
        C.TENANT_MANAGE_MEMBERS,
        C.CONTENT_EDIT,
        C.CONTENT_PUBLISH,
        C.SEVA_OPERATE,
        C.SEVA_MANAGE,
        C.DONATION_RECORD,
        C.FINANCE_RECORD,
        C.FINANCE_APPROVE,
        C.INTEGRATION_MANAGE,
        C.RESERVATION_OPERATE,
        C.RESERVATION_MANAGE,
        C.VOLUNTEER_MANAGE,
        C.GRIEVANCE_MANAGE,
        C.DOCUMENT_MANAGE,
        C.CALENDAR_MANAGE,
        C.CAMPAIGN_MANAGE,
        C.TAX_CONFIGURE,
        C.PAYMENT_CONFIGURE,
        C.PAYMENT_VERIFY,
    }
    assert not ROLE_CAPABILITIES[Role.AUDITOR] & writes


def test_tax_settings_are_under_accountant_control() -> None:
    holders = {r for r, caps in ROLE_CAPABILITIES.items() if C.TAX_CONFIGURE in caps}
    assert holders == {Role.TENANT_OWNER, Role.FINANCE_APPROVER}


def test_where_money_goes_is_under_owner_and_accountant_control() -> None:
    holders = {r for r, caps in ROLE_CAPABILITIES.items() if C.PAYMENT_CONFIGURE in caps}
    assert holders == {Role.TENANT_OWNER, Role.FINANCE_APPROVER}


def test_counter_staff_cannot_confirm_upi_payments() -> None:
    assert C.PAYMENT_VERIFY not in ROLE_CAPABILITIES[Role.SEVA_OPERATOR]
    assert C.PAYMENT_VERIFY not in ROLE_CAPABILITIES[Role.CONTENT_EDITOR]
