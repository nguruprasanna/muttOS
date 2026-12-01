import time
from collections.abc import Callable
from functools import wraps
from typing import Any

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpRequest
from django.http.response import HttpResponseBase

from .permissions import has_capability, has_platform_capability
from .roles import Capability, PlatformCapability

View = Callable[..., HttpResponseBase]
AUTH_TIME_SESSION_KEY = "muttos_auth_at"


def tenant_capability_required(capability: Capability) -> Callable[[View], View]:
    """Require an authenticated member of ``request.tenant`` holding ``capability``."""

    def decorator(view: View) -> View:
        @wraps(view)
        def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
            tenant = getattr(request, "tenant", None)
            if tenant is None:
                raise Http404
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not has_capability(request.user, tenant, capability):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


def platform_capability_required(capability: PlatformCapability) -> Callable[[View], View]:
    def decorator(view: View) -> View:
        @wraps(view)
        def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not has_platform_capability(request.user, capability):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


def mark_authenticated_now(request: HttpRequest) -> None:
    request.session[AUTH_TIME_SESSION_KEY] = int(time.time())


def recent_auth_required(view: View) -> View:
    """For sensitive actions: the user must have (re-)authenticated recently.
    This is the hook where MFA / step-up authentication plugs in."""

    @wraps(view)
    def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
        auth_at = request.session.get(AUTH_TIME_SESSION_KEY, 0)
        if time.time() - auth_at > settings.RECENT_AUTH_MAX_AGE_SECONDS:
            return redirect_to_login(request.get_full_path())
        return view(request, *args, **kwargs)

    return wrapper


def tenant_any_capability_required(*capabilities: Capability) -> Callable[[View], View]:
    """Require a member of ``request.tenant`` holding at least one of ``capabilities``."""

    def decorator(view: View) -> View:
        @wraps(view)
        def wrapper(request: HttpRequest, *args: Any, **kwargs: Any) -> HttpResponseBase:
            from .permissions import tenant_capabilities

            tenant = getattr(request, "tenant", None)
            if tenant is None:
                raise Http404
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not set(capabilities) & tenant_capabilities(request.user, tenant):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapper

    return decorator
