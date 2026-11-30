from collections.abc import Callable
from typing import Any

from django.conf import settings
from django.db import transaction
from django.http import Http404, HttpRequest, HttpResponse, HttpResponsePermanentRedirect

from apps.core.context import actor_id_var

from .context import tenant_context, user_context
from .routing import lookup_slug, slug_from_host, slug_from_path


class TenantMiddleware:
    """Resolves the tenant for the request and runs the rest of the request inside
    ``tenant_context`` (application scoping + RLS setting), within one transaction.

    The tenant is derived ONLY from the host or the URL path – never from the request
    body – and authorization is checked separately by the view (capabilities).
    Responses with status >= 500 roll the transaction back.

    Note: tenant views must not return streaming responses, since streamed content
    would be produced after the tenant transaction has ended.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        request.tenant = None  # type: ignore[attr-defined]
        request.tenant_routing = None  # type: ignore[attr-defined]

        user = getattr(request, "user", None)
        user_id = user.pk if user is not None and user.is_authenticated else None
        token = actor_id_var.set(str(user_id) if user_id else "")
        try:
            return self._handle(request, user_id)
        finally:
            actor_id_var.reset(token)

    def _handle(self, request: HttpRequest, user_id: Any) -> HttpResponse:
        mode = "host"
        slug = slug_from_host(request.get_host())
        if slug is None:
            mode = "path"
            slug = slug_from_path(request.path_info)
        if slug is None:
            return self.get_response(request)

        found = lookup_slug(slug)
        if found.tenant is None:
            if mode == "host":
                raise Http404("Unknown tenant")
            # Path mode: let URL resolution 404 (or match a non-tenant route).
            return self.get_response(request)

        if found.is_alias:
            return HttpResponsePermanentRedirect(
                self._canonical_url(request, mode, slug, found.tenant.primary_slug)
            )

        tenant = found.tenant
        request.tenant = tenant  # type: ignore[attr-defined]
        request.tenant_routing = mode  # type: ignore[attr-defined]
        if mode == "host":
            request.urlconf = settings.TENANT_HOST_URLCONF  # type: ignore[attr-defined]

        with tenant_context(tenant), user_context(user_id):
            response = self.get_response(request)
            if response.status_code >= 500:
                transaction.set_rollback(True)
        return response

    def process_view(
        self, request: HttpRequest, view_func: Any, view_args: Any, view_kwargs: dict[str, Any]
    ) -> HttpResponse | None:
        # Tenant views never receive the slug: they must use request.tenant.
        if "tenant_slug" in view_kwargs:
            slug = view_kwargs.pop("tenant_slug")
            tenant = getattr(request, "tenant", None)
            if tenant is None or tenant.primary_slug != slug:
                raise Http404("Unknown tenant")
        return None

    @staticmethod
    def _canonical_url(request: HttpRequest, mode: str, old: str, new: str) -> str:
        if mode == "host":
            host = request.get_host().replace(old, new, 1)
            url = f"{request.scheme}://{host}{request.path}"
        else:
            rest = request.path_info.lstrip("/")[len(old) :]
            url = f"{request.META.get('SCRIPT_NAME', '')}/{new}{rest}"
        query = request.META.get("QUERY_STRING", "")
        return f"{url}?{query}" if query else url
