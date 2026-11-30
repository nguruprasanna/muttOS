"""Structured JSON logging with correlation identifiers.

Only identifiers are attached automatically (request_id, tenant_id, user_id, job_id).
Callers must not log personal data, complaint text, tokens or credentials.
"""

import json
import logging
from datetime import UTC, datetime

from .context import actor_id_var, job_id_var, request_id_var


class ContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        from apps.tenants.context import get_current_tenant_id

        record.request_id = request_id_var.get()
        record.job_id = job_id_var.get()
        record.user_id = actor_id_var.get()
        tenant_id = get_current_tenant_id()
        record.tenant_id = str(tenant_id) if tenant_id else ""
        return True


class JsonFormatter(logging.Formatter):
    FIELDS = ("request_id", "tenant_id", "user_id", "job_id", "event", "provider")

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        for field in self.FIELDS:
            value = getattr(record, field, "")
            if value:
                payload[field] = value
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)
