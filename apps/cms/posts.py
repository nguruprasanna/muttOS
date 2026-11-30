"""News posts and festival/event pages, written from the simple mutt admin console.

Same rules as photos (see ``apps.cms.media``): ``content.edit`` may write, and changes go
live only for people who may publish (owner, manager, platform team). A website editor's
posts are saved as drafts until someone publishes them. Text is plain text: it is
escaped and split into paragraphs, never stored as raw HTML.
"""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.utils import timezone
from django.utils.html import escape
from django.utils.text import slugify
from django.utils.translation import gettext as _

from apps.audit import service as audit
from apps.tenants.models import Tenant

from . import media
from .models import BlogIndexPage, BlogPage, EventIndexPage, EventPage, TenantImage, TenantSite


def _home(tenant: Tenant) -> Any:
    return TenantSite.objects.select_related("home_page").get(tenant=tenant).home_page


def _index(tenant: Tenant, model: Any, title: str, slug: str) -> Any:
    home = _home(tenant)
    index = model.objects.child_of(home).first()
    if index is None:
        index = model(title=title, slug=slug, show_in_menus=True)
        home.add_child(instance=index)
    return index


def news_index(tenant: Tenant) -> BlogIndexPage:
    return _index(tenant, BlogIndexPage, _("News"), "news")


def events_index(tenant: Tenant) -> EventIndexPage:
    return _index(tenant, EventIndexPage, _("Events"), "events")


def list_news(tenant: Tenant) -> list[BlogPage]:
    return list(
        BlogPage.objects.child_of(news_index(tenant))
        .select_related("feed_image")
        .order_by("-date", "-first_published_at", "-pk")
    )


def list_events(tenant: Tenant) -> list[EventPage]:
    return list(
        EventPage.objects.child_of(events_index(tenant)).select_related("image").order_by("-start")
    )


def _paragraphs(text: str) -> list[tuple[str, str]]:
    blocks = [p.strip() for p in (text or "").replace("\r\n", "\n").split("\n\n") if p.strip()]
    if not blocks:
        return []
    html = "".join(f"<p>{escape(p).replace(chr(10), '<br>')}</p>" for p in blocks)
    return [("paragraph", html)]


def _unique_slug(parent: Any, title: str, fallback: str) -> str:
    base = slugify(title)[:60].strip("-") or fallback
    existing = set(parent.get_children().values_list("slug", flat=True))
    slug, n = base, 2
    while slug in existing:
        slug, n = f"{base}-{n}", n + 1
    return slug


def _photo(actor: Any, tenant: Tenant, upload: UploadedFile | None, title: str) -> Any:
    if upload is None:
        return None
    media._check_photo(tenant, upload)
    image = TenantImage.objects.create(
        title=title[:200],
        collection=TenantSite.objects.get(tenant=tenant).collection,
        file=upload,
        uploaded_by_user=actor if getattr(actor, "pk", None) else None,
    )
    image._set_image_file_metadata()
    image.save()
    return image


def _create(parent: Any, page: Any, actor: Any, tenant: Tenant) -> bool:
    page.live = False  # becomes live only through a published revision
    if getattr(actor, "pk", None):
        page.owner = actor
    parent.add_child(instance=page)
    revision = page.save_revision(user=actor, log_action=True)
    if media.can_publish(actor, tenant):
        revision.publish(user=actor, skip_permission_checks=True)
        return True
    return False


def _clean_title(title: str) -> str:
    title = (title or "").strip()
    if not title:
        raise ValidationError(_("Please give a title."))
    return title[:200]


