"""Background copies of website media into the mutt's own Google Drive."""

from typing import Any

from celery import shared_task

from apps.core.context import job_id_var, source_var
from apps.plans.services import QuotaError
from apps.tenants.context import tenant_context
from apps.tenants.models import Tenant

from .backends.base import StorageError, StorageTemporaryError
from .models import FileSource

MAX_RETRIES = 5


def retry_countdown(retries: int) -> int:
    return int(min(30 * (2**retries), 3600))  # 30 s … 1 h, bounded


@shared_task(
    bind=True,
    name="documents.mirror_media",
    max_retries=MAX_RETRIES,
    acks_late=True,
    ignore_result=True,
)
def mirror_media(self: Any, *, tenant_id: str, kind: str, object_id: int) -> str:
    from apps.cms.models import TenantDocument, TenantImage

    from .services import store_file

    tenant = Tenant.objects.get(pk=tenant_id)
    token_job, token_source = job_id_var.set(self.request.id or ""), source_var.set("SYSTEM")
    try:
        model = TenantImage if kind == "image" else TenantDocument
        with tenant_context(tenant):
            obj = model.objects.filter(pk=object_id).first()
        if obj is None:
            return "gone"
        with obj.file.open("rb") as handle:
            content = handle.read()
        name = obj.file.name.rsplit("/", 1)[-1]
        mime = getattr(obj, "content_type", "") or (
            "image/" + name.rsplit(".", 1)[-1].lower().replace("jpg", "jpeg")
            if kind == "image"
            else "application/octet-stream"
        )
        try:
            store_file(
                tenant=tenant,
                folder_key="gallery" if kind == "image" else "website_documents",
                name=name,
                content=content,
                mime_type=mime,
                source=FileSource.CMS,
                owner_type=model._meta.label_lower,
                owner_id=str(object_id),
            )
        except StorageTemporaryError as exc:
            # Celery re-raises `exc` (not MaxRetriesExceededError) once retries run out, so
            # check the budget explicitly and end cleanly; store_file already recorded FAILED.
            if self.request.retries >= self.max_retries:
                return "failed"
            raise self.retry(exc=exc, countdown=retry_countdown(self.request.retries)) from exc
        except StorageError:
            return "failed"  # permanent (revoked, quota): no endless retries
        except QuotaError:
            return "skipped"  # e.g. a video larger than the plan allows for copies
        return "stored"
    finally:
        job_id_var.reset(token_job)
        source_var.reset(token_source)
