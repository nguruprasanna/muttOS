# Phase C: Storage and Google Drive (report)

- Date: 2026-11-30
- Branch: `phase-c-storage`
- Result: **all gates pass. Stopped before Phase D.**

## Scope delivered

| Area | Delivered |
|---|---|
| Storage contract | `StorageBackend` (put/get/delete/move/metadata/health_check) with typed errors: unavailable, quota, temporary, not found |
| Backends | `LocalStorageBackend` (per-tenant directory, path-escape proof), `S3CompatibleStorageBackend` (boto3, per-tenant prefix, error mapping), `GoogleDriveStorageBackend` (mutt's own Drive, folder cache with self-healing, multipart + resumable uploads, trash on delete) |
| Google OAuth | Authorization code + PKCE, offline access, `drive.file` scope. Single-use state bound to user and tenant, 10-minute expiry. Owner-only with recent sign-in. Disconnect revokes at Google |
| Secrets | Fernet field encryption with rotatable keys; ciphertexts bound to tenant and purpose |
| Resilience | Bounded exponential backoff with jitter. Revoked grant → *Access lost*, tokens wiped, uploads refused, dashboard warning, 6-hourly health check. Quota full → clear error, no retry. Folders recreated if the mutt deletes them |
| Metadata | `StoredFile` (RLS) with status, error code and attempts; duplicate uploads collapse to one file (DB constraint) |
| Files area | `/{slug}/manage/files/`: upload, list, download, move, delete. `document.view` / `document.manage` capabilities |
| Website media | Wagtail photos and documents copied to the mutt's Drive (`Gallery/<year>`, `Website documents`) by a Celery task with bounded retries and a final FAILED state |
| Platform storage | `PLATFORM_STORAGE=s3` (django-storages) for website media and private evidence, through a delegating private storage resolved per call |
| Dev/test | Fake Google (httpx transport, file-backed, fault injection) plus a simulated consent page. Contract tests against all three backends |
| Docs | `google-drive.md` (incl. Google Cloud setup), ADR 0005, security/testing/backup/decisions updates |

## Gate results

```text
ruff / format / mypy   clean (154 files; 109 source files type-checked)
check-migrations       No changes detected
make test              458 passed, coverage 90 %
make test-e2e          4 passed (incl. connect Drive → consent → upload → download, no CSP violations)
pip-audit              No known vulnerabilities (base, dev, e2e)
restore-test           6 RLS tables, 7 policies, trigger, functions; 74 tables match – PASSED
prod image             uid 10001; refuses to start without FIELD_ENCRYPTION_KEYS
live stack             pages healthy, worker registered mirror + health-check tasks, 0 errors
```

Blueprint gates closed in this phase:

- **#8**, OAuth state attack rejected. Covers missing, wrong, replayed and expired
  state, a different user, and a stolen code without the PKCE verifier.
- **#9**, revoked Google token fails gracefully. Also covers a full quota, rate-limit
  backoff, duplicate uploads and folders deleted in Drive.

## Defects found and fixed during the phase

1. **Writes outside tenant context.** The Drive backend updated the connection record
   (folder cache, refreshed tokens) without a tenant context. The fail-closed
   `TenantOwnedModel` guard raised on it immediately. All such writes now go through
   `save_in_own_tenant()`.
2. **Deleted Drive folders.** If a mutt deleted our folder in Drive, uploads failed
   with "not found", because only folder lookup self-healed, not the upload. The
   upload now rebuilds the folders and retries once.
3. **Retry exhaustion.** When retries run out, Celery re-raises the original error,
   not `MaxRetriesExceededError`, so the background copy would have ended as an
   unhandled exception. The task now checks its retry budget explicitly and ends with
   a clean `failed` result.
4. **Evidence storage choice.** A FileField's storage callable is evaluated once at
   import, so private evidence could ignore the S3 setting depending on load order. It
   now uses a delegating storage resolved per call, and the S3 test proves evidence
   lands in the private bucket.

## Not in Phase C

- Phase D: sevas, the religious calendar, donations and campaigns. Receipts will use
  `store_file` (Finance folders).
- Later: Shared Drives (T12), Office-format uploads, a ClamAV scanner (T8), choosing
  the production storage provider (T13).

## Decisions

New: T11 (Google Cloud project ownership and verification), T12 (which Google account
a mutt should use; Shared Drives), T13 (storage provider and region). See
[decisions-required.md](../decisions-required.md).
