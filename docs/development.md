# Developer guide

## Run from source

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
are deliberately excluded from Git history. See [models/README.md](../models/README.md)
for filenames, sources, checksums, and manual installation instructions.

On Ubuntu/Debian, install Tkinter if it is missing:

```bash
sudo apt install python3-tk
```

Verify the environment:

```bash
uv run photosift doctor
```

Launch the desktop app with `uv run photosift-gui`.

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
[PROJECT_PLAN.md](../PROJECT_PLAN.md).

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

Please follow [AGENTS.md](../AGENTS.md), preserve the documented safety invariants,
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
[the release workflow](../.github/workflows/release.yml), which builds on separate
Windows and Linux runners, verifies model and licence hashes, runs tests and the
public-safety audit, and attaches the resulting archives to the GitHub release.

These official archives are CPU-first and do not require CUDA. The local CUDA
build script is an optional developer feature, not a separate official release
artifact. Do not describe a release as CUDA-enabled unless its platform-specific
runtime has been built, tested, licensed, and packaged independently.

## Dependencies

PhotoSift uses:

- [OpenCV](https://opencv.org/) and [OpenCV Zoo](https://github.com/opencv/opencv_zoo)
  models for local face and text analysis;
- [Pillow](https://python-pillow.org/) for image decoding and previews;
- [NumPy](https://numpy.org/) for numerical processing;
- [Send2Trash](https://github.com/arsenetar/send2trash) for recoverable deletion;
- Python's Tkinter and SQLite for the desktop UI and local state.
