from typing import Any

from django import template

from ..routing import tenant_reverse

register = template.Library()


@register.simple_tag(takes_context=True)
def turl(context: dict[str, Any], name: str, **kwargs: Any) -> str:
    """{% turl 'tenant:manage' %} – reverse a tenant URL for the current request's tenant
    in whichever addressing mode (path or host) the request arrived with."""
    request = context["request"]
    return tenant_reverse(name, request.tenant, request.tenant_routing or "path", kwargs=kwargs)


@register.simple_tag
def tenant_url(tenant: Any, name: str = "tenant:home") -> str:
    """Path-mode URL for an arbitrary tenant (e.g. in the platform directory)."""
    return tenant_reverse(name, tenant, "path")
