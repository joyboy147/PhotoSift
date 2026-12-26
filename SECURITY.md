# Security and privacy

## Data handling

PhotoSift is designed for local processing. Images, face embeddings,
text-layout results, metadata, decisions, and audit records remain on the user's
computer. The application does not require an API key or cloud service.

Local analysis state is stored in a SQLite database. The desktop app shows its
path under **Settings → Show advanced settings**. Deleting
that database removes the application's cached embeddings and decisions; it
does not delete source images.

## Safe testing

Test with disposable copies. Never test recycle-bin behavior using the only copy
of an important image. Automated tests use generated images and injected fake
trash handlers.

## Reporting a vulnerability

Use [GitHub private vulnerability reporting](https://github.com/joyboy147/PhotoSift/security/advisories/new).
Provide a minimal reproduction with synthetic files. Keep private photos, face
embeddings, credentials, and database files out of reports.

## Public-repository checks

Before publishing, run:

```bash
scripts/check_public_safety.sh
```

This is a defensive check, not a guarantee. Review the staged diff and commit
metadata manually before every public push.

