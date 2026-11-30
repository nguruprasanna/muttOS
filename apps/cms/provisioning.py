"""Creates and maintains each tenant's Wagtail objects. All functions are idempotent."""

from __future__ import annotations

import logging
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth.models import Group, Permission
from django.db import transaction
from wagtail.models import (
    Collection,
    GroupApprovalTask,
    GroupCollectionPermission,
    GroupPagePermission,
    Locale,
    Page,
    Site,
    Workflow,
    WorkflowPage,
    WorkflowTask,
)

from apps.audit import service as audit
from apps.tenants.models import Tenant

from .models import (
    AboutPage,
    BlogIndexPage,
    EventIndexPage,
    GalleryPage,
    PlatformRootPage,
    TenantHomePage,
    TenantSite,
)

logger = logging.getLogger("muttos.cms")

# Wagtail's initial migrations create these with permissions on the WHOLE tree. In a
# multi-tenant install that is a cross-tenant back door, so they are removed.
STOCK_GROUPS = ("Moderators", "Editors")

EDITOR_PAGE_PERMS = ("add_page", "change_page")
PUBLISHER_PAGE_PERMS = ("add_page", "change_page", "publish_page", "lock_page", "unlock_page")
EDITOR_MEDIA_PERMS = ("add", "change", "choose")
PUBLISHER_MEDIA_PERMS = ("add", "change", "choose", "delete")


def _perm(app_label: str, codename: str) -> Permission:
    return Permission.objects.get(content_type__app_label=app_label, codename=codename)


def ensure_locales() -> None:
    for code, _name in settings.LANGUAGES:
        Locale.objects.get_or_create(language_code=code)


def remove_unconfigured_locales() -> list[str]:
    """Drop Wagtail locales for languages no longer in settings.LANGUAGES.

    Only the platform's own empty container pages are deleted. A locale that still
    holds any mutt content is kept (and reported) – content is never deleted here."""
    configured = {code for code, _name in settings.LANGUAGES}
    removed = []
    for locale in Locale.objects.exclude(language_code__in=configured):
        for page in PlatformRootPage.objects.filter(locale=locale):
            if not page.get_children().exists():
                page.delete()
        if Page.objects.filter(locale=locale).exists():
            logger.warning(
                "Locale %s still has pages; not removed",
                locale.language_code,
                extra={"event": "cms.locale_kept"},
            )
            continue
        removed.append(locale.language_code)
        locale.delete()
    return removed


@transaction.atomic
def ensure_cms_bootstrap() -> PlatformRootPage:
    """Platform root page in every locale, default Site pointing at it, stock global
    groups/workflow removed."""
    ensure_locales()
    default_locale = Locale.objects.get(language_code=settings.LANGUAGE_CODE)
    remove_unconfigured_locales()
    # Wagtail creates these in its migrations; recreate if a database flush removed them.
    if not Page.objects.filter(depth=1).exists():
        Page.add_root(instance=Page(title="Root", slug="root", locale=default_locale))
    if not Collection.objects.filter(depth=1).exists():
        Collection.add_root(name="Root")
    root = Page.get_first_root_node()

    platform = PlatformRootPage.objects.filter(locale=default_locale).first()
    if platform is None:
        platform = PlatformRootPage(title="Mutt sites", slug="mutt-sites", locale=default_locale)
        root.add_child(instance=platform)
    for locale in Locale.objects.exclude(pk=default_locale.pk):
        if not platform.has_translation(locale):
            copy = platform.copy_for_translation(locale)
            copy.live = True
            copy.save()

    public = urlsplit(settings.PLATFORM_PUBLIC_URL)
    site = Site.objects.filter(is_default_site=True).first() or Site(is_default_site=True)
    site.hostname = public.hostname or settings.PLATFORM_BASE_DOMAIN
    site.port = public.port or (443 if public.scheme == "https" else 80)
    site.root_page = platform
    site.site_name = settings.PLATFORM_NAME
    site.save()

    # Remove Wagtail's stock welcome page (depth 2, plain Page) once nothing uses it.
    for stock in Page.objects.filter(depth=2).exclude(pk=platform.pk):
        if (
            type(stock.specific) is Page
            and not stock.get_children().exists()
            and not Site.objects.filter(root_page=stock).exists()
        ):
            stock.delete()

    WorkflowPage.objects.filter(page=root).delete()
    for group in Group.objects.filter(name__in=STOCK_GROUPS):
        GroupPagePermission.objects.filter(group=group).delete()
        GroupCollectionPermission.objects.filter(group=group).delete()
        group.delete()
    return platform


def _grant_page_permissions(site: TenantSite, home: Page) -> None:
    for group, perms in (
        (site.editors_group, EDITOR_PAGE_PERMS),
        (site.publishers_group, PUBLISHER_PAGE_PERMS),
    ):
        for codename in perms:
            GroupPagePermission.objects.get_or_create(
                group=group, page=home, permission=_perm("wagtailcore", codename)
            )
    workflow = Workflow.objects.filter(workflow_pages__page=site.home_page).first()
    if workflow is not None:
        WorkflowPage.objects.get_or_create(page=home, defaults={"workflow": workflow})


