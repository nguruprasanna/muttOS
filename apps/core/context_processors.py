from django.conf import settings
from django.http import HttpRequest


def platform(request: HttpRequest) -> dict[str, object]:
    return {
        "PLATFORM_NAME": settings.PLATFORM_NAME,
        "tenant": getattr(request, "tenant", None),
    }
