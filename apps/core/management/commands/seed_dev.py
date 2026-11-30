"""Fictional development data. Never real devotees, institutions or credentials.

Everything is created through the domain services, so seeding also exercises the
same authorization, state machine and audit paths as production.
"""

from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.identity import services as membership_services
from apps.identity.models import User
from apps.identity.roles import PlatformRole, Role
from apps.tenants import services as tenant_services
from apps.tenants.models import Tenant

DOMAIN = "example.test"  # reserved TLD: can never be a real mailbox

TENANTS: list[dict[str, Any]] = [
    {
        "slug": "sample-bengaluru",
        "name": "Rayaru Mutt – Sample Bengaluru",
        "locality": "Jayanagar (sample)",
        "state": "Karnataka",
        "tradition": "Madhva",
        "language": "kn",
        "target": "PUBLISHED",
    },
    {
        "slug": "sample-chennai",
        "name": "Rayaru Mutt – Sample Chennai",
        "locality": "Mylapore (sample)",
        "state": "Tamil Nadu",
        "tradition": "Madhva",
        "language": "ta",
        "target": "UNDER_REVIEW",
    },
    {
        "slug": "sample-udupi",
        "name": "Generic Hindu Mutt – Sample Udupi",
        "locality": "Car Street (sample)",
        "state": "Karnataka",
        "tradition": "",
        "language": "kn",
        "target": "DRAFT",
    },
]

STAFF_ROLES = [
    Role.TENANT_MANAGER,
    Role.CONTENT_EDITOR,
    Role.SEVA_OPERATOR,
    Role.FINANCE_OPERATOR,
    Role.FINANCE_APPROVER,
    Role.AUDITOR,
    Role.VOLUNTEER_COORDINATOR,
    Role.GRIEVANCE_OFFICER,
]


def _user(email: str, name: str, **extra: Any) -> User:
    user = User.objects.filter(email=email).first()
    return user or User.objects.create_user(email=email, display_name=name, **extra)


class Command(BaseCommand):
    help = "Load fictional development tenants, users and roles (idempotent)."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--force",
            action="store_true",
            help="Allow running when DEBUG is off (never in production).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        if not settings.DEBUG and not options["force"]:
            raise CommandError("seed_dev only runs with DEBUG=True (use --force for CI).")

        with transaction.atomic():
            admin = _user(
                f"platform-admin@{DOMAIN}",
                "Platform Admin (sample)",
                platform_role=PlatformRole.PLATFORM_ADMIN,
            )
            _user(
                f"field-volunteer@{DOMAIN}",
                "Field Volunteer (sample)",
                platform_role=PlatformRole.FIELD_VOLUNTEER,
            )

            for spec in TENANTS:
                if Tenant.objects.filter(primary_slug=spec["slug"]).exists():
                    self.stdout.write(f"  exists: {spec['slug']}")
                    continue
                owner = _user(f"owner@{spec['slug']}.{DOMAIN}", f"Owner – {spec['slug']}")
                tenant = tenant_services.register_tenant(
                    registrant=owner,
                    name=spec["name"],
                    slug=spec["slug"],
                    locality=spec["locality"],
                    state=spec["state"],
                    tradition=spec["tradition"],
                    default_language=spec["language"],
                )
                for role in STAFF_ROLES:
                    staff = _user(
                        f"{role.lower().replace('_', '-')}@{spec['slug']}.{DOMAIN}",
                        f"{role.label} – {spec['slug']}",
                    )
                    membership_services.grant_role(
                        actor=owner, tenant=tenant, user=staff, role=role
                    )

                if spec["target"] in ("UNDER_REVIEW", "PUBLISHED"):
                    tenant_services.submit_for_verification(tenant, actor=owner)
                    tenant_services.start_review(tenant, actor=admin)
                if spec["target"] == "PUBLISHED":
                    tenant_services.verify(tenant, actor=admin)
                    tenant_services.set_publication(tenant, actor=owner, published=True)
                self.stdout.write(
                    self.style.SUCCESS(f"  created: {spec['slug']} ({spec['target']})")
                )

        self.stdout.write(
            "Sign in at /accounts/login/ with e.g. owner@sample-bengaluru.example.test; "
            "the code arrives in Mailpit (http://localhost:8025)."
        )
