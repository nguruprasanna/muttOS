"""The single entry point for writing audit events."""

import re
from typing import Any

from django.db import models

from apps.core.context import actor_id_var, request_id_var, source_var
from apps.tenants.context import get_current_tenant, tenant_context
from apps.tenants.models import Tenant

from .models import ActorType, AuditEvent, AuditSource

_SENSITIVE_KEY = re.compile(
    # Substrings that are always sensitive...
    r"(password|passwd|secret|token|credential|authorization|cookie|complaint|grievance|"
    r"aadhaar|account_number|ifsc|content|message|description|"
    # ...and short words only as whole snake_case tokens (so 'panchanga' is fine).
    r"(?:^|_)(?:pan|pin|otp|code|key|body|text)(?:$|_))",
    re.IGNORECASE,
)
REDACTED = "[REDACTED]"
_MAX_STRING = 300
_MAX_ITEMS = 50
_MAX_DEPTH = 4


def sanitize(value: Any, depth: int = 0) -> Any:
    """Redact sensitive keys and bound size. Defensive only: callers must still choose
    what to log carefully."""
    if depth > _MAX_DEPTH:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for i, (k, v) in enumerate(value.items()):
            if i >= _MAX_ITEMS:
                out["_truncated"] = True
                break
            key = str(k)[:64]
            out[key] = REDACTED if _SENSITIVE_KEY.search(key) else sanitize(v, depth + 1)
        return out
    if isinstance(value, list | tuple | set):
        return [sanitize(v, depth + 1) for v in list(value)[:_MAX_ITEMS]]
    if isinstance(value, str) and len(value) > _MAX_STRING:
        return value[:_MAX_STRING] + "…"
    if value is None or isinstance(value, bool | int | float | str):
        return value
    return str(value)[:_MAX_STRING]


def record(
    action: str,
    *,
    obj: models.Model | None = None,
    tenant: Tenant | None = None,
    actor: Any = None,
    source: str | None = None,
    metadata: dict[str, Any] | None = None,
    object_type: str = "",
    object_id: str = "",
) -> AuditEvent:
    """Write an audit event in the caller's transaction.

    Tenant defaults to the active tenant context. Passing a tenant different from the
    active context is refused (it would also be rejected by RLS).
    """
    current = get_current_tenant()
    if tenant is None:
        tenant = current

    if actor is not None and getattr(actor, "is_authenticated", False):
        actor_type, actor_id = ActorType.USER, str(actor.pk)
    elif actor_id_var.get():
        actor_type, actor_id = ActorType.USER, actor_id_var.get()
    elif source_var.get() in (AuditSource.WEB, AuditSource.API):
        actor_type, actor_id = ActorType.ANONYMOUS, ""
    else:
        actor_type, actor_id = ActorType.SYSTEM, ""

    if obj is not None:
        object_type = object_type or obj._meta.label_lower
        object_id = object_id or str(obj.pk)

    event = AuditEvent(
        tenant_id=tenant.pk if tenant else None,
        actor_type=actor_type,
        actor_id=actor_id,
        request_id=request_id_var.get(),
        source=source or source_var.get() or AuditSource.SYSTEM,
        action=action,
        object_type=object_type,
        object_id=object_id,
        safe_metadata=sanitize(metadata or {}),
    )
    if tenant is not None and (current is None or current.pk != tenant.pk):
        with tenant_context(tenant):  # raises if a *different* tenant is active
            event.save()
    else:
        event.save()
    return event
