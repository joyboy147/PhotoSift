# AGENTS.md

## Project purpose

This repository contains PhotoSift, a privacy-first Windows/Linux desktop application that
helps users review large image folders. Users enrol protected people from a
reference folder, analyse a separate cleanup folder, review recommendations,
and may explicitly move selected files to the operating-system recycle bin.

The application is local-only. It must not upload images, embeddings, metadata,
or decisions, and it must not require API keys, cloud accounts, telemetry, or
external inference services.

## Current stack

- Python 3.11+
- Tkinter desktop UI
- Pillow for image decoding and previews
- OpenCV and NumPy for local face/text inference
- SQLite for local state and cached derived data
- Send2Trash for recoverable OS trash/recycle-bin operations
- `uv` and `uv.lock` for reproducible dependency management

ONNX model binaries are local runtime assets under `models/` and are ignored by
Git. Read `models/README.md` before changing model sources or versions.

## Repository layout

- `src/smart_cleanup/scanner.py`: safe recursive image discovery and hashing
- `src/smart_cleanup/faces.py`: YuNet detection and SFace embeddings
- `src/smart_cleanup/lighting.py`: low-light and backlit quality signal
- `src/smart_cleanup/content.py`: PP-OCR text-layout analysis
- `src/smart_cleanup/backends.py`: local inference backend contract and CPU backend
- `src/smart_cleanup/performance.py`: local-only timing and benchmark metrics
- `src/smart_cleanup/enrollment.py`: reference-folder face clustering
- `src/smart_cleanup/people_store.py`: protected-person decisions
- `src/smart_cleanup/cleanup.py`: cleanup recommendations
- `src/smart_cleanup/decisions.py`: persistent Keep/Review/Delete selections
- `src/smart_cleanup/deletion.py`: audited dry-run and recycle-bin safety layer
- `src/smart_cleanup/database.py`: idempotent SQLite schema
- `src/smart_cleanup/gui.py`: Tkinter application
- `src/smart_cleanup/cli.py`: command-line workflows
- `tests/`: deterministic unit and integration tests
- `docs/development.md`: current architecture and setup
- `PROJECT_PLAN.md`: historical product proposal

## Setup and common commands

Use the project environment when it exists:

```bash
UV_CACHE_DIR=/tmp/photosift-uv uv sync --locked
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/photosift doctor
.venv/bin/photosift benchmark /path/to/synthetic-or-consented-images
.venv/bin/photosift-gui
```

If `.venv` is absent, create it with `uv sync --locked`. Do not commit `.venv`.

Before committing or preparing a public push, run:

```bash
.venv/bin/python -m unittest discover -s tests -v
scripts/check_public_safety.sh
git diff --check
git status --short
```

Launching the GUI may require explicit environment approval. Automated tests
must not invoke the real recycle bin; inject a fake trash function instead.

## Non-negotiable safety invariants

1. Scanning and inference never modify source images.
2. Absence of a protected face is never sufficient reason to delete an image.
3. Uncertain classifications default to Review.
4. At least one byte-identical copy must remain when removing exact duplicates.
5. A deletion plan must be rebuilt immediately before execution.
6. Every selected file is hashed again immediately before moving it.
7. Protected-person warnings require explicit acknowledgement.
8. Real deletion uses the OS trash/recycle bin, not permanent unlinking.
9. Audit records are created before file operations begin.
10. Tests never operate on user folders, user photos, or the real recycle bin.

Do not weaken these invariants merely to improve cleanup totals or simplify UI.

## Privacy and repository hygiene

Never commit any of the following:

- Real user, family, WhatsApp, reference, or cleanup images
- Face embeddings or SQLite databases
- API keys, access tokens, passwords, credentials, `.env` files, or private keys
- Absolute user-home paths or machine-specific configuration
- Downloaded ONNX/binary models
- Logs, thumbnails, caches, virtual environments, or generated datasets

Use generated solid-colour/text fixtures in tests. When a regression requires a
realistic image, obtain explicit consent, keep it outside Git, and prefer a
minimal synthetic reproduction.

The application must remain usable without network access after dependencies
and local models are installed. Do not add analytics, crash uploads, remote OCR,
remote face recognition, or background network calls.

Run `scripts/check_public_safety.sh` before a public push. Treat a failure as a
release blocker and manually inspect any false positive before overriding it.

## Face and content-analysis rules

- Face confidence and minimum-size settings are part of the face-analysis cache
  key. Changing them intentionally invalidates cached detections.
- Users must re-enrol and reconfirm protected clusters after face configuration
  or model changes.
- Protected-person matches take priority over quotation/meme suggestions.
- Text presence alone is not a deletion signal. White document-like images,
  receipts, tickets, certificates, and uncertain text images remain Review.
- Model thresholds must be calibrated with consented or synthetic evaluation
  data. Document false positives and false negatives when changing defaults.

## Database changes

Keep schema initialization idempotent. Existing local databases may contain
earlier tables and rows. Prefer additive changes; when a non-additive change is
required, add an explicit migration and tests for upgrading an older database.

Never store original image bytes in SQLite. Derived embeddings and analysis
results remain local and must be removable with the local database.

## Coding and test expectations

- Keep platform-specific operations behind small interfaces.
- Keep inference engines injectable so tests can use deterministic fakes.
- Add regression tests for every reported misclassification or safety bug.
- Avoid broad exception swallowing around file operations.
- Provide human-readable reasons for every recommendation and safety blocker.
- Preserve CPU-only operation; GPU acceleration may be optional, never required.
- Do not add permanent deletion without a separate, explicit product decision.

## Git workflow

- Preserve unrelated user changes.
- Keep commits focused and use descriptive conventional-style subjects.
- Do not commit when tests fail.
- Do not rewrite public/shared history. History may be rewritten only before the
  first push when explicitly needed to remove sensitive metadata.
- Use a GitHub no-reply address if account attribution is desired; never put a
  private email address into public commit metadata.

