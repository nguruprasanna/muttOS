# ADR 0005: Tenant-owned storage behind one StorageBackend contract

- Status: accepted
- Date: 2026-11-30

## Context

Free-tier mutts should keep their records in their own Google Drive. Paid mutts and
mutts without Google need platform storage. The public website needs fast,
always-available media. Verification evidence must stay reachable by platform
reviewers.

## Decision

- **One contract.** `put / get / delete / move / metadata / health_check` is implemented
  by Local, S3-compatible and Google Drive backends. A shared contract test suite runs
  against all three (Drive via a fake Google transport).
- **Choice per new file:**
  - Drive if connected;
  - refuse if Drive access was lost (never silently relocate a mutt's files);
  - otherwise platform storage.

  Existing files are always read from the backend they were stored in.
- **Website media stays on platform storage**, with background **copies** to the mutt's
  Drive. Verification evidence stays on private platform storage.
- **Drive integration:**
  - `drive.file` scope and OAuth with PKCE;
  - encrypted, tenant-bound tokens;
  - plain `httpx` client (no Google SDK), with bounded retries and typed errors.
- **Metadata in PostgreSQL** (`StoredFile`, RLS); bytes in the backend.
- **django-storages S3** for Django-managed files (Wagtail media, evidence) when
  `PLATFORM_STORAGE=s3`.

## Consequences

- New file-producing modules (receipts, OCR, WhatsApp media) call
  `documents.services.store_file`. They never talk to a provider directly.
- If a mutt revokes Drive access, its Drive-stored files can't be read until the owner
  reconnects. This is surfaced on the dashboard and by the 6-hourly health check.
- A Drive upload and its DB write cannot be one atomic transaction. A failure after the
  upload can leave an orphan file in the mutt's Drive; the reverse is recorded as
  `FAILED`. This is acceptable: nothing is lost, at worst a duplicate copy exists.
