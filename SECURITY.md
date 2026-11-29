# Security and privacy

## Data handling

Smart Image Cleanup is designed for local processing. Images, face embeddings,
text-layout results, metadata, decisions, and audit records remain on the user's
computer. The application does not require an API key or cloud service.

Local analysis state is stored in the user-selected SQLite database. Deleting
that database removes the application's cached embeddings and decisions; it
does not delete source images.

## Safe testing

Test with disposable copies. Never test recycle-bin behavior using the only copy
of an important image. Automated tests use generated images and injected fake
trash handlers.

## Reporting a vulnerability

Do not include private photos, face embeddings, tokens, database files, or other
sensitive data in a public issue. Provide minimal reproduction steps using
synthetic files. Until a private reporting channel is configured, describe the
issue without sensitive attachments and request a private contact method.

## Public-repository checks

Before publishing, run:

```bash
scripts/check_public_safety.sh
```

This is a defensive check, not a guarantee. Review the staged diff and commit
metadata manually before every public push.

