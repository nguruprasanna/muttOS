# ADR 0003: Capability-based RBAC and OTP-first login

- Status: accepted
- Date: 2026-11-30

## Decision

1. **Roles map to capabilities and code checks capabilities.** `ROLE_CAPABILITIES` in
   `apps/identity/roles.py` is the single policy. Views never compare role names. An
   independently written expectation matrix in `tests/unit/test_rbac_policy.py` must be
   changed deliberately alongside it.
2. **Tenant roles come only from `TenantMembership`.** A user may hold several roles in
   several tenants. Platform roles (`PLATFORM_ADMIN`, `FIELD_VOLUNTEER`) are separate
   and grant no tenant data access.
3. **No escalation.** Owners may grant any role. Everyone else may only grant roles whose
   capabilities are a subset of their own. A mutt always keeps at least one owner.
4. **Login is by OTP** to a mobile number or email: no passwords for mutt staff, who are
   often low-digital-literacy users. Delivery providers sit behind `OTPProvider`.
   Production refuses the mock provider.
5. **Sensitive actions require recent authentication** (`recent_auth_required`), which
   is the extension point for MFA.

## Consequences

- Adding a module means adding capabilities and assigning them in two places (policy
  and test).
- `FIELD_VOLUNTEER` is modelled as a platform role, because volunteers onboard mutts
  that don't exist yet. Tenant-level volunteers are handled by the Volunteers module,
  not by login roles.
