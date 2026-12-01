"""The site view-model: one plain description of a mutt's website.

Public templates (templates/sites/) render ONLY from this structure. It is built either
  * from the live Wagtail pages  (build_from_home) – what visitors see, or
  * from an AI Studio option     (build_from_spec) – previews before anything is saved.
So a preview is pixel-identical to what "Apply" will publish.
"""

from __future__ import annotations

from datetime import date, time
from typing import Any

from django.conf import settings
from django.utils import timezone
from django.utils.translation import gettext as _

from .models import (
    DEFAULT_SECTIONS,
    SECTION_CHOICES,
    BlogIndexPage,
    BlogPage,
    EventIndexPage,
    EventPage,
    GalleryImage,
    GalleryPage,
    GalleryVideo,
    Palette,
    SiteTemplate,
    TenantHomePage,
)

LANGUAGE_NAMES = dict(settings.LANGUAGES)


def _rendition(image: Any, spec: str) -> str | None:
    if image is None:
        return None
    try:
        return str(image.get_rendition(spec).url)
    except Exception:  # missing file on disk etc. – degrade to no photo, never 500
        return None


def gallery_photos(items: Any) -> list[dict[str, Any]]:
    """Small square-ish thumbnails for the grid; a large version opens in the viewer."""
    photos = []
    for g in items:
        thumb = _rendition(g.image, "fill-480x360-c80")
        if thumb:
            photos.append(
                {
                    "url": thumb,
                    "thumb": thumb,
                    "full": _rendition(g.image, "max-1600x1200") or thumb,
                    "alt": g.caption or g.image.title,
                    "caption": g.caption,
                }
            )
    return photos


def gallery_videos(items: Any) -> list[dict[str, Any]]:
    return [
        {
            "id": v.youtube_id,
            "title": v.title,
            "thumb": f"https://i.ytimg.com/vi/{v.youtube_id}/hqdefault.jpg",
            "watch": f"https://www.youtube.com/watch?v={v.youtube_id}",
        }
        for v in items
    ]


NEW_SECTIONS = {"sevas": "highlights", "campaigns": "events"}  # section -> place after


def _sections(order: list[str] | None) -> list[str]:
    chosen = [s for s in (order or []) if s in SECTION_CHOICES]
    if not chosen:
        return list(DEFAULT_SECTIONS)
    # Sites designed before sevas/campaigns existed get them in a sensible place; each
    # section renders only when the mutt has something to show.
    for section, after in NEW_SECTIONS.items():
        if section not in chosen:
            at = chosen.index(after) + 1 if after in chosen else min(1, len(chosen))
            chosen.insert(at, section)
    return chosen


def _parse_time(value: Any) -> Any:
    if isinstance(value, time) or not value:
        return value
    try:
        hours, minutes = str(value).split(":")[:2]
        return time(int(hours), int(minutes))
    except (ValueError, TypeError):
        return str(value)


