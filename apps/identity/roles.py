"""Roles and the capabilities they confer.

Views and services check CAPABILITIES, never role names. This table is the single
source of truth for the role policy; tests/unit/test_rbac_policy.py holds an
independently written expectation matrix so any change must be made deliberately in
both places.
"""

from django.db import models
from django.utils.translation import gettext_lazy as _


class Role(models.TextChoices):
    TENANT_OWNER = "TENANT_OWNER", _("Owner")
    TENANT_MANAGER = "TENANT_MANAGER", _("Manager")
    CONTENT_EDITOR = "CONTENT_EDITOR", _("Website editor")
    SEVA_OPERATOR = "SEVA_OPERATOR", _("Seva counter")
    FINANCE_OPERATOR = "FINANCE_OPERATOR", _("Accounts – entry")
    FINANCE_APPROVER = "FINANCE_APPROVER", _("Accounts – approval")
    AUDITOR = "AUDITOR", _("Auditor (read only)")
    VOLUNTEER_COORDINATOR = "VOLUNTEER_COORDINATOR", _("Volunteer coordinator")
    GRIEVANCE_OFFICER = "GRIEVANCE_OFFICER", _("Grievance officer")


class PlatformRole(models.TextChoices):
    PLATFORM_ADMIN = "PLATFORM_ADMIN", _("Platform administrator")
    PLATFORM_TEAM = "PLATFORM_TEAM", _("Platform team (website builder)")
    FIELD_VOLUNTEER = "FIELD_VOLUNTEER", _("Field volunteer")


class Capability(models.TextChoices):
    # Tenant administration
    TENANT_VIEW_DASHBOARD = "tenant.view_dashboard"
    TENANT_MANAGE_PROFILE = "tenant.manage_profile"
    TENANT_PUBLISH = "tenant.publish"
    TENANT_MANAGE_MEMBERS = "tenant.manage_members"
    INTEGRATION_MANAGE = "integration.manage"
    AUDIT_VIEW = "audit.view"
    REPORT_VIEW = "report.view"
    # Website content
    CONTENT_EDIT = "content.edit"
    CONTENT_PUBLISH = "content.publish"
    # Sevas, donations, reservations, calendar, campaigns
    CALENDAR_MANAGE = "calendar.manage"
    CAMPAIGN_MANAGE = "campaign.manage"
    # Tax / FCRA / receipt settings: under accountant control (owner + accounts approval)
    TAX_CONFIGURE = "tax.configure"
    # Payment methods (UPI ID / QR, gateway keys): where devotees' money goes.
    PAYMENT_CONFIGURE = "payment.configure"
    # Check that a devotee's UPI payment reached the bank; link bank credits.
    PAYMENT_VERIFY = "payment.verify"
    SEVA_OPERATE = "seva.operate"
    SEVA_MANAGE = "seva.manage"
    DONATION_RECORD = "donation.record"
    DONATION_VIEW = "donation.view"
    RESERVATION_OPERATE = "reservation.operate"
    RESERVATION_MANAGE = "reservation.manage"
    # Finance (entry and approval deliberately separate)
    FINANCE_RECORD = "finance.record"
    FINANCE_VIEW = "finance.view"
    FINANCE_APPROVE = "finance.approve"
    # Documents (tenant file storage: Google Drive or platform storage)
    DOCUMENT_VIEW = "document.view"
    DOCUMENT_MANAGE = "document.manage"
    # Organisation
    VOLUNTEER_MANAGE = "volunteer.manage"
    # Grievances: never implied by seniority, only by GRIEVANCE_OFFICER
    GRIEVANCE_VIEW = "grievance.view"
    GRIEVANCE_MANAGE = "grievance.manage"


