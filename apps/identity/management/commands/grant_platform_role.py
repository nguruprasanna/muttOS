"""Give a person a platform role from the command line (the first administrator, or to
recover access). Everyone after that is invited from /studio/team/.

    python manage.py grant_platform_role you@example.org PLATFORM_ADMIN
"""

from typing import Any

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.audit import service as audit
from apps.identity.models import User
from apps.identity.roles import PlatformRole


class Command(BaseCommand):
    help = (
        "Give a user (created if needed) a platform role: PLATFORM_ADMIN, PLATFORM_TEAM, "
        "FIELD_VOLUNTEER or NONE."
    )

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument("email")
        parser.add_argument("role", choices=[*PlatformRole.values, "NONE"])
        parser.add_argument("--name", default="")

    @transaction.atomic
    def handle(self, *args: Any, **options: Any) -> None:
        email = options["email"].strip().lower()
        if "@" not in email:
            raise CommandError("Please give an email address.")
        role = "" if options["role"] == "NONE" else options["role"]
        user = User.objects.filter(email=email).first()
        created = user is None
        if user is None:
            user = User.objects.create_user(email=email, first_name=options["name"])
        previous = user.platform_role
        user.platform_role = role
        user.save(update_fields=["platform_role"])
        audit.record(
            "platform.role_changed",
            actor=None,
            source="SYSTEM",
            object_type="identity.user",
            object_id=str(user.pk),
            metadata={"from": previous or "-", "to": role or "-", "via": "command"},
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"{'Created' if created else 'Updated'} {email}: {role or 'no platform role'}. "
                "Sign in at /accounts/login/ with this address."
            )
        )
