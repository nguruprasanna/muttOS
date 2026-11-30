"""Public serving of tenant pages. Replaces Wagtail's global `serve` view: the page tree
root comes from the request's tenant (resolved by TenantMiddleware), never from the
hostname-to-Site mapping, so one tenant's URL can never reach another tenant's pages."""

from typing import Any

from django.http import Http404, HttpRequest, HttpResponse
from django.utils import translation
from wagtail import hooks
from wagtail.models import Locale

from apps.identity.permissions import tenant_capabilities
from apps.identity.roles import Capability

from .models import TenantSite


def serve_tenant_page(request: HttpRequest, path: str = "") -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    site = TenantSite.objects.select_related("home_page").filter(tenant=tenant).first()
    if site is None:
        from apps.tenants.views import tenant_home

        return tenant_home(request) if not path else _not_found()

    preview = False
    if not tenant.is_public:
        if Capability.TENANT_VIEW_DASHBOARD not in tenant_capabilities(request.user, tenant):
            raise Http404
        preview = True
    request.tenant_preview = preview  # type: ignore[attr-defined]

    components = [c for c in path.split("/") if c]
    home: Any = site.home_page
    lang = home.locale.language_code
    if components and components[0] in site.languages and components[0] != lang:
        lang = components.pop(0)
        locale = Locale.objects.filter(language_code=lang).first()
        home = home.get_translation_or_none(locale) if locale else None
        if home is None:
            raise Http404

    with translation.override(lang):
        page, args, kwargs = home.specific.route(request, components)
        for fn in hooks.get_hooks("before_serve_page"):
            result = fn(page, request, args, kwargs)
            if isinstance(result, HttpResponse):
                return result
        response = page.serve(request, *args, **kwargs)
        if hasattr(response, "render") and not getattr(response, "is_rendered", True):
            response = response.render()
    return response


def _not_found() -> HttpResponse:
    raise Http404


def no_global_serve(request: HttpRequest, path: str = "") -> HttpResponse:
    """Registered as `wagtail_serve` only so Wagtail can reverse URLs; never serves."""
    raise Http404
