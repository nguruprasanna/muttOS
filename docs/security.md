# Security

## Implemented in Phase A

| Control | Where |
|---|---|
| Tenant isolation (scoping + RLS + tests) | `docs/tenancy.md` |
| Capability-based RBAC with independent policy test | `apps/identity/roles.py`, `tests/unit/test_rbac_policy.py` |
| No privilege escalation: non-owners can only grant roles whose capabilities ⊆ their own; last owner cannot be removed | `apps/identity/services.py` |
| Grievance access only via `GRIEVANCE_OFFICER` (owners/managers don't get it implicitly) | role policy |
| Finance entry vs approval separated | role policy |
| Suspended tenants: staff keep read-only capabilities | `SUSPENDED_ALLOWED` |
| OTP login: `secrets` 6-digit codes, HMAC-SHA256 digests only, 10 min TTL, 5 attempts per challenge (persisted even on failure), 5 requests/hour per destination, 30 s resend cooldown, 30 requests/hour per IP, constant-time compares, codes bound to destination | `apps/identity/otp.py` |
| Session fixation prevented (key rotated on login); OTP session keys cleared | `apps/identity/views.py` |
| Open-redirect protection on `next` | `_safe_next` |
| Step-up hook for sensitive actions (`recent_auth_required`, 15 min); MFA plugs in here | `apps/identity/decorators.py` |
| CSRF on all POSTs; logout is POST-only | Django + views |
| CSP (`default-src 'self'`, no inline script/style, `frame-ancestors 'none'`), `X-Frame-Options: DENY`, nosniff, Referrer-Policy, Permissions-Policy | `SecurityHeadersMiddleware`, settings |
| Prod: HSTS, SSL redirect, secure cookies, cookie domain for subdomains, CSRF trusted origins | `config/settings/prod.py` |
| Prod refuses a placeholder `SECRET_KEY` and the mock OTP provider | `config/settings/prod.py` |
| Append-only audit (model guard + DB trigger + privileges), key-based redaction of sensitive metadata | `apps/audit` |
| Admin cannot change tenant state (read-only `TenantAdmin`; memberships/audit not in admin) | `apps/*/admin.py` |
| Non-root containers (uid 10001 in prod) | `Dockerfile` |
| Dependency scan (pip-audit), secret scan (gitleaks), locked dependencies | CI, `requirements/*.txt` |
| Request-size limit (5 MB in memory) | settings |
| Wagtail admin: deny-by-default allowlist for mutt staff, chooser/explorer filtered per tenant, stock global groups removed, password login disabled | `apps/cms/admin_guard.py`, `wagtail_hooks.py`, `provisioning.py` |
| Relaxed CSP (inline script/style, same-origin framing) **only** under `/cms/`; public pages keep the strict policy | `SecurityHeadersMiddleware` |
| Verification evidence: RLS model, private storage with no public URL, extension + magic-byte + size checks, malware-scanner hook, download only via authorizing view (attachment, `sandbox` CSP, no-store), every access audited | `apps/onboarding`, `apps/core/uploads.py` |
| Platform reviewers read private onboarding data only through `review_packet`, which is audited (`verification.viewed`) | `apps/onboarding/services.py` |
| Audit of profile changes records field **names**, never values | `update_profile` |
| Geolocation permission allowed only on `/field/` pages | `SecurityHeadersMiddleware` |
| Secrets at rest: Fernet with rotatable keys outside the DB; ciphertexts bound to tenant + purpose | `apps/core/crypto.py` |
| Google OAuth: `drive.file` scope only; PKCE; single-use 10-minute state bound to user + tenant; permission re-checked on completion; scope + refresh token verified; owner-only, recent sign-in required | `apps/integrations/services.py` |
| Revoked Google access detected (on use and every 6 h), tokens wiped, uploads refused with a clear message | `mark_revoked`, `check_all_drive_connections` |
| Tenant file storage confined per tenant: local paths re-validated (no `..` escape), S3 keys under `tenants/<id>/`, Drive via the mutt's own account | `apps/documents/backends/` |
| Files area downloads: authorizing view, attachment, `sandbox` CSP, `no-store`, audited | `apps/documents/views.py` |
| Production refuses `GOOGLE_DRIVE_MODE=fake`, a missing OAuth client, or a missing encryption key | `config/settings/prod.py` |
| Logs carry identifiers only (request/tenant/user/job id) | `apps/core/logging.py` |

## Added in Release 1

- **Sign in with Google / Microsoft** (`apps/identity/social.py`): OpenID Connect
  authorization code flow with PKCE (S256), single-use `state` bound to the session
  (10 minutes) and a `nonce`. The ID token comes directly from the provider's token
  endpoint over TLS; `iss`, `aud`, `exp` and `nonce` are still checked.
- Accounts are keyed by `(provider, subject)` in `SocialIdentity`. An existing account
  is linked by email **only** when the provider vouches for the email: Google
  `email_verified`; Microsoft personal accounts (consumer tenant) or the `xms_edov`
  claim for work accounts. This blocks the "nOAuth" takeover pattern. Otherwise the
  person is told to use an email code.
- `SOCIAL_LOGIN_MODE=fake` runs a local simulated provider; production refuses it.
- **AI Studio privacy:** only public facts (name, place, public address and phone, the
  team's brief) are sent to the AI. No member, devotee, evidence or financial data.
  The AI may not invent ritual, tax, 80G/FCRA or legal claims; facts it is unsure of are
  returned as "facts to confirm" for the team.
- **Gallery uploads** (`apps/cms/media.py`):
  - Every file is checked before any is saved: real signature, 25 MB, a pixel limit
    (decompression bombs), the plan quota, and Pillow verification.
  - A whole batch is refused if one file fails.
  - Image ids from forms are always matched against the mutt's own gallery and
    collection, so another mutt's photos can't be touched.
- **YouTube:** only a validated 11-character id is stored. The public CSP allows
  `img-src https://i.ytimg.com` and `frame-src https://www.youtube-nocookie.com`, and
  nothing else external. No YouTube request is made until a visitor taps play
  (thumbnails excepted).
- AI-written text is HTML-escaped before it is stored as rich text.
- Studio previews are frameable only by the same origin (`frame-ancestors 'self'`).
  Applying a design requires the platform `USE_STUDIO` capability and is audited
  (`studio.applied`).

## Added in Phase D

- **Devotee data** (name, mobile, email, gotra, nakshatra, address) is MEDIUM and
  tenant-owned under RLS.
  - Never put into audit metadata or logs: audit records only amounts, modes and IDs.
  - Counter staff look devotees up by exact mobile number. There is no browsing list
    for the counter role.
  - Website visitors can never change a stored devotee's details.
- **Receipts:**
  - The public link `/r/<token>/` uses a random UUID token, `noindex` and
    `Cache-Control: no-store`.
  - The token→tenant lookup is a `SECURITY DEFINER` SQL function
    (`app_receipt_tenant`) that returns only the tenant ID, with `search_path` pinned,
    `EXECUTE` revoked from PUBLIC and granted to the runtime role. The receipt is then
    read under normal RLS.
- **Money:** integer paise. Capacity is protected by a row lock + CHECK constraint.
  Receipt numbers are gapless under a row lock + unique constraints.
- **Separation of duties:** recording donations (`donation.record`), cancelling them
  (`finance.approve`) and tax settings (`tax.configure`: owner + accounts approval)
  are separate capabilities.
- **Foreign contributions** are refused without a recorded FCRA basis (service check
  + database constraint).
- **Untrusted IDs** from forms are parsed with `as_uuid`, so malformed values find
  nothing rather than causing errors.
- **CSV exports:** formula cells are neutralised (`=`, `+`, `-`, `@` prefixed with
  `'`), and every export is audited.
- **Public free-seva booking** is rate-limited per IP (10 per hour).

## Added in Phase E (payments)

- **The platform never holds money.** Mutts use their own UPI QR or their own
  Razorpay/Cashfree merchant accounts (ADR 0008).
- **Proof of payment** comes only from:
  - a signed webhook (Razorpay: hex HMAC-SHA256 of the body; Cashfree: base64
    HMAC-SHA256 of timestamp + body; mock: HMAC);
  - a server-to-server API fetch;
  - a person with `payment.verify` checking the bank.

  Return URLs are never trusted (tested with a forged `?status=paid`).
- **Raw webhooks are stored before processing and are immutable.** A DB trigger
  refuses updates to raw columns and refuses deletes. Bodies over 256 KB are refused.
  Unverified bodies are kept for forensics, rate-limited per IP, and cannot reserve a
  real event id.
- **Webhook routing:** the URL carries the payment-account id. A narrow `SECURITY
  DEFINER` function `app_payment_account_tenant(uuid)` returns only the tenant id;
  everything else is read under RLS. A signed event from mutt B that names mutt A's
  order finds nothing (tested).
- **Gateway secrets:**
  - Fernet-encrypted and bound to the tenant, account and field;
  - write-only in the UI;
  - never in audit metadata, error messages or `repr`;
  - adapter error messages are trimmed to the provider's description.
- **Settings changes** need a recent sign-in (15 minutes) and are emailed to every
  owner and accounts approver. New capability `payment.configure` (owner + accounts
  approval only).
- **Separation of duties:** `payment.verify` (accounts entry/approval, manager, owner)
  confirms UPI money; refunds and resolving exceptions need `finance.approve`. Counter
  staff can do neither.
- **Database invariants:**
  - INR only;
  - positive amounts;
  - unique provider payment ids (a UTR can pay for one thing only);
  - `refunded_paise ≤ amount_paise`;
  - unique refund idempotency keys;
  - one open exception per kind and key.
- **CSP:** no gateway JavaScript. Only the pay page widens `form-action` to the hosted
  checkout domains (`rzp.io`, `*.razorpay.com`, `*.cashfree.com`).
- **Production:** the test gateway (`PAYMENTS_MOCK_ENABLED`) refuses to start in prod
  settings.
- **QR uploads** are checked by magic bytes and Pillow, limited to 2 MB, served with
  `nosniff`.

## Rules for future phases

- Authorize on **every object lookup**: fetch through the tenant-scoped manager. Never
  return an object just because its UUID exists.
- Never put names, phone numbers, emails, complaint text, bank details, tokens or
  payment credentials in logs, metrics labels or `safe_metadata`.
- Complaints: record *access* events but never the body.
- Webhooks: verify the signature, store the raw event before processing, keep a unique
  provider event id, and process idempotently.
- OAuth: validate `state`, use minimum scopes, encrypt refresh tokens at rest.
- Uploads: MIME/type validation, size limits and a malware-scan interface, before Drive
  or S3.

## Data classification

- **HIGH**: complaints, bank details, OAuth credentials, payment credentials, FCRA
  documents.
- **MEDIUM**: devotee phone and address, donation history, worker records.
- **PUBLIC**: published events, public committee information, blog posts, the seva
  catalogue.

## Known gaps (tracked)

- MFA is not implemented yet. The step-up hook exists. Privileged users should get TOTP
  or WebAuthn before the paid launch.
- Email sign-in codes go over SMTP (see `docs/email.md`). SMS is disabled until DLT
  registration and a provider exist; production refuses `OTP_SMS_ENABLED=true`.
- `REMOTE_ADDR` is used for IP rate limits, so the proxy must set it correctly. Behind
  a CDN, configure trusted-proxy handling first.
- The malware scanner is a no-op (`MALWARE_SCANNER=noop`). A ClamAV sidecar should be
  deployed before production uploads are accepted.
- Wagtail public media (`/media/`) and documents (`/documents/`) are public by design.
  Never upload private material there; verification evidence has its own private flow.
- Uploads to the Files area accept PDF/JPG/PNG only, until Office formats get proper
  content validation.
- Platform-level audit events (`tenant_id IS NULL`, e.g. logins) are unreadable by the
  runtime role. A platform audit viewer needs the platform DB role (decision T1).

## Added in Phase F (halls and rooms)

- **Double booking is refused by the database**, not only by application code. An
  exclusion constraint applies to every occupying reservation. It is tested with 24
  parallel connections as the restricted runtime role, and with a raw insert that
  bypasses the service.
- **Privacy on the public calendar:** free and booked times are shown, never who
  booked or why.
- **Money out needs accounts approval** (`finance.approve`): cancellation refunds,
  deposit returns and confirming a late payment. Counter staff can book and take
  money but cannot cancel or refund. Each refund uses a fixed idempotency key per
  booking, so a double click cannot pay twice.
- **RLS** covers the five new tables (`reservations_*`). Another mutt's resource
  cannot be booked: the service refuses it, and RLS hides the rows.
- **Public booking** is rate-limited per IP (10 an hour), like seva booking.

