from typing import Any

from django.conf import settings
from django.http import HttpRequest


def platform(request: HttpRequest) -> dict[str, object]:
    from apps.identity.permissions import platform_capabilities

    user = getattr(request, "user", None)
    caps = {c.value for c in platform_capabilities(user)} if user is not None else set()
    tenant = getattr(request, "tenant", None)
    extra: dict[str, object] = {}
    if tenant is not None and user is not None and user.is_authenticated:
        extra = _mutt_console(request, tenant, user)
    return {
        **extra,
        "PLATFORM_NAME": settings.PLATFORM_NAME,
        "tenant": getattr(request, "tenant", None),
        "platform_caps": caps,
        "CONTACT_EMAIL": settings.PLATFORM_CONTACT_EMAIL,
        "SELF_REGISTRATION_ENABLED": settings.SELF_REGISTRATION_ENABLED,
    }


def _mutt_console(request: HttpRequest, tenant: Any, user: Any) -> dict[str, object]:
    """Sidebar data for the mutt admin console. Lazy: only evaluated if a template uses it."""
    from functools import cache

    @cache
    def caps() -> set[str]:
        from apps.identity.permissions import tenant_capabilities

        return {c.value for c in tenant_capabilities(user, tenant)}

    @cache
    def can_media() -> bool:
        from apps.cms.media import can_edit

        return can_edit(user, tenant)

    @cache
    def cms_edit_url() -> str:
        from apps.cms.models import TenantSite

        site = TenantSite.objects.filter(tenant=tenant).only("home_page_id").first()
        return f"/{settings.CMS_ADMIN_PATH}pages/{site.home_page_id}/" if site else ""

    @cache
    def membership_role() -> str:
        from apps.identity.models import TenantMembership
        from apps.tenants.context import tenant_context

        with tenant_context(tenant):
            m = TenantMembership.objects.filter(user=user, is_active=True).first()
            return str(m.get_role_display()) if m else ""

    return {
        "caps": caps,
        "can_media": can_media,
        "cms_edit_url": cms_edit_url,
        "membership_role": membership_role,
    }