def _parse_date(value: Any) -> date | None:
    if isinstance(value, date) or not value:
        return value or None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _live_collections(home: TenantHomePage, request: Any, current: Any = None) -> dict[str, Any]:
    """Things that always come from the real site: menu, events, news, photos."""
    menu = [
        {
            "title": p.title,
            "url": p.get_url(request),
            "current": current is not None and current.pk == p.pk,
        }
        for p in home.get_children().live().in_menu().specific()
    ]
    events = [
        {
            "title": e.title,
            "start": e.start,
            "location": e.location,
            "summary": e.summary,
            "url": e.get_url(request),
        }
        for e in EventPage.objects.live()
        .descendant_of(home)
        .filter(start__gte=timezone.now())
        .order_by("start")[:4]
    ]
    news = [
        {
            "title": n.title,
            "date": n.date,
            "summary": n.intro,
            "image": _rendition(n.feed_image, "fill-640x400"),
            "url": n.get_url(request),
        }
        for n in BlogPage.objects.live()
        .descendant_of(home)
        .select_related("feed_image")
        .order_by("-date", "-first_published_at")[:3]
    ]
    gallery_pages = GalleryPage.objects.live().descendant_of(home)
    gallery = gallery_photos(
        GalleryImage.objects.filter(page__in=gallery_pages)
        .select_related("image")
        .order_by("sort_order", "-id")[:8]
    )
    videos = gallery_videos(
        GalleryVideo.objects.filter(page__in=gallery_pages).order_by("sort_order", "-id")[:3]
    )

    def first_url(model: Any) -> str | None:
        page = model.objects.live().child_of(home).first()
        return page.get_url(request) if page else None

    languages = [
        {
            "code": t.locale.language_code,
            "name": LANGUAGE_NAMES.get(t.locale.language_code, ""),
            "url": t.get_url(request),
            "current": t.pk == home.pk,
        }
        for t in home.get_translations(inclusive=True).live().select_related("locale")
    ]
    return {
        "menu": menu,
        "events": events,
        "news": news,
        "gallery": gallery,
        "videos": videos,
        "events_url": first_url(EventIndexPage),
        "news_url": first_url(BlogIndexPage),
        "gallery_url": first_url(GalleryPage),
        "home_url": home.get_url(request),
        "login_url": (home.get_url(request) or "/").rstrip("/") + "/login/",
        "manage_url": (home.get_url(request) or "/").rstrip("/") + "/manage/",
        "languages": languages if len(languages) > 1 else [],
        **_temple_services(home, request, menu),
    }


def _temple_services(
    home: TenantHomePage, request: Any, menu: list[dict[str, Any]]
) -> dict[str, Any]:
    """Sevas, festivals and campaigns for the website (Phase D). Links are added to the
    menu only when there is something to show."""
    from apps.calendars.services import upcoming
    from apps.campaigns.services import progress, public_campaigns
    from apps.sevas.catalogue import translated
    from apps.sevas.models import Seva
    from apps.tenants.context import tenant_context

    tenant = home.tenant
    base = (home.get_url(request) or "/").rstrip("/") + "/"
    lang = home.locale.language_code
    from apps.reservations.models import Resource

    with tenant_context(tenant):
        sevas = list(Seva.objects.filter(active=True).order_by("position", "name")[:6])
        has_halls = Resource.objects.filter(active=True).exists()
    seva_cards = []
    for seva in sevas:
        name, description = translated(seva, lang)
        seva_cards.append(
            {
                "name": name,
                "description": description,
                "amount": seva.amount_paise,
                "url": f"{base}sevas/{seva.pk}/",
            }
        )
    campaigns = [
        {"title": c.title, "summary": c.summary, "url": f"{base}campaigns/{c.slug}/", **progress(c)}
        for c in public_campaigns(tenant)[:3]
    ]
    festivals = upcoming(tenant, within_days=45)
    path = getattr(request, "path", "")
    extra = [
        (bool(sevas), _("Sevas"), f"{base}sevas/"),
        (has_halls, _("Halls & rooms"), f"{base}halls/"),
        (bool(festivals), _("Calendar"), f"{base}calendar/"),
        (bool(campaigns), _("Donate"), f"{base}donate/"),
    ]
    for show, title, url in extra:
        if show:
            menu.append({"title": str(title), "url": url, "current": path.startswith(url)})
    return {
        "sevas": seva_cards,
        "sevas_url": f"{base}sevas/",
        "campaigns": campaigns,
        "donate_url": f"{base}donate/",
        "festivals": festivals[:5],
        "calendar_url": f"{base}calendar/",
    }


