# Backup and restore

A Google Drive connection is **not** a database backup. PostgreSQL and document storage
are backed up independently.

## Local / fallback

```bash
make backup         # pg_dump (custom format) → backups/muttos-<UTC>.dump + .sha256
                    # set BACKUP_GPG_RECIPIENT to encrypt at rest
make restore-test   # restore newest dump into a scratch DB, then compare against live:
                    #  - row counts of every table
                    #  - RLS-enabled tables, policies, audit trigger, tenant functions
```

`restore-test` exits non-zero on any mismatch. A backup only counts once a restore of
it has been verified.

## Production policy (to implement with the hosting choice, Phase J)

- Managed PostgreSQL with continuous WAL archiving / PITR, plus a daily encrypted
  logical dump
- Retention: 30 daily and 12 monthly copies
- Quarterly restore drill, using `restore-test` logic against a production-sized copy
- Tenant-level logical export (planned with the reporting/export work)
- Storage metadata lives in PostgreSQL (`StoredFile`). Object-storage buckets (media,
  private) are versioned and backed up separately. Files in a mutt's Google Drive belong
  to the mutt and are outside platform backups.
- `FIELD_ENCRYPTION_KEYS` is required to use the OAuth tokens in a restored database.
  Keep it in the secret manager. Losing it means mutts must reconnect Drive; no files
  are lost.
- Secrets are recovered from the secret manager, never from backups.
