from django.apps import AppConfig


class DocumentsConfig(AppConfig):
    name = "apps.documents"
    label = "documents"
    verbose_name = "Documents & storage"

    def ready(self) -> None:
        from . import signals  # noqa: F401  (media mirroring to the tenant's Drive)
