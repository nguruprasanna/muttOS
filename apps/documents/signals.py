"""When a mutt with a connected Google Drive adds a photo or document to its website,
a copy is queued for its Drive (Gallery/<year>, Website documents)."""

from typing import Any

from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver


def _queue(instance: Any, kind: str) -> None:
    from apps.cms.models import TenantSite
    from apps.integrations.services import connected_account

    site = (
        TenantSite.objects.select_related("tenant")
        .filter(collection_id=instance.collection_id)
        .first()
    )
    if site is None or connected_account(site.tenant) is None:
        return
    from .models import StorageTarget
    from .services import storage_target

    if storage_target(site.tenant) != StorageTarget.GOOGLE_DRIVE:
        return  # the mutt chose to keep everything on our server
    from .tasks import mirror_media

    tenant_id, object_id = str(site.tenant_id), instance.pk
    transaction.on_commit(
        lambda: mirror_media.delay(tenant_id=tenant_id, kind=kind, object_id=object_id)
    )


@receiver(post_save, sender="cms.TenantImage", dispatch_uid="documents.mirror_image")
def mirror_image(sender: Any, instance: Any, created: bool, **kwargs: Any) -> None:
    if created:
        _queue(instance, "image")


@receiver(post_save, sender="cms.TenantDocument", dispatch_uid="documents.mirror_document")
def mirror_document(sender: Any, instance: Any, created: bool, **kwargs: Any) -> None:
    if created:
        _queue(instance, "document")
