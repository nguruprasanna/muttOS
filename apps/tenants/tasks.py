"""Helpers for background jobs that act on tenant data.

Jobs must receive the tenant id explicitly (never infer it) and establish the same
tenant context a web request would, so RLS applies identically.

    @shared_task(bind=True, ...)
    @tenant_job
    def send_receipt(self, tenant_id: str, receipt_id: str) -> None: ...
"""

import uuid
from collections.abc import Callable
from functools import wraps
from typing import Any

from apps.core.context import job_id_var, source_var

from .context import tenant_context
from .models import Tenant


def tenant_job[F: Callable[..., Any]](func: F) -> F:
    @wraps(func)
    def wrapper(*args: Any, tenant_id: str, **kwargs: Any) -> Any:
        tenant = Tenant.objects.get(pk=uuid.UUID(str(tenant_id)))
        job_token = job_id_var.set(uuid.uuid4().hex)
        source_token = source_var.set("SYSTEM")
        try:
            with tenant_context(tenant):
                return func(*args, tenant=tenant, **kwargs)
        finally:
            job_id_var.reset(job_token)
            source_var.reset(source_token)

    return wrapper  # type: ignore[return-value]
