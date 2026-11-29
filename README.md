# PhotoSift

A privacy-first Windows/Linux desktop application that locally detects protected
faces, exact duplicates, memes, and quotation images. PhotoSift helps users
review large image folders, override every recommendation, segregate files into
review buckets, and move explicitly confirmed files to the recycle bin.

The complete product and technical plan is in [PROJECT_PLAN.md](PROJECT_PLAN.md).

## Current capabilities

- Recursive scanning of JPEG, PNG, and WebP files
- Image validation and metadata extraction
- SHA-256 exact-duplicate detection
- SQLite result persistence
- Text or JSON scan summaries
- CPU-first face-analysis configuration and hardware diagnostics
- CPU-only quotation/meme text-layout analysis
- Manual Keep, Review, and Delete decisions that override recommendations
- Copy or move segregation into `safe`, `review`, and `delete` subfolders
- Audited, explicitly confirmed deletion through the operating-system recycle bin

All analysis stays on the computer. PhotoSift does not require API keys, cloud
accounts, telemetry, or remote inference services.

## Install

Python 3.11+ and `uv` are required. From the repository root:

```bash
UV_CACHE_DIR=/tmp/smart-cleanup-uv uv sync --locked
```

Face and text model binaries are local runtime assets and are intentionally not
stored in Git. See `models/README.md` for the expected files and sources.

## Run from the repository

```bash
PYTHONPATH=src python3 -m smart_cleanup scan /path/to/cleanup/folder
```

Use a custom database or JSON output:

```bash
PYTHONPATH=src python3 -m smart_cleanup scan /path/to/folder \
  --database /path/to/results.sqlite3 --json
```

Inspect the runtime configuration:

```bash
PYTHONPATH=src python3 -m smart_cleanup doctor
```

Enrol an optional reference folder and create anonymous face clusters:

```bash
.venv/bin/smart-cleanup enroll /path/to/reference/folder \
  --database smart_cleanup.sqlite3
```

Run the same command again to reuse cached face results for unchanged image
content. Add `--json` to inspect cluster members and representative image paths.
The default similarity threshold is intentionally conservative and can be
adjusted with `--similarity-threshold` during evaluation.

List clusters from the latest enrolment:

```bash
.venv/bin/smart-cleanup clusters list --database smart_cleanup.sqlite3
```

Protect one cluster, or merge several clusters representing the same person by
protecting them together:

```bash
.venv/bin/smart-cleanup clusters protect person-001 \
  --label "Family member" --database smart_cleanup.sqlite3

.venv/bin/smart-cleanup clusters protect person-002 person-006 \
  --label "Same person at different ages" --database smart_cleanup.sqlite3
```

Ignore a cluster that does not represent someone to protect:

```bash
.venv/bin/smart-cleanup clusters ignore person-004 \
  --database smart_cleanup.sqlite3
```

Analyse a cleanup folder against the confirmed protected people:

```bash
.venv/bin/smart-cleanup cleanup /path/to/cleanup/folder \
  --database smart_cleanup.sqlite3
```

This command only writes recommendations to SQLite. It does not move or delete
files. Confident protected-person matches are marked Important, uncertain or
absent matches remain Review, and redundant exact copies can be Suggested for
deletion while one copy is always retained. Use `--json` for per-file reasons.

## Desktop interface

Launch the Windows/Linux interface from the project environment:

```bash
.venv/bin/smart-cleanup-gui
```

The interface supports reference-folder enrolment, representative previews,
multi-select Protect/Merge and Ignore actions, cleanup-folder analysis, category
filters, recommendation reasons, selected-image previews, exact-duplicate
comparison, and persistent Keep/Review/Delete selections.

After reviewing decisions, **Segregate into folders** can either copy or move
analysed images into `safe`, `review`, and `delete` subfolders. Copy is the
recommended default. Existing folders are reused, existing files are never
overwritten, and the `delete` folder is only a review bucket—it does not delete
anything. Explicit user decisions override the recommendation; without an
override, Important maps to `safe`, uncertain images map to `review`, and
deletion suggestions map to `delete`.

Preview a deletion safety audit from the command line:

```bash
.venv/bin/smart-cleanup deletion-plan /path/to/cleanup/folder \
  --database smart_cleanup.sqlite3
```

The GUI's **Preview deletion plan** action shows the same audit. It verifies
current content hashes, blocks plans that select every identical copy, warns for
protected-person and manual Review selections, and records the dry run in
SQLite. If the plan passes, the GUI can move the selected files to the operating
system recycle bin only after rebuilding the audit, requiring separate warning
acknowledgement, and requiring an exact typed file-count phrase. File hashes are
checked again immediately before each move, and every outcome is audited.

Face detection uses a balanced confidence threshold, rejects tiny detections,
and removes overlapping duplicate boxes. Confidence and minimum face size are
adjustable in the GUI and CLI; changing either requires re-enrolment. Cleanup analysis also uses a local
PP-OCR text detector: high-confidence coloured text graphics without a protected
person can be Suggested for deletion, while white document-like images remain
Review. These are still recommendations requiring user confirmation.

Face recognition uses a lightweight detector plus an embedding model. A GPU is
not required. Model binaries are kept outside Git and their paths are supplied
through the application configuration. Face embeddings and matches are cached
so unchanged files do not require repeated inference.

## Run tests

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