class PlatformCapability(models.TextChoices):
    VIEW_TENANTS = "platform.view_tenants"
    VERIFY_TENANTS = "platform.verify_tenants"
    SUSPEND_TENANTS = "platform.suspend_tenants"
    FIELD_ONBOARD = "platform.field_onboard"
    MANAGE_PLANS = "platform.manage_plans"
    USE_STUDIO = "platform.use_studio"
    ADD_TENANTS = "platform.add_tenants"
    MANAGE_TEAM = "platform.manage_team"


C = Capability
_GRIEVANCE = {C.GRIEVANCE_VIEW, C.GRIEVANCE_MANAGE}

ROLE_CAPABILITIES: dict[Role, frozenset[Capability]] = {
    Role.TENANT_OWNER: frozenset(set(C) - _GRIEVANCE),
    Role.TENANT_MANAGER: frozenset(
        set(C)
        - _GRIEVANCE
        - {C.FINANCE_APPROVE, C.INTEGRATION_MANAGE, C.TAX_CONFIGURE, C.PAYMENT_CONFIGURE}
    ),
    Role.CONTENT_EDITOR: frozenset({C.TENANT_VIEW_DASHBOARD, C.CONTENT_EDIT}),
    Role.SEVA_OPERATOR: frozenset(
        {C.TENANT_VIEW_DASHBOARD, C.SEVA_OPERATE, C.DONATION_RECORD, C.RESERVATION_OPERATE}
    ),
    Role.FINANCE_OPERATOR: frozenset(
        {
            C.TENANT_VIEW_DASHBOARD,
            C.FINANCE_RECORD,
            C.FINANCE_VIEW,
            C.PAYMENT_VERIFY,
            C.DONATION_RECORD,
            C.DONATION_VIEW,
            C.REPORT_VIEW,
            C.DOCUMENT_VIEW,
        }
    ),
    Role.FINANCE_APPROVER: frozenset(
        {
            C.TENANT_VIEW_DASHBOARD,
            C.FINANCE_VIEW,
            C.FINANCE_APPROVE,
            C.DONATION_VIEW,
            C.REPORT_VIEW,
            C.DOCUMENT_VIEW,
            C.TAX_CONFIGURE,
            C.PAYMENT_CONFIGURE,
            C.PAYMENT_VERIFY,
        }
    ),
    Role.AUDITOR: frozenset(
        {
            C.TENANT_VIEW_DASHBOARD,
            C.AUDIT_VIEW,
            C.FINANCE_VIEW,
            C.DONATION_VIEW,
            C.REPORT_VIEW,
            C.DOCUMENT_VIEW,
        }
    ),
    Role.VOLUNTEER_COORDINATOR: frozenset({C.TENANT_VIEW_DASHBOARD, C.VOLUNTEER_MANAGE}),
    Role.GRIEVANCE_OFFICER: frozenset(
        {C.TENANT_VIEW_DASHBOARD, C.GRIEVANCE_VIEW, C.GRIEVANCE_MANAGE}
    ),
}

# While a tenant is SUSPENDED its staff keep read access to records only.
SUSPENDED_ALLOWED: frozenset[Capability] = frozenset(
    {
        C.TENANT_VIEW_DASHBOARD,
        C.AUDIT_VIEW,
        C.REPORT_VIEW,
        C.FINANCE_VIEW,
        C.DONATION_VIEW,
        C.DOCUMENT_VIEW,
    }
)

P = PlatformCapability
PLATFORM_ROLE_CAPABILITIES: dict[PlatformRole, frozenset[PlatformCapability]] = {
    PlatformRole.PLATFORM_ADMIN: frozenset(set(P)),
    # The Sri Rayaru team: adds mutts and builds their websites; no verification,
    # suspension, plan or team administration.
    PlatformRole.PLATFORM_TEAM: frozenset(
        {P.VIEW_TENANTS, P.USE_STUDIO, P.ADD_TENANTS, P.FIELD_ONBOARD}
    ),
    PlatformRole.FIELD_VOLUNTEER: frozenset({P.FIELD_ONBOARD}),
}
