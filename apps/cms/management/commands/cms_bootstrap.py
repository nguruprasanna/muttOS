from typing import Any

from django.core.management.base import BaseCommand

from apps.cms.provisioning import ensure_cms_bootstrap, remove_unconfigured_locales


class Command(BaseCommand):
    help = (
        "Idempotent: sync Wagtail locales with settings.LANGUAGES, platform root pages "
        "and the default Site. Run after every migrate (make migrate does)."
    )

    def handle(self, *args: Any, **options: Any) -> None:
        ensure_cms_bootstrap()
        from apps.plans.services import ensure_default_plans

        ensure_default_plans()
        leftover = remove_unconfigured_locales()
        self.stdout.write(
            self.style.SUCCESS(
                "CMS bootstrap complete" + (f"; removed locales: {leftover}" if leftover else "")
            )
        )