@transaction.atomic
def add_news(
    *,
    actor: Any,
    tenant: Tenant,
    title: str,
    text: str,
    summary: str = "",
    on: date | None = None,
    photo: UploadedFile | None = None,
) -> bool:
    """Write a news post. Returns True when it went live."""
    if not media.can_edit(actor, tenant):
        raise PermissionDenied
    title = _clean_title(title)
    parent = news_index(tenant)
    post = BlogPage(
        title=title,
        slug=_unique_slug(parent, title, "news"),
        date=on or timezone.localdate(),
        intro=(summary or "").strip()[:250],
        feed_image=_photo(actor, tenant, photo, title),
        body=_paragraphs(text),
    )
    published = _create(parent, post, actor, tenant)
    audit.record(
        "website.news_added",
        tenant=tenant,
        actor=actor,
        obj=post,
        metadata={"published": published},
    )
    return published


@transaction.atomic
def add_event(
    *,
    actor: Any,
    tenant: Tenant,
    title: str,
    day: date,
    starts_at: time | None = None,
    ends_at: time | None = None,
    location: str = "",
    summary: str = "",
    text: str = "",
    photo: UploadedFile | None = None,
) -> bool:
    """Add a festival or event. Without a start time it is shown as a whole-day event."""
    if not media.can_edit(actor, tenant):
        raise PermissionDenied
    title = _clean_title(title)
    if day is None:
        raise ValidationError(_("Please give the date."))
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime.combine(day, starts_at or time(0, 0)), tz)
    end = timezone.make_aware(datetime.combine(day, ends_at), tz) if ends_at else None
    if end is not None and end <= start:
        raise ValidationError(_("The end time must be after the start time."))
    parent = events_index(tenant)
    event = EventPage(
        title=title,
        slug=_unique_slug(parent, title, "event"),
        start=start,
        end=end,
        location=(location or "").strip()[:200],
        summary=(summary or "").strip()[:250],
        image=_photo(actor, tenant, photo, title),
        body=_paragraphs(text),
    )
    published = _create(parent, event, actor, tenant)
    audit.record(
        "website.event_added",
        tenant=tenant,
        actor=actor,
        obj=event,
        metadata={"published": published},
    )
    return published


def _own_page(tenant: Tenant, page_id: int) -> Any:
    """A news post or event of THIS mutt (never another mutt's page)."""
    for parent, model in ((news_index(tenant), BlogPage), (events_index(tenant), EventPage)):
        page = model.objects.child_of(parent).filter(pk=page_id).first()
        if page is not None:
            return page
    raise ValidationError(_("That item was not found."))


@transaction.atomic
def publish(*, actor: Any, tenant: Tenant, page_id: int) -> None:
    """Make a draft (e.g. written by a website editor) live."""
    if not media.can_publish(actor, tenant):
        raise PermissionDenied
    page = _own_page(tenant, page_id)
    revision = page.get_latest_revision()
    if revision is None:
        revision = page.save_revision(user=actor, log_action=True)
    revision.publish(user=actor, skip_permission_checks=True)
    audit.record("website.published", tenant=tenant, actor=actor, obj=page, metadata={})


@transaction.atomic
def delete(*, actor: Any, tenant: Tenant, page_id: int) -> None:
    """Remove a news post or event. Editors may only remove their own unpublished drafts."""
    if not media.can_edit(actor, tenant):
        raise PermissionDenied
    page = _own_page(tenant, page_id)
    if not media.can_publish(actor, tenant) and (
        page.live or getattr(page.owner, "pk", None) != getattr(actor, "pk", None)
    ):
        raise PermissionDenied
    audit.record(
        "website.removed", tenant=tenant, actor=actor, obj=page, metadata={"title": page.title}
    )
    page.delete()


def publish_gallery(*, actor: Any, tenant: Tenant) -> None:
    """Publish photo/video changes an editor saved as a draft."""
    if not media.can_publish(actor, tenant):
        raise PermissionDenied
    page = media.gallery_page(tenant)
    revision = page.get_latest_revision()
    if revision is not None and page.has_unpublished_changes:
        revision.publish(user=actor, skip_permission_checks=True)
        audit.record("website.published", tenant=tenant, actor=actor, obj=page, metadata={})
