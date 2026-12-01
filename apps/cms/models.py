"""Public website content for each mutt, built on Wagtail.

Tree layout (one tree per content language):

    Root
    └── PlatformRootPage            (never served; the default Site's root)
        ├── TenantHomePage  (tenant A, slug = A's primary slug)
        │   ├── AboutPage / GenericContentPage
        │   ├── EventIndexPage → EventPage
        │   ├── BlogIndexPage  → BlogPage
        │   └── GalleryPage
        └── TenantHomePage  (tenant B) …

Wagtail is NOT the tenant-security boundary (ADR 0001/0002): tenant isolation in the
admin comes from per-tenant groups, page/collection permissions, chooser/explorer
hooks and the admin allowlist (apps/cms/admin_guard.py), and is covered by tests.
Nothing sensitive (money, complaints, personal data) is stored in pages.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from django import forms
from django.conf import settings
from django.contrib.auth.models import Group
from django.contrib.postgres.fields import ArrayField
from django.core.paginator import Paginator
from django.core.validators import RegexValidator
from django.db import models
from django.http import Http404, HttpRequest
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from modelcluster.fields import ParentalKey
from wagtail.admin.forms import WagtailAdminPageForm
from wagtail.admin.panels import (
    FieldPanel,
    InlinePanel,
    MultiFieldPanel,
    ObjectList,
    TabbedInterface,
)
from wagtail.documents.models import AbstractDocument, Document
from wagtail.fields import RichTextField, StreamField
from wagtail.images.models import AbstractImage, AbstractRendition, Image
from wagtail.models import Collection, Orderable, Page
from wagtail.search import index

from apps.tenants.models import Tenant

from .blocks import CardBlock, ContentBlock, TimingBlock

SHORT_RICH_TEXT = ["bold", "italic", "link"]


# --- Media models -------------------------------------------------------------------------
# Custom models from day one (Wagtail cannot switch later without data migration). Tags
# are removed from the admin forms: taggit tags are global, so tag autocomplete would
# leak one mutt's tag vocabulary to another.


class TenantImage(AbstractImage):
    admin_form_fields = tuple(f for f in Image.admin_form_fields if f != "tags")

    class Meta(AbstractImage.Meta):
        verbose_name = _("photo")


class TenantRendition(AbstractRendition):
    image = models.ForeignKey(TenantImage, on_delete=models.CASCADE, related_name="renditions")

    class Meta:
        unique_together = (("image", "filter_spec", "focal_point_key"),)


class TenantDocument(AbstractDocument):
    admin_form_fields = tuple(f for f in Document.admin_form_fields if f != "tags")

    class Meta(AbstractDocument.Meta):
        verbose_name = _("document")


# --- Base classes ------------------------------------------------------------------------


class TenantPageForm(WagtailAdminPageForm):
    """Keeps top-level page slugs away from routes the tenant site already uses."""

    def clean(self) -> dict[str, Any]:
        cleaned = super().clean()
        slug = cleaned.get("slug")
        parent = getattr(self, "parent_page", None)
        if slug and parent is not None and isinstance(parent.specific, TenantHomePage):
            reserved = {
                "manage",
                "login",
                "sevas",
                "calendar",
                "donate",
                "campaigns",
                "pay",
                "halls",
            } | {code for code, _name in settings.LANGUAGES}
            if slug in reserved:
                self.add_error("slug", _("This address is reserved. Please choose another."))
        return cleaned


class TenantPage(Page):
    """Base for every page inside a mutt's site."""

    base_form_class = TenantPageForm

    class Meta:
        abstract = True

    def get_tenant_home(self) -> TenantHomePage | None:
        cached = getattr(self, "_tenant_home_cache", None)
        if cached is None:
            if isinstance(self, TenantHomePage):
                cached = self
            else:
                cached = (
                    TenantHomePage.objects.ancestor_of(self, inclusive=True)
                    .select_related("tenant", "locale")
                    .first()
                )
            self._tenant_home_cache = cached
        return cached

    def get_url_parts(self, request: HttpRequest | None = None) -> Any:
        """URLs follow the tenant's address, not the Wagtail tree:
        path mode  /{tenant-slug}/[{lang}/]{page path}
        host mode  https://{tenant-slug}.{base}/[{lang}/]{page path}
        The language prefix is omitted for the tenant's default language."""
        home = self.get_tenant_home()
        parts = super().get_url_parts(request)
        if home is None:
            return parts
        site_id, root_url = (parts[0], parts[1]) if parts else (None, None)
        if site_id is None:
            from wagtail.models import Site

            default = Site.objects.filter(is_default_site=True).first()
            site_id, root_url = (default.pk, default.root_url) if default else (None, "")
        tenant = home.tenant
        relative = self.url_path[len(home.url_path) :]
        lang = home.locale.language_code
        prefix = "" if lang == tenant.default_language else f"{lang}/"
        mode = getattr(request, "tenant_routing", None) or settings.TENANT_CANONICAL_ROUTING
        if mode == "host":
            public = urlsplit(settings.PLATFORM_PUBLIC_URL)
            port = f":{public.port}" if public.port else ""
            root_url = (
                f"{public.scheme}://{tenant.primary_slug}.{settings.PLATFORM_BASE_DOMAIN}{port}"
            )
            return site_id, root_url, f"/{prefix}{relative}"
        return site_id, root_url, f"/{tenant.primary_slug}/{prefix}{relative}"

    def get_context(self, request: HttpRequest, *args: Any, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context(request, *args, **kwargs)
        home = self.get_tenant_home()
        context["home"] = home
        context["site_tenant"] = home.tenant if home else None
        context["preview"] = getattr(request, "tenant_preview", False)
        if home is not None:
            from .sitevm import build_from_home

            context["site"] = build_from_home(home, request, current=self)
            context["is_home"] = self.pk == home.pk
        return context


class PlatformRootPage(Page):
    """Container for all tenant sites. Never served publicly."""

    parent_page_types = ["wagtailcore.Page"]
    subpage_types = ["cms.TenantHomePage"]
    max_count_per_parent = 1
    is_creatable = False

    def serve(self, request: HttpRequest, *args: Any, **kwargs: Any) -> Any:
        raise Http404


# --- Tenant home --------------------------------------------------------------------------


class SiteTemplate(models.TextChoices):
    """The four website templates. Each is a complete design, not a colour swap."""

    DIVYA = "DIVYA", _("Divya – elegant and devotional (serif, gold ornaments, framed photo)")
    UTSAVA = "UTSAVA", _("Utsava – festive and bold (full-width photo, bright cards)")
    SHANTI = "SHANTI", _("Shanti – calm and minimal (lots of space, very fast on phones)")
    PARAMPARA = "PARAMPARA", _("Parampara – heritage (temple arches, carved-stone headings)")


class Palette(models.TextChoices):
    SAFFRON = "SAFFRON", _("Saffron & gold")
    KUMKUM = "KUMKUM", _("Kumkum & turmeric")
    TULASI = "TULASI", _("Tulasi green & brass")
    PEACOCK = "PEACOCK", _("Peacock blue & gold")
    LOTUS = "LOTUS", _("Lotus pink & sandal")
    WHITE = "WHITE", _("Pure white (white pages, saffron accents)")


# Home page sections after the hero (the next important day is always in the hero).
SECTION_CHOICES = [
    "highlights",
    "sevas",
    "about",
    "timings",
    "events",
    "campaigns",
    "news",
    "gallery",
    "visit",
    "cta",
]
DEFAULT_SECTIONS = [
    "highlights",
    "sevas",
    "timings",
    "events",
    "campaigns",
    "about",
    "gallery",
    "news",
    "visit",
    "cta",
]


class TenantHomePage(TenantPage):
    # Shared by all language versions of the home page (copied on translation).
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="+", editable=False)
    tagline = models.CharField(_("short welcome line"), max_length=200, blank=True)
    hero_image = models.ForeignKey(
        settings.WAGTAILIMAGES_IMAGE_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("main photo"),
    )
    announcement = RichTextField(_("announcement"), features=SHORT_RICH_TEXT, blank=True)
    important_day_title = models.CharField(
        _("next important day"), max_length=120, blank=True, help_text=_("e.g. Aradhana Mahotsava")
    )
    important_day_date = models.DateField(_("date"), null=True, blank=True)
    timings = StreamField([("timing", TimingBlock())], blank=True, verbose_name=_("timings"))
    address = models.TextField(_("address"), blank=True)
    phone = models.CharField(_("phone"), max_length=20, blank=True)
    email = models.EmailField(_("email"), blank=True)
    map_url = models.URLField(
        _("map link"), blank=True, help_text=_("Paste a Google Maps / OpenStreetMap link")
    )
    body = StreamField(ContentBlock(), blank=True, verbose_name=_("more about the mutt"))
    # --- Website design & AI-written content (see apps.studio) ---
    site_template = models.CharField(
        _("website template"),
        max_length=16,
        choices=SiteTemplate.choices,
        default=SiteTemplate.DIVYA,
    )
    palette = models.CharField(
        _("colours"), max_length=16, choices=Palette.choices, default=Palette.SAFFRON
    )
    hero_headline = models.CharField(_("headline"), max_length=140, blank=True)
    hero_subheadline = models.CharField(_("sub-headline"), max_length=240, blank=True)
    welcome_title = models.CharField(_("welcome title"), max_length=120, blank=True)
    welcome_text = models.TextField(_("welcome text"), blank=True)
    about_summary = models.TextField(_("about the mutt (short)"), blank=True)
    highlights = StreamField([("card", CardBlock())], blank=True, verbose_name=_("highlight cards"))
    cta_title = models.CharField(_("invitation title"), max_length=120, blank=True)
    cta_text = models.CharField(_("invitation text"), max_length=300, blank=True)
    cta_label = models.CharField(_("button text"), max_length=40, blank=True)
    cta_page = models.ForeignKey(
        "wagtailcore.Page",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("button goes to"),
    )
    section_order = models.JSONField(default=list, blank=True)

    parent_page_types = ["cms.PlatformRootPage"]
    subpage_types = [
        "cms.AboutPage",
        "cms.EventIndexPage",
        "cms.BlogIndexPage",
        "cms.GalleryPage",
        "cms.GenericContentPage",
    ]
    is_creatable = False  # created by provisioning only

    content_panels = [
        FieldPanel("title"),
        FieldPanel("tagline"),
        FieldPanel("hero_image"),
        MultiFieldPanel(
            [FieldPanel("hero_headline"), FieldPanel("hero_subheadline")], heading=_("Headline")
        ),
        MultiFieldPanel(
            [FieldPanel("welcome_title"), FieldPanel("welcome_text"), FieldPanel("about_summary")],
            heading=_("Welcome & about"),
        ),
        FieldPanel("highlights"),
        MultiFieldPanel(
            [FieldPanel("important_day_title"), FieldPanel("important_day_date")],
            heading=_("Today / next important day"),
        ),
        FieldPanel("announcement"),
        FieldPanel("timings"),
        MultiFieldPanel(
            [
                FieldPanel("address"),
                FieldPanel("phone"),
                FieldPanel("email"),
                FieldPanel("map_url"),
            ],
            heading=_("Visit & contact"),
        ),
        MultiFieldPanel(
            [
                FieldPanel("cta_title"),
                FieldPanel("cta_text"),
                FieldPanel("cta_label"),
                FieldPanel("cta_page"),
            ],
            heading=_("Invitation banner"),
        ),
        FieldPanel("body"),
    ]
    design_panels = [
        FieldPanel(
            "site_template",
            widget=forms.RadioSelect,
            help_text=_("Change any time – use Preview to see each design."),
        ),
        FieldPanel("palette", widget=forms.RadioSelect),
    ]
    edit_handler = TabbedInterface(
        [
            ObjectList(content_panels, heading=_("Content")),
            ObjectList(design_panels, heading=_("Design")),
            ObjectList(Page.promote_panels, heading=_("Promote")),
            ObjectList(Page.settings_panels, heading=_("Settings")),
        ]
    )
    search_fields = Page.search_fields + [index.SearchField("tagline"), index.SearchField("body")]

    class Meta:
        verbose_name = _("mutt home page")

    template = "sites/home.html"


