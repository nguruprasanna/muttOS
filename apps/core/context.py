"""Per-request / per-job correlation context.

These values feed structured logs and audit events. They are deliberately limited to
identifiers; never place names, phone numbers or other personal data here.
"""

from contextvars import ContextVar

request_id_var: ContextVar[str] = ContextVar("request_id", default="")
job_id_var: ContextVar[str] = ContextVar("job_id", default="")
actor_id_var: ContextVar[str] = ContextVar("actor_id", default="")
# One of apps.audit.models.AuditSource values.
source_var: ContextVar[str] = ContextVar("source", default="SYSTEM")
