from django import template

from apps.core.money import format_inr

register = template.Library()


@register.filter
def inr(paise: int | None) -> str:
    return format_inr(paise)


@register.filter
def rupees(paise: int | None) -> str:
    """Paise → plain rupees for form fields (no symbol, no grouping)."""
    if paise is None:
        return ""
    whole, frac = divmod(int(paise), 100)
    return f"{whole}.{frac:02d}" if frac else str(whole)
