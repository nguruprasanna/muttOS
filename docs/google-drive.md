# Files, storage and Google Drive

## Where files live

| What | Where | Why |
|---|---|---|
| Mutt files (Files area: documents, committees, campaigns, sevas; later receipts and WhatsApp media) | the mutt's **own Google Drive** if connected, otherwise **platform storage** | the mutt owns its records |
| Website photos and documents (Wagtail) | platform storage, served on the website; **copied** to the mutt's Drive (`Gallery/<year>`, `Website documents`) when Drive is connected | a public website must not depend on Drive availability or sharing settings |
| Verification evidence | platform **private** storage only | reviewers must always be able to open it, whatever the mutt does with Drive |

In production, platform storage is S3-compatible (`PLATFORM_STORAGE=s3`): AWS
`ap-south-1`, MinIO, Cloudflare R2 and so on. It uses two buckets:

- `S3_MEDIA_BUCKET`: public website media
- `S3_PRIVATE_BUCKET`: private files, never public. Mutt files sit under
  `tenants/<tenant-id>/` and evidence under `evidence/`.

Locally, platform storage is the disk (`private_media/`).

**A Google Drive connection is not a backup.** PostgreSQL and the platform buckets are
backed up separately (see backup-restore.md).

## The mutt's choice: our server or Google Drive

Owners and managers choose under **Files → Where new files are saved**:

- **Our server** (default): counts towards the mutt's plan (see below).
- **Google Drive**: only once Drive is connected. Uses the mutt's own Google space,
  and website photos and videos are also copied there.

Connecting Drive switches the choice to Google Drive; disconnecting switches it back to
our server. Existing files stay where they were stored.

## Plans: how much server storage a mutt gets

| Plan (default values) | ₹ / month | Server storage | Largest file | Videos |
|---|---|---|---|---|
| Community (free, default) | 0 | 2 GB | 50 MB | ✓ |
| Basic | 699 | 25 GB | 200 MB | ✓ |
| Pro | 2,499 | 100 GB | 200 MB | ✓ |

- **Editable:** platform admins change all values at `/platform/plans/` and can add
  plans. Each mutt's plan is assigned on its verification page, with an optional "paid
  until" date. Paid plans also unlock Razorpay / Cashfree for the mutt's own
  collections. Billing a mutt for its plan is still manual (decision E9).
- **No plan, or paid period ended:** the mutt uses the default plan. Nothing is ever
  deleted; new server uploads are refused once over the limit.
- **What counts:** Files-area files kept on our server, plus **all** website photos,
  documents and videos. Google Drive files never count.
- **Where it is enforced:** the Files area, Wagtail image and document uploads
  (including multi-upload), and background copies. Messages state the plan, the limit
  and what to do next.
- **Usage is shown** on the dashboard, the Files page and the platform review page.
- **Platform limit:** no single file can exceed 250 MB (`UPLOAD_HARD_LIMIT_BYTES`),
  because uploads are currently processed in memory. Streaming uploads are needed
  before allowing larger files.

## Videos

- The Files area accepts **MP4, MOV and WebM**, alongside PDF, JPG, PNG and WebP.
  Every file's real signature is checked, not just its name.
- On the website, upload an MP4 or WebM under **Documents** and add a **Video** block
  (optional cover photo).
- Videos load only when the visitor presses play (`preload="none"`), to save mobile
  data.
- If website media is served from a bucket or CDN, set `PUBLIC_MEDIA_ORIGIN` so the
  CSP allows it.

## Folder layout (in every backend)

```text
<Platform name> – <Mutt name>/        (Drive root folder; on S3/disk: tenants/<id>/)
  Mutt Documents/   Committees/   Campaigns/   Sevas/
  Gallery/2026/                    Website documents/
  Finance/2026-27/Expenses/        Finance/2026-27/Donations/      (Indian financial year)
  WhatsApp Inbox/
```

PostgreSQL holds only metadata (`documents.StoredFile`, under RLS): backend, provider
file id, folder, name, type, size, SHA-256, status, error code, source, owner object
and uploader.

