from django.conf import settings
from django.http import HttpRequest


def platform(request: HttpRequest) -> dict[str, object]:
    from apps.identity.permissions import platform_capabilities

    user = getattr(request, "user", None)
    caps = {c.value for c in platform_capabilities(user)} if user is not None else set()
    return {
        "PLATFORM_NAME": settings.PLATFORM_NAME,
        "tenant": getattr(request, "tenant", None),
        "platform_caps": caps,
        "CONTACT_EMAIL": settings.PLATFORM_CONTACT_EMAIL,
        "SELF_REGISTRATION_ENABLED": settings.SELF_REGISTRATION_ENABLED,
    }