def _grant_group_permissions(site: TenantSite) -> None:
    admin_access = _perm("wagtailadmin", "access_admin")
    translate = _perm("simple_translation", "submit_translation")
    for group, media_perms in (
        (site.editors_group, EDITOR_MEDIA_PERMS),
        (site.publishers_group, PUBLISHER_MEDIA_PERMS),
    ):
        group.permissions.add(admin_access, translate)
        # Wagtail authorises media against its base models (auth_model=Image/Document)
        # even when custom image/document models are in use.
        for action in media_perms:
            for app_label, model in (("wagtailimages", "image"), ("wagtaildocs", "document")):
                GroupCollectionPermission.objects.get_or_create(
                    group=group,
                    collection=site.collection,
                    permission=_perm(app_label, f"{action}_{model}"),
                )


def _create_workflow(tenant: Tenant, site: TenantSite) -> None:
    workflow = Workflow.objects.create(name=f"{tenant.name} – approval [{tenant.pk.hex[:8]}]")
    task = GroupApprovalTask.objects.create(name=f"Approval by {tenant.name} publishers")
    task.groups.set([site.publishers_group])
    WorkflowTask.objects.create(workflow=workflow, task=task, sort_order=0)
    WorkflowPage.objects.create(page=site.home_page, workflow=workflow)


def _content_language(tenant: Tenant) -> str:
    codes = {code for code, _name in settings.LANGUAGES}
    return tenant.default_language if tenant.default_language in codes else settings.LANGUAGE_CODE


@transaction.atomic
def provision_tenant_cms(tenant: Tenant) -> TenantSite:
    existing = TenantSite.objects.filter(tenant=tenant).first()
    if existing is not None:
        return existing

    platform = ensure_cms_bootstrap()
    lang = _content_language(tenant)
    locale = Locale.objects.get(language_code=lang)
    parent = platform.get_translation(locale)

    home = TenantHomePage(
        title=tenant.name,
        slug=tenant.primary_slug,
        tenant=tenant,
        locale=locale,
        address=f"{tenant.locality}, {tenant.state}",
    )
    parent.add_child(instance=home)
    home.save_revision(log_action=False).publish(log_action=False)

    starters = [
        EventIndexPage(title="Events", slug="events", show_in_menus=True),
        BlogIndexPage(title="News", slug="news", show_in_menus=True),
        GalleryPage(title="Photos", slug="photos", show_in_menus=True),
    ]
    for page in starters:
        page.locale = locale
        home.add_child(instance=page)
    # About starts as a draft so an empty page never goes public.
    about = AboutPage(title="About", slug="about", show_in_menus=True, live=False, locale=locale)
    home.add_child(instance=about)
    about.save_revision(log_action=False)

    collection = Collection.get_first_root_node().add_child(
        name=f"{tenant.name} [{tenant.primary_slug}]"
    )
    site = TenantSite.objects.create(
        tenant=tenant,
        home_page=home,
        collection=collection,
        editors_group=Group.objects.create(name=f"tenant:{tenant.pk}:editors"),
        publishers_group=Group.objects.create(name=f"tenant:{tenant.pk}:publishers"),
        languages=[lang],
    )
    _grant_group_permissions(site)
    _create_workflow(tenant, site)
    _grant_page_permissions(site, home)
    audit.record("cms.provisioned", obj=site, tenant=tenant, metadata={"language": lang})
    return site


@transaction.atomic
def enable_language(tenant: Tenant, language_code: str, *, actor: object) -> Page:
    """Add a content language: copies the home page into that locale as a DRAFT for the
    mutt's editors to translate (no machine translation). Child pages are translated
    one by one with Wagtail's "Translate" action."""
    from apps.identity.permissions import require_capability
    from apps.identity.roles import Capability

    require_capability(actor, tenant, Capability.CONTENT_PUBLISH)
    if language_code not in {code for code, _name in settings.LANGUAGES}:
        raise ValueError(f"Unsupported language {language_code!r}")
    site = TenantSite.objects.select_for_update().get(tenant=tenant)
    locale = Locale.objects.get(language_code=language_code)
    home = site.home_page
    translated = home.get_translation_or_none(locale)
    if translated is None:
        translated = home.copy_for_translation(locale)
    _grant_page_permissions(site, translated)
    if language_code not in site.languages:
        site.languages = [*site.languages, language_code]
        site.save(update_fields=["languages"])
        audit.record(
            "cms.language_enabled",
            obj=site,
            tenant=tenant,
            actor=actor,
            metadata={"language": language_code},
        )
    return translated


def sync_home_after_slug_change(tenant: Tenant) -> None:
    """Keep the home page slug equal to the tenant slug (admin readability only; public
    URLs are computed from the tenant itself)."""
    site = TenantSite.objects.filter(tenant=tenant).first()
    if site is None:
        return
    for home in TenantHomePage.objects.filter(tenant=tenant):
        if home.slug != tenant.primary_slug:
            home.slug = tenant.primary_slug
            home.save(update_fields=["slug", "url_path"])
