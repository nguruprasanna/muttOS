"""Wagtail image/document forms that apply the mutt's plan limits (largest file, server
storage, videos allowed) before anything is stored. Wired in via
WAGTAILIMAGES_IMAGE_FORM_BASE / WAGTAILDOCS_DOCUMENT_FORM_BASE."""

from typing import Any

from django.core.files.uploadedfile import UploadedFile
from wagtail.documents.forms import BaseDocumentForm
from wagtail.images.forms import BaseImageForm

from apps.core.uploads import VIDEO_EXTENSIONS


class PlanLimitsMixin:
    def clean(self) -> dict[str, Any]:
        cleaned: dict[str, Any] = super().clean()  # type: ignore[misc]
        upload = cleaned.get("file")
        if not isinstance(upload, UploadedFile):
            return cleaned  # no new file in this submission
        from apps.plans.services import QuotaError, check_upload

        from .models import TenantSite

        collections = getattr(self, "collections", [])
        collection = cleaned.get("collection") or (
            collections[0] if len(collections) == 1 else getattr(self.instance, "collection", None)  # type: ignore[attr-defined]
        )
        site = TenantSite.objects.select_related("tenant").filter(collection=collection).first()
        if site is None:
            return cleaned  # platform operator uploading outside any mutt
        extension = (upload.name or "").rsplit(".", 1)[-1].lower()
        try:
            check_upload(
                site.tenant,
                int(upload.size or 0),
                on_server=True,
                is_video=extension in VIDEO_EXTENSIONS,
            )
        except QuotaError as exc:
            self.add_error("file", exc.user_message)  # type: ignore[attr-defined]
        return cleaned


class TenantImageForm(PlanLimitsMixin, BaseImageForm):
    pass


class TenantDocumentForm(PlanLimitsMixin, BaseDocumentForm):
    pass
