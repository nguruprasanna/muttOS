from typing import Any

from django import template

from ..urlutils import platform_url

register = template.Library()


@register.simple_tag(takes_context=True)
def purl(context: dict[str, Any], name: str, **kwargs: Any) -> str:
    """{% purl 'home' %} – platform URL that works on both apex and tenant hosts."""
    return platform_url(context["request"], name, **kwargs)