def build_from_home(home: TenantHomePage, request: Any, current: Any = None) -> dict[str, Any]:
    tenant = home.tenant
    highlights = [
        {
            "icon": b.value.get("icon", ""),
            "title": b.value.get("title", ""),
            "text": b.value.get("text", ""),
            "url": b.value["link"].url if b.value.get("link") else None,
        }
        for b in home.highlights
    ]
    timings = [
        {
            "label": b.value["label"],
            "opens": b.value["opens"],
            "closes": b.value["closes"],
            "note": b.value.get("note", ""),
        }
        for b in home.timings
    ]
    vm = {
        "name": home.title,
        "place": f"{tenant.locality}, {tenant.state}",
        "template": (home.site_template or SiteTemplate.DIVYA).lower(),
        "palette": (home.palette or Palette.SAFFRON).lower(),
        "lang": home.locale.language_code,
        "tagline": home.tagline,
        "hero": {
            "headline": home.hero_headline or home.title,
            "subheadline": home.hero_subheadline or home.tagline,
            "image": _rendition(home.hero_image, "fill-1800x1000"),
            "portrait": _rendition(home.hero_image, "fill-900x1100"),
            "alt": home.hero_image.title if home.hero_image else "",
        },
        "welcome": {"title": home.welcome_title, "text": home.welcome_text},
        "important_day": (
            {"title": home.important_day_title, "date": home.important_day_date}
            if home.important_day_title
            else None
        ),
        "announcement_html": str(home.announcement or ""),
        "highlights": highlights,
        "about": {"text": home.about_summary},
        "timings": timings,
        "visit": {
            "address": home.address,
            "phone": home.phone,
            "email": home.email,
            "map_url": home.map_url,
        },
        "cta": (
            {
                "title": home.cta_title,
                "text": home.cta_text,
                "label": home.cta_label or home.cta_title,
                "url": home.cta_page.url if home.cta_page else None,
            }
            if home.cta_title
            else None
        ),
        "sections": _sections(home.section_order),
        "body": home.body,
        "preview": getattr(request, "tenant_preview", False),
        "studio_preview": False,
    }
    vm.update(_live_collections(home, request, current))
    if vm["important_day"] is None and vm["festivals"]:
        first = vm["festivals"][0]
        vm["important_day"] = {"title": first.festival_name, "date": first.date}
    if vm["cta"] and not vm["cta"]["url"]:
        vm["cta"]["url"] = vm["events_url"]
    return vm


def build_from_spec(
    home: TenantHomePage, request: Any, content: dict[str, Any], option: dict[str, Any]
) -> dict[str, Any]:
    """Preview an AI option: the real site's photos/events/news + the proposed words,
    template, palette and section order. Nothing is written to the database."""
    vm = build_from_home(home, request)
    important = (content.get("important_days") or [None])[0]
    vm.update(
        {
            "template": str(option.get("template", "DIVYA")).lower(),
            "palette": str(option.get("palette", "SAFFRON")).lower(),
            "tagline": content.get("tagline") or vm["tagline"],
            "welcome": {
                "title": content.get("welcome_title", ""),
                "text": content.get("welcome_text", ""),
            },
            "about": {"text": "\n\n".join(content.get("about_paragraphs") or [])},
            "highlights": [
                {
                    "icon": h.get("icon", ""),
                    "title": h.get("title", ""),
                    "text": h.get("text", ""),
                    "url": None,
                }
                for h in content.get("highlights") or []
            ],
            "sections": _sections(option.get("section_order")),
            "studio_preview": True,
            "preview": True,
        }
    )
    vm["hero"] = {
        **vm["hero"],
        "headline": option.get("headline") or vm["name"],
        "subheadline": option.get("subheadline") or vm["tagline"],
    }
    if important and important.get("title"):
        vm["important_day"] = {
            "title": important["title"],
            "date": _parse_date(important.get("date")),
        }
    if content.get("timings"):
        vm["timings"] = [
            {
                "label": t.get("label", ""),
                "opens": _parse_time(t.get("opens")),
                "closes": _parse_time(t.get("closes")),
                "note": t.get("note", ""),
            }
            for t in content["timings"]
        ]
    if content.get("cta_title"):
        vm["cta"] = {
            "title": content["cta_title"],
            "text": content.get("cta_text", ""),
            "label": content.get("cta_label") or content["cta_title"],
            "url": vm["events_url"],
        }
    vm["body"] = None
    return vm
