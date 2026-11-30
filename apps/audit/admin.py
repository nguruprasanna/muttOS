# AuditEvent is deliberately not registered in the Django admin: it is protected by RLS
# and must be read through tenant-scoped views (capability audit.view) or, for platform
# events, by operators with direct database access. See docs/security.md.
