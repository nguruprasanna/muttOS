from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from apps.tenants.models import PublicationStatus, Tenant, TenantStatus


def home(request: HttpRequest) -> HttpResponse:
    """Platform landing page and directory of live mutt websites."""
    tenants = Tenant.objects.filter(
        status=TenantStatus.VERIFIED, publication_status=PublicationStatus.PUBLISHED
    ).only("name", "primary_slug", "locality", "state")
    my_memberships = []
    if request.user.is_authenticated:
        from apps.identity.models import TenantMembership
        from apps.tenants.context import user_context

        with user_context(request.user.pk):
            # all_tenants: still filtered by RLS to this user's own rows.
            my_memberships = list(
                TenantMembership.all_tenants.filter(user=request.user, is_active=True)
                .select_related("tenant")
                .order_by("tenant__name")
            )
    seen: dict[object, object] = {}
    for m in my_memberships:
        seen.setdefault(m.tenant_id, m.tenant)
    return render(
        request, "core/home.html", {"tenants": tenants, "my_tenants": list(seen.values())}
    )
