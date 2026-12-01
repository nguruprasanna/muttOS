import uuid
from typing import Any

NO_ID = uuid.UUID(int=0)  # matches no row


def as_uuid(value: Any) -> uuid.UUID:
    """A UUID from untrusted input (form fields, query strings). Malformed values
    become NO_ID, so lookups find nothing instead of raising a server error."""
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return NO_ID
