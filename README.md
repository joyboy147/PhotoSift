<div align="center">
  <img src="assets/photosift-icon.png" alt="PhotoSift logo" width="112">

  # PhotoSift

  **A private, local-first desktop assistant for reviewing and cleaning large photo folders.**

  [![Build PhotoSift release](https://github.com/joyboy147/PhotoSift/actions/workflows/release.yml/badge.svg)](https://github.com/joyboy147/PhotoSift/actions/workflows/release.yml)
  [![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
  [![License: MIT](https://img.shields.io/badge/License-MIT-black.svg)](LICENSE)
  [![Windows and Linux](https://img.shields.io/badge/Desktop-Windows%20%7C%20Linux-5c6370)](#installation)

  [Download](https://github.com/joyboy147/PhotoSift/releases) · [Quick start](#quick-start) · [How it works](#how-it-works) · [Contribute](#contributing)
</div>

---

PhotoSift helps you sort mixed image folders—family photos, screenshots,
documents, memes, quotes, duplicates, and uncertain images—without uploading
anything. It detects people you choose to protect, explains every
classification, and leaves the final decision to you.

> [!IMPORTANT]
> PhotoSift is a review assistant, not an automatic deletion tool. Uncertain
> images default to **Review**, and deletion requires explicit confirmation.

## Why PhotoSift?

- **Private by design** — photos, face embeddings, metadata, and decisions stay
  on your computer. There are no accounts, API keys, telemetry, or cloud models.
- **You stay in control** — every classification can be changed to Important,
  Review, or Delete.
- **Safety before cleanup totals** — exact duplicates retain at least one copy,
  file hashes are rechecked, and deletion uses the operating-system recycle bin.
- **Runs on ordinary computers** — the normal release uses CPU inference and is
  the recommended, fully supported choice. CUDA acceleration is optional.
- **Useful beyond WhatsApp** — select any folder containing JPEG, PNG, or WebP
  images, including nested folders.

## The workflow

### 1. Choose people to protect

Select a **Reference folder**, find the people in it, and confirm which detected
people PhotoSift should protect. Merge groups only when they show the same
person; ignoring a group never deletes its photos.

![People protection interface](docs/screenshots/people.png)

### 2. Review classifications

Add one or more cleanup folders to the queue, inspect the reason behind each
classification, and override it when needed. Protected-person matches take priority over meme or
quotation classifications. A separate visual type—Photo-like, Document-like,
Forwarded graphic, or Uncertain—helps you filter a large result set and apply a
decision to the visible group with `Ctrl+A`.

Queue entries can be reordered, removed, or explicitly skipped. Completed
folders are marked `Done`; PhotoSift never assumes a folder is unchanged, while
cached analysis avoids repeating expensive inference on unchanged images.

![Photo review interface](docs/screenshots/review.png)

### 3. Organize safely

Copy or move reviewed files into `safe`, `review`, and `delete` folders inside
the source structure or in a completely separate destination. You can
optionally create Photo-like, Document-like, Forwarded graphics, and Uncertain
subfolders inside each decision folder. Alternatively, run a fresh deletion
safety audit before sending explicitly selected files to the recycle bin. Copy
mode is recommended for the first run.

For a hands-off first pass, explicitly enable automatic organization and choose
a destination before analysis. PhotoSift copies classifications only after the
complete folder queue finishes; originals remain untouched and `delete` is
still a review folder, not permanent deletion.

![Photo organization interface](docs/screenshots/organize.png)

> The screenshots use synthetic example rows and contain no user photos or
> machine-specific paths.

## Features

| Area | What PhotoSift does |
| --- | --- |
| People | Detects faces with YuNet and compares protected people using SFace |
| Content | Separates photo-like, document-like, forwarded-text, and uncertain layouts with local PP-OCR |
| Duplicates | Finds byte-identical images using SHA-256 and retains one copy |
| Review | Shows the classification, user decision, preview, and human-readable reason |
| Organization | Copies or moves files into per-folder, root-level, or separate-destination review buckets |
| Deletion | Rebuilds an audit, rechecks hashes, and uses the OS recycle bin |
| Persistence | Stores local derived data and decisions in SQLite, never image bytes |
| Interface | Provides themes, keyboard shortcuts, responsive progress, ETA, and safe cancellation |
| Performance | Offers Automatic, CPU, and GPU modes with honest capability checks and safe fallback |
| CLI | Supports scanning, enrollment, cleanup, diagnostics, and deletion-plan previews |

## Installation

### Option A: Download a desktop build

Open [GitHub Releases](https://github.com/joyboy147/PhotoSift/releases), download
the archive for your operating system, extract it, and run `PhotoSift` or
`PhotoSift.exe`.

Release archives contain the local models and their third-party licence notices.
Because early builds may be unsigned, Windows or Linux may ask you to confirm
that you trust the downloaded application.

### Option B: Run from source

You need:

- Python 3.11 or newer
- [`uv`](https://docs.astral.sh/uv/getting-started/installation/)
- `python3-tk` on Ubuntu/Debian if Tkinter is not already installed

```bash
git clone https://github.com/joyboy147/PhotoSift.git
cd PhotoSift
uv sync --locked
uv run python scripts/download_models.py
```

The model downloader obtains the official OpenCV Zoo files and refuses to
install them unless their SHA-256 checksums match the reviewed values. Models
are deliberately excluded from Git history. See [models/README.md](models/README.md)
for filenames, sources, checksums, and manual installation instructions.

On Ubuntu/Debian, install Tkinter if it is missing:

```bash
sudo apt install python3-tk
```

Verify the environment:

```bash
uv run photosift doctor
```

## Quick start

Launch the desktop interface:

```bash
uv run photosift-gui
```

Then follow the three tabs:

1. **People:** select **Choose folder...** beside Reference folder, choose it in
   your operating system's folder picker, select **Find people**, and protect
   the detected people you care about.
2. **Review:** use **Add folder...** to build a cleanup queue, select
   **Analyze photos**, and verify or override the classifications.
3. **Organize:** copy into review buckets first, or inspect a deletion plan when
   you are ready.

Folder locations are displayed as read-only, copyable paths; users never need
to type an address. **Open folder** launches the system file manager so the
selection can be checked before analysis. All access remains local—choosing a
folder does not upload it.

During analysis and folder organization, PhotoSift shows the current stage,
completed files and bytes, processing speed, an approximate remaining time, and
per-operation outcomes. Long operations can be paused, resumed, or cancelled
safely between files.

### Text and document handling

Visual type and cleanup classification answer different questions. A certificate
can be `Document-like` and Important; a receipt can be `Document-like` and
Review; a meme can be a `Forwarded graphic` and a Deletion classification. PhotoSift
does not claim to know whether the meaning of a newspaper article is personally
valuable.

- **Photo-like:** no detected text or only minor text such as a timestamp,
  watermark, place label, or sign.
- **Document-like:** dense structured text on a page, slide, board, receipt,
  form, note, or certificate layout. These default to Review unless a stronger
  protection rule applies.
- **Forwarded graphic:** high-confidence prominent text typical of memes,
  quotations, greetings, or promotional graphics. These may be Delete
  classified as Deletion when no protected person or safety override applies.
- **Uncertain:** incomplete analysis or borderline text evidence. These default
  to Review.

Use the Visual type filter to inspect representative samples, then use `Ctrl+A`
to make a bulk decision for the currently visible group. Delete remains a
reviewable classification; PhotoSift never deletes a whole visual type automatically.
See [Text and document classification](docs/content-classification.md) for the
trade-offs and safety rules.

### CPU and optional GPU modes

> [!NOTE]
> **CUDA is not required to use PhotoSift.** The normal Windows and Linux
> downloads run on the CPU and are suitable for most photo libraries. CUDA is
> an optional advanced setup for NVIDIA users who process unusually large
> collections; it is not bundled with the release and may require several
> gigabytes of developer dependencies while it is being built.

Open **Settings → Performance** to choose:

- **Automatic:** uses a compatible local GPU when one has been installed
  separately; otherwise it uses CPU. If GPU inference fails during cleanup,
  the current operation retries locally on CPU.
- **CPU (recommended for most users):** works out of the box with the normal
  Windows and Linux release packages and needs no CUDA toolkit or cuDNN.
- **GPU:** requires an NVIDIA GPU, a working driver, and an OpenCV build compiled
  with CUDA DNN support. PhotoSift refuses this mode with an actionable message
  when those requirements are not met.

The standard release is CPU-first and does not bundle CUDA, cuDNN, a compiler,
or a second GPU-specific application archive. The `opencv-python-headless`
package from PyPI does not include CUDA, so GPU users currently need a compatible
custom OpenCV build. DirectML was evaluated for Windows but is not shipped yet:
its preprocessing and output parity must be verified before it can safely
replace the reference pipeline. CPU and GPU processing are both fully local.

Run `uv run photosift doctor` to see which backends this installation can use.
For NVIDIA problems, first confirm `nvidia-smi` works, then confirm OpenCV's build
information reports `NVIDIA CUDA: YES`. Selecting CPU is the supported fallback.

Linux developers with CUDA, cuDNN, GCC 13, CMake, and Ninja installed can build
a project-local CUDA OpenCV for an RTX 4050 (`sm_89`) with:

```bash
scripts/build_opencv_cuda.sh
```

The build is stored under ignored `build/opencv-cuda` output and installs into
the current `.venv`; it does not change PhotoSift's standard CPU release
dependency. Re-running `uv sync --reinstall-package opencv-python-headless`
restores the ordinary CPU wheel.
See the [optional CUDA guide](docs/optional-cuda.md) before installing the large
development toolchain or distributing a GPU-specific build.
For repeatable large-library measurements and release qualification, see
[Performance validation](docs/performance-validation.md).

Useful shortcuts:

| Shortcut | Action |
| --- | --- |
| `Ctrl+1`, `Ctrl+2`, `Ctrl+3` | Switch between People, Review, and Organize |
| `Ctrl+O` | Choose the current step's folder |
| `Ctrl+Enter` | Find people or analyze photos |
| `Ctrl+A` | Select all visible rows |
| `Alt+I`, `Alt+R`, `Alt+D` | Mark Important, Review, or Delete |
| `Esc` | Close the active dialog |

There is intentionally no keyboard shortcut that performs a file operation.

## CLI examples

The GUI is the recommended starting point, but every analysis workflow is also
available from the command line:

```bash
# Inspect the local runtime and models
uv run photosift doctor

# Scan a folder without modifying it
uv run photosift scan /path/to/photos

# Enrol reference photos and inspect detected groups
uv run photosift enroll /path/to/reference-folder
uv run photosift clusters list

# Protect one person, or merge groups representing the same person
uv run photosift clusters protect person-001 --label "Family member"
uv run photosift clusters protect person-002 person-006 --label "Same person"

# Generate cleanup recommendations
uv run photosift cleanup /path/to/photos

# Preview the deletion safety audit; this does not delete anything
uv run photosift deletion-plan /path/to/photos

# Measure bounded local scan throughput without modifying files
uv run photosift benchmark /path/to/photos --workers 4 --iterations 3
```

Pass `--database /path/to/photosift.sqlite3` to use a custom local database and
`--json` where supported for machine-readable output. Run
`uv run photosift --help` for the complete command reference.

## How it works

```mermaid
flowchart LR
    A[Reference folder] --> B[Local face detection]
    B --> C[User confirms protected people]
    D[Cleanup folder] --> E[Safe recursive scan]
    C --> F[Local classification]
    E --> F
    F --> G[Important / Review / Deletion classifications]
    G --> H[User decisions]
    H --> I[Copy or move to review buckets]
    H --> J[Fresh deletion audit]
    J --> K[OS recycle bin]
```

The application is intentionally split into small, testable layers:

```text
src/smart_cleanup/
├── scanner.py        # recursive discovery, validation, and hashing
├── faces.py          # YuNet detection and SFace embeddings
├── content.py        # PP-OCR text-layout analysis
├── backends.py       # local inference backend contract and CPU reference backend
├── performance.py    # local-only stage timing and benchmark measurements
├── enrollment.py     # reference-folder face clustering
├── cleanup.py        # explainable cleanup recommendations
├── decisions.py      # persistent user overrides
├── segregation.py    # safe copy/move organization
├── deletion.py       # audited recycle-bin safety layer
├── database.py       # idempotent SQLite schema
├── gui.py            # Tkinter desktop interface
└── cli.py            # command-line workflows
```

The CPU pipeline discovers files incrementally, bounds its in-flight hashing and
validation work, batches SQLite writes, decodes each cleanup image once for the
OpenCV backend, and reuses per-image face/content caches after interruption.
`photosift doctor` reports backend capabilities and conservative worker limits.
The optional synthetic benchmark helper can be run with:

```bash
uv run python scripts/benchmark_pipeline.py --images 1000 --workers 4
```

It creates its data in a temporary directory and does not use personal photos.

For product rationale and planned improvements, read
[PROJECT_PLAN.md](PROJECT_PLAN.md).

## Safety model

PhotoSift treats a false deletion as more serious than missed cleanup. Its core
rules are:

1. Scanning and inference never modify source images.
2. Not recognizing a protected person is never enough reason to delete a photo.
3. Uncertain classifications default to Review.
   Low-light and backlit images are never suggested for deletion based on their
   content ([details](docs/low-light.md)). After upgrading, re-enrol and
   reconfirm protected people once.
4. At least one byte-identical copy remains when handling exact duplicates.
5. A deletion plan is rebuilt immediately before execution.
6. Each selected file is hashed again immediately before it is moved.
7. Protected-person warnings require explicit acknowledgement.
8. Deletion uses the OS trash/recycle bin, never permanent unlinking.

Please report security or privacy concerns using the instructions in
[SECURITY.md](SECURITY.md), not a public issue.

## Contributing

Contributions are welcome—especially focused fixes with tests and clear before/
after behavior. You do not need ML expertise to help with PhotoSift.

Good places to contribute include:

- accessibility, keyboard navigation, and responsive Tkinter layouts;
- Windows and Linux packaging or installation improvements;
- synthetic regression fixtures for difficult image classifications;
- performance and cache behavior on large or nested folders;
- clearer explanations, documentation, and translations;
- safety-preserving tests for copy, move, and recycle-bin workflows.

### Development setup

```bash
git clone https://github.com/joyboy147/PhotoSift.git
cd PhotoSift
uv sync --locked
uv run python scripts/download_models.py
uv run python -m unittest discover -s tests -v
```

Before opening a pull request:

```bash
uv run python -m unittest discover -s tests -v
scripts/check_public_safety.sh
git diff --check
```

Please follow [AGENTS.md](AGENTS.md), preserve the documented safety invariants,
and never commit real user photos, face embeddings, SQLite databases, model
binaries, credentials, logs, or machine-specific paths. Tests must use synthetic
fixtures and must never invoke the real recycle bin.

For a first contribution:

1. Browse the [open issues](https://github.com/joyboy147/PhotoSift/issues).
2. Comment on the issue you want to work on so effort is not duplicated.
3. Create a focused branch and include regression tests where applicable.
4. Open a pull request explaining the user-visible change and safety impact.

## Building a release

PyInstaller builds are operating-system specific. With the local models
installed, run:

```bash
uv run python scripts/check_release_assets.py
uv run --with pyinstaller pyinstaller PhotoSift.spec --clean --noconfirm
```

Pushing a tag such as `v0.2.0` triggers
[the release workflow](.github/workflows/release.yml), which builds on separate
Windows and Linux runners, verifies model and licence hashes, runs tests and the
public-safety audit, and attaches the resulting archives to the GitHub release.

These official archives are CPU-first and do not require CUDA. The local CUDA
build script is an optional developer feature, not a separate official release
artifact. Do not describe a release as CUDA-enabled unless its platform-specific
runtime has been built, tested, licensed, and packaged independently.

## Privacy, licences, and acknowledgements

PhotoSift itself is available under the [MIT License](LICENSE). Bundled release
models retain their upstream terms; exact notices and licence texts are listed
in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and `licenses/`.

PhotoSift uses:

- [OpenCV](https://opencv.org/) and [OpenCV Zoo](https://github.com/opencv/opencv_zoo)
  models for local face and text analysis;
- [Pillow](https://python-pillow.org/) for image decoding and previews;
- [NumPy](https://numpy.org/) for numerical processing;
- [Send2Trash](https://github.com/arsenetar/send2trash) for recoverable deletion;
- Python's Tkinter and SQLite for the desktop UI and local state.

---

<div align="center">
  Built for people who want a cleaner photo library without giving up privacy or control.
</div>
