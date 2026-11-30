"""Photos and YouTube videos for a mutt's website gallery.

The simple "Photos & videos" screen for mutt admins (and the platform team) goes through
these functions. Photos become Wagtail images in the mutt's own collection; the gallery
page gets a new revision, so the change is in the page history and can be undone.

Who may change the gallery: mutt members with ``content.edit`` (published straight away
when they also hold ``content.publish``, otherwise saved as a draft), and platform staff
with ``platform.use_studio`` (the team that builds the sites). Every change is audited.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePath
from typing import Any
from urllib.parse import parse_qs, urlsplit

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.utils.translation import gettext as _

from apps.audit import service as audit
from apps.core.uploads import validate_upload
from apps.identity.permissions import has_capability, has_platform_capability
from apps.identity.roles import Capability, PlatformCapability
from apps.tenants.models import Tenant

from .models import GalleryImage, GalleryPage, GalleryVideo, TenantImage, TenantSite

PHOTO_TYPES = ("jpg", "jpeg", "png", "webp")
MAX_PHOTOS_PER_UPLOAD = 20
MAX_PHOTO_BYTES = 25 * 1024 * 1024
MAX_PHOTO_PIXELS = 60_000_000  # ~ 9000 x 6600; guards against decompression bombs
_YOUTUBE_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
    "www.youtube-nocookie.com",
    "youtube-nocookie.com",
}


# --- Permissions ----------------------------------------------------------------------


def can_edit(user: Any, tenant: Tenant) -> bool:
    return has_capability(user, tenant, Capability.CONTENT_EDIT) or has_platform_capability(
        user, PlatformCapability.USE_STUDIO
    )


def can_publish(user: Any, tenant: Tenant) -> bool:
    return has_capability(user, tenant, Capability.CONTENT_PUBLISH) or has_platform_capability(
        user, PlatformCapability.USE_STUDIO
    )


def _require_edit(user: Any, tenant: Tenant) -> None:
    if not can_edit(user, tenant):
        raise PermissionDenied


# --- Reading --------------------------------------------------------------------------


def gallery_page(tenant: Tenant) -> GalleryPage:
    site = TenantSite.objects.select_related("home_page").get(tenant=tenant)
    page = GalleryPage.objects.descendant_of(site.home_page).first()
    if page is None:
        page = GalleryPage(title=_("Photos"), slug="photos", show_in_menus=True)
        site.home_page.add_child(instance=page)
    return page


def _working_copy(page: GalleryPage) -> GalleryPage:
    """The newest version of the page, including an unpublished draft."""
    if page.has_unpublished_changes:
        latest = page.get_latest_revision_as_object()
        if isinstance(latest, GalleryPage):
            return latest
    return page


@dataclass(frozen=True)
class Photo:
    image: TenantImage
    caption: str
    is_cover: bool


@dataclass(frozen=True)
class Video:
    youtube_id: str
    title: str

    @property
    def thumbnail_url(self) -> str:
        return f"https://i.ytimg.com/vi/{self.youtube_id}/hqdefault.jpg"

    @property
    def watch_url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.youtube_id}"


@dataclass(frozen=True)
class Gallery:
    page: GalleryPage
    photos: list[Photo]
    videos: list[Video]
    has_draft: bool


def gallery_for(tenant: Tenant) -> Gallery:
    live = gallery_page(tenant)
    page = _working_copy(live)
    home = TenantSite.objects.select_related("home_page").get(tenant=tenant).home_page.specific
    cover_id = getattr(home, "hero_image_id", None)
    items = _photos(page)
    images = TenantImage.objects.in_bulk([g.image_id for g in items])
    photos = [
        Photo(images[g.image_id], g.caption, g.image_id == cover_id)
        for g in items
        if g.image_id in images
    ]
    videos = [
        Video(v.youtube_id, v.title)
        for v in sorted(page.gallery_videos.all(), key=lambda v: v.sort_order or 0)
    ]
    return Gallery(live, photos, videos, live.has_unpublished_changes)


# --- Writing --------------------------------------------------------------------------


def _save(page: Any, actor: Any, tenant: Tenant) -> bool:
    """Save a new revision; publish it when the actor may. Returns True if published."""
    revision = page.save_revision(user=actor, log_action=True)
    if can_publish(actor, tenant):
        # Authorized above by our own capabilities; members' Wagtail groups are synced
        # from them, the platform team has none, so Wagtail's own check is skipped.
        revision.publish(user=actor, skip_permission_checks=True)
        return True
    return False


def _check_photo(tenant: Tenant, upload: UploadedFile) -> None:
    from PIL import Image, UnidentifiedImageError

    from apps.plans.services import QuotaError, check_upload

    validate_upload(upload, allowed=PHOTO_TYPES, max_bytes=MAX_PHOTO_BYTES)
    try:
        check_upload(tenant, upload.size or 0, on_server=True)
    except QuotaError as exc:
        raise ValidationError(str(exc)) from exc
    try:
        with Image.open(upload) as img:
            width, height = img.size
            img.verify()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValidationError(
            _("%(name)s could not be read as a photo.") % {"name": upload.name}
        ) from exc
    finally:
        upload.seek(0)
    if width * height > MAX_PHOTO_PIXELS:
        raise ValidationError(
            _("%(name)s is too large in pixels. Please resize it first.") % {"name": upload.name}
        )


def _title_from(name: str) -> str:
    stem = PurePath(name or "").stem.replace("_", " ").replace("-", " ").strip()
    return (stem or _("Photo"))[:200]


@transaction.atomic
def add_photos(
    *, actor: Any, tenant: Tenant, uploads: list[UploadedFile], caption: str = ""
) -> bool:
    """Add photos to the top of the gallery. All files are checked before any is saved.
    Returns True when the change went live."""
    _require_edit(actor, tenant)
    if not uploads:
        raise ValidationError(_("Choose at least one photo."))
    if len(uploads) > MAX_PHOTOS_PER_UPLOAD:
        raise ValidationError(
            _("Please add at most %(n)s photos at a time.") % {"n": MAX_PHOTOS_PER_UPLOAD}
        )
    for upload in uploads:
        _check_photo(tenant, upload)
    total = sum(u.size or 0 for u in uploads)
    if len(uploads) > 1:  # the batch as a whole must also fit in the plan
        from apps.plans.services import QuotaError, check_upload

        try:
            check_upload(tenant, total, on_server=True)
        except QuotaError as exc:
            raise ValidationError(str(exc)) from exc

    site = TenantSite.objects.get(tenant=tenant)
    page = _working_copy(gallery_page(tenant))
    existing = _photos(page)
    new_items = []
    for upload in uploads:
        image = TenantImage.objects.create(
            title=(caption or _title_from(upload.name or ""))[:200],
            collection=site.collection,
            file=upload,
            uploaded_by_user=actor if getattr(actor, "pk", None) else None,
        )
        image._set_image_file_metadata()
        image.save()
        new_items.append(GalleryImage(image=image, caption=caption[:250]))
    ordered = new_items + existing
    for index, item in enumerate(ordered):
        item.sort_order = index
    page.gallery_images = ordered
    published = _save(page, actor, tenant)
    audit.record(
        "website.photos_added",
        tenant=tenant,
        actor=actor,
        metadata={"count": len(uploads), "bytes": total, "published": published},
    )
    return published


def _photos(page: GalleryPage) -> list[GalleryImage]:
    return sorted(page.gallery_images.all(), key=lambda g: g.sort_order or 0)


def _find_photo(items: list[GalleryImage], image_id: int) -> GalleryImage:
    for item in items:
        if item.image_id == image_id:
            return item
    raise ValidationError(_("That photo is not in this gallery."))


@transaction.atomic
def update_caption(*, actor: Any, tenant: Tenant, image_id: int, caption: str) -> bool:
    _require_edit(actor, tenant)
    page = _working_copy(gallery_page(tenant))
    items = _photos(page)
    _find_photo(items, image_id).caption = caption.strip()[:250]
    page.gallery_images = items
    published = _save(page, actor, tenant)
    audit.record("website.photo_caption", tenant=tenant, actor=actor, metadata={})
    return published


@transaction.atomic
def remove_photo(*, actor: Any, tenant: Tenant, image_id: int) -> bool:
    """Take a photo out of the gallery. The image file is deleted too, unless it is the
    home-page cover or used on another page."""
    _require_edit(actor, tenant)
    page = _working_copy(gallery_page(tenant))
    items = _photos(page)
    _find_photo(items, image_id)
    page.gallery_images = [g for g in items if g.image_id != image_id]
    published = _save(page, actor, tenant)
    home = TenantSite.objects.get(tenant=tenant).home_page.specific
    if published and getattr(home, "hero_image_id", None) != image_id:
        from .models import BlogPage

        in_use = BlogPage.objects.filter(feed_image_id=image_id).exists()
        if not in_use:
            TenantImage.objects.filter(pk=image_id, collection__in=_collections(tenant)).delete()
    audit.record("website.photo_removed", tenant=tenant, actor=actor, metadata={})
    return published


def _collections(tenant: Tenant) -> list[int]:
    return [TenantSite.objects.get(tenant=tenant).collection_id]


@transaction.atomic
def set_cover(*, actor: Any, tenant: Tenant, image_id: int) -> bool:
    """Use one of the gallery photos as the big photo at the top of the home page."""
    _require_edit(actor, tenant)
    _find_photo(_photos(_working_copy(gallery_page(tenant))), image_id)
    image = TenantImage.objects.get(pk=image_id, collection__in=_collections(tenant))
    live_home = TenantSite.objects.get(tenant=tenant).home_page.specific
    home = (
        live_home.get_latest_revision_as_object()
        if live_home.has_unpublished_changes
        else live_home
    )
    home.hero_image = image
    published = _save(home, actor, tenant)
    audit.record("website.cover_set", tenant=tenant, actor=actor, metadata={})
    return published


def parse_youtube(value: str) -> str:
    """Return the 11-character video id from any usual YouTube link (or a bare id)."""
    value = (value or "").strip()
    if _YOUTUBE_ID.match(value):
        return value
    bad = ValidationError(
        _("Please paste a YouTube video link, for example https://youtu.be/…"), code="youtube"
    )
    if "://" not in value:
        value = "https://" + value
    try:
        parts = urlsplit(value)
    except ValueError as exc:
        raise bad from exc
    host = (parts.hostname or "").lower()
    if host not in _YOUTUBE_HOSTS:
        raise bad
    segments = [s for s in parts.path.split("/") if s]
    candidate = ""
    if host == "youtu.be" and segments:
        candidate = segments[0]
    elif segments[:1] == ["watch"]:
        candidate = (parse_qs(parts.query).get("v") or [""])[0]
    elif len(segments) >= 2 and segments[0] in ("shorts", "embed", "live", "v"):
        candidate = segments[1]
    if not _YOUTUBE_ID.match(candidate):
        raise bad
    return candidate


@transaction.atomic
def add_video(*, actor: Any, tenant: Tenant, url: str, title: str = "") -> bool:
    _require_edit(actor, tenant)
    youtube_id = parse_youtube(url)
    page = _working_copy(gallery_page(tenant))
    videos = sorted(page.gallery_videos.all(), key=lambda v: v.sort_order or 0)
    if any(v.youtube_id == youtube_id for v in videos):
        raise ValidationError(_("This video is already in the gallery."))
    if len(videos) >= settings.GALLERY_MAX_VIDEOS:
        raise ValidationError(
            _("The gallery can show up to %(n)s videos. Remove one first.")
            % {"n": settings.GALLERY_MAX_VIDEOS}
        )
    ordered = [GalleryVideo(youtube_id=youtube_id, title=title.strip()[:200]), *videos]
    for index, video in enumerate(ordered):
        video.sort_order = index
    page.gallery_videos = ordered
    published = _save(page, actor, tenant)
    audit.record(
        "website.video_added",
        tenant=tenant,
        actor=actor,
        metadata={"youtube_id": youtube_id, "published": published},
    )
    return published


@transaction.atomic
def remove_video(*, actor: Any, tenant: Tenant, youtube_id: str) -> bool:
    _require_edit(actor, tenant)
    page = _working_copy(gallery_page(tenant))
    videos = list(page.gallery_videos.all())
    remaining = [v for v in videos if v.youtube_id != youtube_id]
    if len(remaining) == len(videos):
        raise ValidationError(_("That video is not in this gallery."))
    page.gallery_videos = remaining
    published = _save(page, actor, tenant)
    audit.record(
        "website.video_removed", tenant=tenant, actor=actor, metadata={"youtube_id": youtube_id}
    )
    return published


# --- Design (template + colours) ------------------------------------------------------


@transaction.atomic
def set_design(*, actor: Any, tenant: Tenant, template: str, palette: str) -> None:
    """Switch the website's template and colours. Only people who may publish."""
    from .models import Palette, SiteTemplate

    if not can_publish(actor, tenant):
        raise PermissionDenied
    if template not in SiteTemplate.values or palette not in Palette.values:
        raise ValidationError(_("Please choose a design and colours."))
    live = TenantSite.objects.get(tenant=tenant).home_page.specific
    home = live.get_latest_revision_as_object() if live.has_unpublished_changes else live
    previous = (home.site_template, home.palette)
    home.site_template, home.palette = template, palette
    _save(home, actor, tenant)
    audit.record(
        "website.design_changed",
        tenant=tenant,
        actor=actor,
        metadata={"from": "/".join(previous), "to": f"{template}/{palette}"},
    )
