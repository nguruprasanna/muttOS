from typing import Any

from django import template
from django.conf import settings

register = template.Library()
LANGUAGE_NAMES = dict(settings.LANGUAGES)


@register.simple_tag(takes_context=True)
def page_languages(context: dict[str, Any], page: Any) -> list[dict[str, Any]]:
    """Live language versions of this page, for the language switcher."""
    request = context.get("request")
    versions = page.get_translations(inclusive=True).live().select_related("locale")
    return [
        {
            "code": p.locale.language_code,
            "name": LANGUAGE_NAMES.get(p.locale.language_code, ""),
            "url": p.get_url(request),
            "current": p.pk == page.pk,
        }
        for p in versions
    ]
