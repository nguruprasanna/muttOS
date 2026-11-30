from django.apps import AppConfig


class CoreConfig(AppConfig):
    name = "apps.core"
    label = "core"
    verbose_name = "Core"

    def ready(self) -> None:
        from django.db.models.signals import post_migrate

        from .db import grant_runtime_privileges

        # Django emits post_migrate once per app *that has models* after every `migrate`
        # (including test-database creation). `core` has no models, so listen to all
        # senders; the grants are idempotent and run after all tables exist.
        post_migrate.connect(grant_runtime_privileges, dispatch_uid="core.grants")
