import re
import uuid
from collections.abc import Callable

from django.conf import settings
from django.http import HttpRequest, HttpResponse

from .context import actor_id_var, request_id_var, source_var

_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")

GetResponse = Callable[[HttpRequest], HttpResponse]


class RequestContextMiddleware:
    """Assigns a request id and resets correlation context for every request."""

    def __init__(self, get_response: GetResponse) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        incoming = request.headers.get("X-Request-ID", "")
        request_id = incoming if _SAFE_REQUEST_ID.match(incoming) else uuid.uuid4().hex
        request.request_id = request_id  # type: ignore[attr-defined]
        tokens = [
            request_id_var.set(request_id),
            actor_id_var.set(""),
            source_var.set("ADMIN" if request.path.startswith(f"/{settings.ADMIN_URL}") else "WEB"),
        ]
        try:
            response = self.get_response(request)
        finally:
            for var, token in zip((request_id_var, actor_id_var, source_var), tokens, strict=True):
                var.reset(token)
        response["X-Request-ID"] = request_id
        return response


class SecurityHeadersMiddleware:
    """Adds a Content-Security-Policy and Permissions-Policy to every response."""

    def __init__(self, get_response: GetResponse) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        response = self.get_response(request)
        path = request.path_info
        if path.startswith("/" + settings.CMS_ADMIN_PATH):
            response.setdefault("Content-Security-Policy", settings.CONTENT_SECURITY_POLICY_ADMIN)
            # Live preview renders in a same-origin iframe.
            if response.get("X-Frame-Options") == "DENY":
                response["X-Frame-Options"] = "SAMEORIGIN"
        else:
            response.setdefault("Content-Security-Policy", settings.CONTENT_SECURITY_POLICY)
        # Field volunteers record the mutt's GPS location from their phone.
        geolocation = "(self)" if path.startswith("/field/") else "()"
        response.setdefault(
            "Permissions-Policy", f"camera=(self), microphone=(), geolocation={geolocation}"
        )
        return response
