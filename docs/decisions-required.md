# Decisions required

Questions that code must **not** answer by itself. The relevant fields and workflows
are built to be configurable. Each entry is resolved by a named owner and recorded in
an ADR.

## Business / governance (from the blueprint)

| # | Decision | Default assumed in code until decided |
|---|---|---|
| B1 | Brand architecture: is `srirayaru.com` the permanent umbrella, or the first network on a generic platform brand? | Generic codebase ("MuttOS"); `PLATFORM_NAME` and `PLATFORM_BASE_DOMAIN` are configuration |
| B2 | Legal contracting party (Svarm vs a dedicated India entity or non-profit) | none in code |
| B3 | Payments: each mutt its own merchant account vs marketplace-linked accounts | per-tenant merchant (recommended); nothing implemented yet |
| B4 | Who has final authority to mark a Sri Raghavendra mutt "official/verified"? | the `platform.verify_tenants` capability (platform admins) |
| B5 | Can the Mantralayam Panchanga be used as a reference, and under what permission? | calendars will be tenant-entered/imported; nothing calculated is authoritative |
| B6 | Accounting scope: simple income/expense vs double-entry from the first paid release | simple model, designed to allow a ledger later |
| B7 | Launch languages | en, kn, ta, te, hi, ml are configured; translations not yet written |
| B8 | Free-tier sustainability (who pays messaging and payment setup) | none in code |
| B9 | WhatsApp: one central number vs mutt-owned numbers | not implemented (Phase I) |
| B10 | Data residency: India-hosted production | recommended; hosting not chosen |

## Raised during Phase A

| # | Decision | Notes |
|---|---|---|
| T1 | **Platform cross-tenant access.** Support staff and platform reporting need to read across tenants. Options: (a) a separate `muttos_platform` DB role with `BYPASSRLS`, used only by audited platform tooling; (b) a per-tenant break-glass grant, time-boxed and visible to the tenant owner. | Currently no runtime path can read across tenants. Recommend (b) for tenant data and (a) only for aggregate reporting. |
| T2 | **Initial owner transfer** after field onboarding: who may assign the first `TENANT_OWNER` when a volunteer created the record? | Phase B. Proposal: a platform admin assigns the owner after OTP and human verification, and it is audited. |
| T3 | **Suspended tenants**: is read-only staff access right, or should access be fully frozen? | Read-only (`SUSPENDED_ALLOWED`) |
| T4 | **Tradition field**: free text today. Which traditions or sampradayas should be first-class options with their own default calendars and terminology? | Needs domain input |
| T5 | **Verification evidence types** and retention period for uploaded proof documents (DPDP retention) | Phase B, needs CA/legal input |
| T6 | **SMS provider + DLT registration**; production email provider and sending domain | Email via SMTP is live (Mailpit locally). SMS disabled (`OTP_SMS_ENABLED=false`). |
| T7 | **MFA method** for privileged roles (TOTP vs WebAuthn vs WhatsApp OTP) | Step-up hook exists |

## Never decided in code (needs a CA or lawyer)

- 80G eligibility of any donation type (Form 10BD/10BE obligations)
- FCRA eligibility: foreign contributions stay **disabled by default**
- Trust or legal-entity classification of a mutt
- Payment-aggregator classification of any money flow
- Ritual rules (which sevas are allowed on which days): tenant configuration only
