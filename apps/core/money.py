"""Money is stored as integer paise. These helpers convert at the edges only."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

MAX_PAISE = 10_000_000_000_00  # ₹10 crore: a sanity limit for one entry


def rupees_to_paise(value: object, *, allow_zero: bool = False) -> int:
    """'1,250.50' / Decimal / int rupees → 125050 paise."""
    text = str(value if value is not None else "").replace(",", "").replace("₹", "").strip()
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise ValidationError(_("Enter an amount in rupees, for example 501.")) from exc
    if amount != amount.quantize(Decimal("0.01")):
        raise ValidationError(_("Use at most two digits after the decimal point."))
    paise = int((amount * 100).to_integral_value(rounding=ROUND_HALF_UP))
    if paise < 0 or (paise == 0 and not allow_zero):
        raise ValidationError(_("The amount must be more than zero."))
    if paise > MAX_PAISE:
        raise ValidationError(_("This amount is too large for one entry."))
    return paise


def group_indian(whole: int) -> str:
    """1234567 → '12,34,567' (Indian digit grouping)."""
    s = str(whole)
    if len(s) <= 3:
        return s
    head, tail = s[:-3], s[-3:]
    parts: list[str] = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts) + "," + tail


def format_inr(paise: int | None, *, symbol: str = "₹") -> str:
    if paise is None:
        return ""
    sign = "-" if paise < 0 else ""
    paise = abs(int(paise))
    whole, frac = divmod(paise, 100)
    text = group_indian(whole)
    if frac:
        text += f".{frac:02d}"
    return f"{sign}{symbol}{text}"
