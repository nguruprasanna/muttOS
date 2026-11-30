"""Deny-by-default access to the Wagtail admin for tenant staff.

Wagtail's admin was designed for a single organisation. Several areas (reports, users,
groups, sites, locales, collections, workflow administration, snippets, settings) are
either global or not filtered per tenant. Tenant staff may therefore only reach the
areas below, each of which is permission-filtered per page/collection and covered by
tests/isolation/test_cms_admin_isolation.py. Superusers (platform operators) are not
restricted. Password login/reset are disabled for everyone: sign-in is OTP only.
"""

from collections.abc import Callable
from urllib.parse import quote

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect

TENANT_STAFF_ALLOWED = (
    "pages/",
    "choose-page/",
    "images/",
    "documents/",
    "account/",
    "logout/",
    "jsi18n/",
    "sprite/",
    "translation/",
    "api/",  # v3 explorer API: filtered by page permissions + our explorer hook
)


class CmsAdminGuardMiddleware:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        prefix = "/" + settings.CMS_ADMIN_PATH
        path = request.path_info
        if path.startswith(prefix):
            rest = path[len(prefix) :]
            if rest.startswith(("login/", "password_reset/")):
                next_url = request.GET.get("next") or prefix
                return HttpResponseRedirect(
                    f"{settings.WAGTAILADMIN_LOGIN_URL}?next={quote(next_url)}"
                )
            user = request.user
            if (
                user.is_authenticated
                and not user.is_superuser
                and rest
                and not rest.startswith(TENANT_STAFF_ALLOWED)
            ):
                raise PermissionDenied("This admin area is not available to mutt staff")
        return self.get_response(request)
