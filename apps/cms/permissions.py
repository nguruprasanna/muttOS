"""Maps MuttOS capabilities onto Wagtail groups. Our RBAC stays the source of truth:
Wagtail group membership is derived state, recomputed whenever roles or tenant status
change, never edited by hand."""

from __future__ import annotations

from typing import Any

from django.db.models import Q
from wagtail.models import Page

from apps.identity.roles import Capability
from apps.tenants.models import Tenant

from .models import TenantHomePage, TenantSite


def sync_cms_groups(tenant: Tenant, user: Any) -> None:
    from apps.identity.permissions import tenant_capabilities

    site = (
        TenantSite.objects.filter(tenant=tenant)
        .select_related("editors_group", "publishers_group")
        .first()
    )
    if site is None or user is None or user.pk is None:
        return
    caps = tenant_capabilities(user, tenant)
    for group, wanted in (
        (site.editors_group, Capability.CONTENT_EDIT in caps),
        (site.publishers_group, Capability.CONTENT_PUBLISH in caps),
    ):
        if wanted:
            user.groups.add(group)
        else:
            user.groups.remove(group)


def sync_all_cms_groups(tenant: Tenant) -> None:
    from apps.identity.models import TenantMembership, User
    from apps.tenants.context import tenant_context

    with tenant_context(tenant):
        user_ids = set(TenantMembership.objects.values_list("user_id", flat=True))
    site = TenantSite.objects.filter(tenant=tenant).first()
    if site is not None:
        user_ids |= set(site.editors_group.user_set.values_list("pk", flat=True))
        user_ids |= set(site.publishers_group.user_set.values_list("pk", flat=True))
    for user in User.objects.filter(pk__in=user_ids):
        sync_cms_groups(tenant, user)


def cms_home_paths_for_user(user: Any) -> list[str]:
    """Tree paths of every tenant home (all languages) the user may work on."""
    group_ids = list(user.groups.values_list("pk", flat=True))
    sites = TenantSite.objects.filter(
        Q(editors_group_id__in=group_ids) | Q(publishers_group_id__in=group_ids)
    )
    tenant_ids = list(sites.values_list("tenant_id", flat=True))
    return list(
        TenantHomePage.objects.filter(tenant_id__in=tenant_ids).values_list("path", flat=True)
    )


def restrict_to_user_tenants(pages: Any, user: Any) -> Any:
    """Filter a page queryset to the user's tenant subtrees (plus ancestors needed to
    navigate to them). Superusers are unrestricted."""
    if user.is_superuser:
        return pages
    paths = cms_home_paths_for_user(user)
    if not paths:
        return pages.none()
    inside = Q()
    ancestors: set[str] = set()
    for path in paths:
        inside |= Q(path__startswith=path)
        ancestors |= {path[: i * Page.steplen] for i in range(1, len(path) // Page.steplen)}
    return pages.filter(inside | Q(path__in=ancestors))
