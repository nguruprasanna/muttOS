from django.http import HttpRequest, HttpResponse
from django.shortcuts import render


def permission_denied(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    """Explain WHO is signed in and where they can go, instead of a bare refusal."""
    context: dict[str, object] = {}
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        from apps.identity.permissions import user_tenants
        from apps.tenants.routing import tenant_reverse

        context["my_mutts"] = [
            {"name": t.name, "url": tenant_reverse("tenant:manage", t)} for t in user_tenants(user)
        ]
        context["next"] = request.get_full_path()
    return render(request, "403.html", context, status=403)


def not_found(request: HttpRequest, exception: Exception | None = None) -> HttpResponse:
    return render(request, "404.html", status=404)