# --- Content pages ------------------------------------------------------------------------


class AboutPage(TenantPage):
    image = models.ForeignKey(
        settings.WAGTAILIMAGES_IMAGE_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    body = StreamField(ContentBlock(), blank=True)

    parent_page_types = ["cms.TenantHomePage"]
    subpage_types: list[str] = []
    max_count_per_parent = 1
    content_panels = Page.content_panels + [FieldPanel("image"), FieldPanel("body")]
    search_fields = Page.search_fields + [index.SearchField("body")]

    class Meta:
        verbose_name = _("about page")


class GenericContentPage(TenantPage):
    body = StreamField(ContentBlock(), blank=True)

    parent_page_types = ["cms.TenantHomePage", "cms.GenericContentPage"]
    subpage_types = ["cms.GenericContentPage"]
    content_panels = Page.content_panels + [FieldPanel("body")]
    search_fields = Page.search_fields + [index.SearchField("body")]

    class Meta:
        verbose_name = _("information page")


class BlogIndexPage(TenantPage):
    intro = RichTextField(features=SHORT_RICH_TEXT, blank=True)

    parent_page_types = ["cms.TenantHomePage"]
    subpage_types = ["cms.BlogPage"]
    max_count_per_parent = 1
    content_panels = Page.content_panels + [FieldPanel("intro")]

    class Meta:
        verbose_name = _("news & articles list")

    def get_context(self, request: HttpRequest, *args: Any, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context(request, *args, **kwargs)
        posts = BlogPage.objects.live().child_of(self).order_by("-date", "-first_published_at")
        context["posts"] = Paginator(posts, 10).get_page(request.GET.get("page"))
        return context


class BlogPage(TenantPage):
    date = models.DateField(_("date"), default=timezone.localdate)
    intro = models.CharField(_("summary"), max_length=250, blank=True)
    feed_image = models.ForeignKey(
        settings.WAGTAILIMAGES_IMAGE_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name=_("photo"),
    )
    body = StreamField(ContentBlock(), blank=True)

    parent_page_types = ["cms.BlogIndexPage"]
    subpage_types: list[str] = []
    content_panels = Page.content_panels + [
        FieldPanel("date"),
        FieldPanel("intro"),
        FieldPanel("feed_image"),
        FieldPanel("body"),
    ]
    search_fields = Page.search_fields + [index.SearchField("intro"), index.SearchField("body")]

    class Meta:
        verbose_name = _("news / article")


class EventIndexPage(TenantPage):
    intro = RichTextField(features=SHORT_RICH_TEXT, blank=True)

    parent_page_types = ["cms.TenantHomePage"]
    subpage_types = ["cms.EventPage"]
    max_count_per_parent = 1
    content_panels = Page.content_panels + [FieldPanel("intro")]

    class Meta:
        verbose_name = _("events list")

    def get_context(self, request: HttpRequest, *args: Any, **kwargs: Any) -> dict[str, Any]:
        context = super().get_context(request, *args, **kwargs)
        events = EventPage.objects.live().child_of(self)
        now = timezone.now()
        context["upcoming"] = events.filter(start__gte=now).order_by("start")
        context["past"] = events.filter(start__lt=now).order_by("-start")[:12]
        return context


class EventPage(TenantPage):
    start = models.DateTimeField(_("starts"))
    end = models.DateTimeField(_("ends"), null=True, blank=True)
    location = models.CharField(_("place"), max_length=200, blank=True)
    summary = models.CharField(_("summary"), max_length=250, blank=True)
    image = models.ForeignKey(
        settings.WAGTAILIMAGES_IMAGE_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    body = StreamField(ContentBlock(), blank=True)

    parent_page_types = ["cms.EventIndexPage"]
    subpage_types: list[str] = []
    content_panels = Page.content_panels + [
        MultiFieldPanel(
            [FieldPanel("start"), FieldPanel("end"), FieldPanel("location")],
            heading=_("When & where"),
        ),
        FieldPanel("summary"),
        FieldPanel("image"),
        FieldPanel("body"),
    ]
    search_fields = Page.search_fields + [index.SearchField("summary"), index.SearchField("body")]

    class Meta:
        verbose_name = _("event")


class GalleryPage(TenantPage):
    intro = RichTextField(features=SHORT_RICH_TEXT, blank=True)

    parent_page_types = ["cms.TenantHomePage"]
    subpage_types: list[str] = []
    content_panels = Page.content_panels + [
        FieldPanel("intro"),
        InlinePanel("gallery_images", label=_("Photos")),
        InlinePanel("gallery_videos", label=_("YouTube videos")),
    ]

    class Meta:
        verbose_name = _("photo gallery")

    def get_context(self, request: HttpRequest, *args: Any, **kwargs: Any) -> dict[str, Any]:
        from .sitevm import gallery_photos, gallery_videos

        context = super().get_context(request, *args, **kwargs)
        # .all() (not a DB query) so Wagtail previews of unsaved changes work too.
        by_order = lambda item: item.sort_order or 0  # noqa: E731
        context["photos"] = gallery_photos(sorted(self.gallery_images.all(), key=by_order))
        context["videos"] = gallery_videos(sorted(self.gallery_videos.all(), key=by_order))
        return context


class GalleryImage(Orderable):
    page = ParentalKey(GalleryPage, on_delete=models.CASCADE, related_name="gallery_images")
    image = models.ForeignKey(
        settings.WAGTAILIMAGES_IMAGE_MODEL, on_delete=models.CASCADE, related_name="+"
    )
    caption = models.CharField(max_length=250, blank=True)

    panels = [FieldPanel("image"), FieldPanel("caption")]


class GalleryVideo(Orderable):
    """A YouTube video shown in the gallery. Only the 11-character video id is stored;
    it is played from youtube-nocookie.com, and only after the visitor clicks play."""

    page = ParentalKey(GalleryPage, on_delete=models.CASCADE, related_name="gallery_videos")
    youtube_id = models.CharField(
        _("YouTube video id"),
        max_length=11,
        validators=[RegexValidator(r"^[A-Za-z0-9_-]{11}$", _("Not a YouTube video id."))],
    )
    title = models.CharField(max_length=200, blank=True)

    panels = [FieldPanel("youtube_id"), FieldPanel("title")]

    @property
    def thumbnail_url(self) -> str:
        return f"https://i.ytimg.com/vi/{self.youtube_id}/hqdefault.jpg"


# --- Tenant ↔ CMS registry ----------------------------------------------------------------


class TenantSite(models.Model):
    """Links a tenant to its Wagtail objects. Created only by apps.cms.provisioning."""

    tenant = models.OneToOneField(Tenant, on_delete=models.CASCADE, related_name="cms_site")
    home_page = models.OneToOneField(TenantHomePage, on_delete=models.PROTECT, related_name="+")
    collection = models.OneToOneField(Collection, on_delete=models.PROTECT, related_name="+")
    editors_group = models.OneToOneField(Group, on_delete=models.PROTECT, related_name="+")
    publishers_group = models.OneToOneField(Group, on_delete=models.PROTECT, related_name="+")
    # Content languages the mutt publishes in; the first is the tenant's default.
    languages = ArrayField(models.CharField(max_length=10), default=list)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"CMS site for {self.tenant}"
