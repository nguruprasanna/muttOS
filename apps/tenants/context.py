"""Tenant and user context for the current request or job.

``tenant_context`` is the ONLY supported way to act on tenant-owned data. It:

1. opens (or nests inside) a database transaction;
2. sets the Python context used by application-layer scoping (TenantScopedManager);
3. sets the transaction-local PostgreSQL setting ``app.current_tenant`` used by
   Row-Level Security policies.

Because the PostgreSQL setting is transaction-local (``set_config(..., true)``) it can
never leak to another request through a pooled/persistent connection.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from typing import TYPE_CHECKING

from django.db import DatabaseError, connection, transaction

if TYPE_CHECKING:
    from .models import Tenant

_tenant_var: ContextVar[Tenant | None] = ContextVar("current_tenant", default=None)
_user_var: ContextVar[uuid.UUID | None] = ContextVar("current_user_id", default=None)


class TenantContextError(RuntimeError):
    pass


class TenantContextMissing(TenantContextError):
    """Raised when tenant-owned data is accessed without an active tenant context."""


class CrossTenantWriteError(TenantContextError):
    """Raised when code tries to write a row belonging to a different tenant."""


def get_current_tenant() -> Tenant | None:
    return _tenant_var.get()


def get_current_tenant_id() -> uuid.UUID | None:
    tenant = _tenant_var.get()
    return tenant.pk if tenant is not None else None


def require_current_tenant() -> Tenant:
    tenant = _tenant_var.get()
    if tenant is None:
        raise TenantContextMissing(
            "No tenant context is active. Wrap tenant data access in tenant_context()."
        )
    return tenant


def _set_db_setting(name: str, value: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT set_config(%s, %s, true)", [name, value])


def _restore_db_setting(name: str, value: str) -> None:
    # If the transaction is already broken, its rollback discards the setting anyway.
    with suppress(DatabaseError):
        _set_db_setting(name, value)


@contextmanager
def tenant_context(tenant: Tenant) -> Iterator[Tenant]:
    if tenant is None or tenant.pk is None:
        raise TenantContextError("tenant_context requires a saved Tenant")
    current = _tenant_var.get()
    if current is not None and current.pk != tenant.pk:
        raise TenantContextError(
            "Nested tenant contexts for different tenants are not allowed; "
            "finish one tenant's work before starting another's."
        )
    with transaction.atomic():
        token = _tenant_var.set(tenant)
        _set_db_setting("app.current_tenant", str(tenant.pk))
        try:
            yield tenant
        finally:
            _tenant_var.reset(token)
            _restore_db_setting("app.current_tenant", str(current.pk) if current else "")


def get_current_user_id() -> uuid.UUID | None:
    return _user_var.get()


@contextmanager
def user_context(user_id: uuid.UUID | None) -> Iterator[None]:
    """Expose the acting user to RLS (``app.current_user``), e.g. so a user can list
    their own memberships across tenants without any tenant context."""
    previous = _user_var.get()
    with transaction.atomic():
        token = _user_var.set(user_id)
        _set_db_setting("app.current_user", str(user_id) if user_id else "")
        try:
            yield
        finally:
            _user_var.reset(token)
            _restore_db_setting("app.current_user", str(previous) if previous else "")