## How it behaves

- **Duplicates:** the same bytes uploaded to the same folder become one file (DB
  constraint plus a service check).
- **Deleting** in the Files area moves the file to the Drive **trash**, so the mutt can
  recover it there for 30 days.
- **Drive access lost** (owner removed access in their Google account, password reset,
  and so on):
  - the account is marked *Access lost* and its tokens are wiped;
  - the dashboard asks the owner to reconnect;
  - new uploads are **refused** rather than silently stored somewhere else;
  - the failed attempt is recorded (`FAILED`, `storage_unavailable`).

  A health check every 6 hours catches this before an upload fails.
- **Drive full:** the upload is refused with a clear message (`storage_quota_exceeded`)
  and not retried.
- **Rate limits and server errors:** each request retries up to 5 times with
  exponential backoff and jitter. Background copies then retry up to 5 more times
  (30 s, doubling, capped at 1 h) and finally record `FAILED`. Nothing retries forever.
- **A folder deleted by the mutt in Drive** is recreated automatically.
- **Disconnecting** (owner, recent sign-in required):
  - the grant is revoked at Google and the tokens are wiped;
  - files already in Drive stay there;
  - new files go to platform storage.

## Security

- **Scope:** `drive.file`. The platform sees only files it created, never the rest of
  the mutt's Drive. `openid email` is requested only to show which account is
  connected.
- **OAuth:** authorization-code flow with PKCE (S256) and `access_type=offline`.
  - `state` is single use, bound to the user and mutt, and valid for 10 minutes.
  - Permission is re-checked when the flow completes.
  - The required scope and a refresh token must actually be granted.
- **Tokens:** Fernet-encrypted with `FIELD_ENCRYPTION_KEYS`, which lives outside the
  database. Ciphertexts are bound to their tenant, so a token copied into another
  mutt's row will not decrypt. Tokens are never logged or put in audit metadata (only
  the account's email domain is).
- **Who:** only owners (`integration.manage`) can connect or disconnect. Files need
  `document.view` (owners, managers, finance staff, auditors) or `document.manage`
  (owners, managers).
- **Downloads:** streamed through an authorizing view as attachments, with a `sandbox`
  CSP and `no-store`. Every store, download, move and delete is audited.

## Setting up live Google Drive (production)

1. In Google Cloud, create a project owned by the platform organisation, never a
   developer's personal account. Enable the **Google Drive API**.
2. Configure the **OAuth consent screen**:
   - set it to External and fill in the app name, support email and privacy policy URL;
   - add the scopes `.../auth/drive.file`, `openid` and `email`.

   `drive.file` is a *non-sensitive* scope, so no restricted-scope security assessment
   is needed. Google still reviews branding before the app leaves "Testing" mode.
3. Create credentials: an **OAuth client ID** of type *Web application*, with the
   authorised redirect URI `https://<your-domain>/integrations/google/oauth/callback/`.
4. Set the environment: `GOOGLE_DRIVE_MODE=live`, `GOOGLE_OAUTH_CLIENT_ID`,
   `GOOGLE_OAUTH_CLIENT_SECRET`, `GOOGLE_OAUTH_REDIRECT_URI` (exactly as registered) and
   `FIELD_ENCRYPTION_KEYS`.
5. Production refuses `GOOGLE_DRIVE_MODE=fake`, a missing client ID or secret, and a
   missing encryption key.

While the app is in "Testing" mode, only listed test users can connect, and refresh
tokens expire after 7 days.

### Rotating the encryption key

Put the new key first: `FIELD_ENCRYPTION_KEYS=new,old`. New writes use the new key and
old tokens still decrypt. Tokens re-encrypt as they refresh; drop the old key once no
row uses it.

## Local development

`GOOGLE_DRIVE_MODE=fake` (the default) simulates Google entirely on your machine:

- a consent page at `/integrations/google/fake/authorize/`;
- a Drive stored under `private_media/fake-google-drive/`.

The real client and backend code run against it. The tests use the same fake and can
inject a revoked grant, a full quota and rate limits.
