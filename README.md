# PhotoSift

<p align="center">
  <img src="assets/photosift-icon.png" alt="PhotoSift logo" width="128">
</p>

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
- Manual Important, Review, and Delete decisions that override recommendations
- Copy or move segregation into `safe`, `review`, and `delete` subfolders
- Audited, explicitly confirmed deletion through the operating-system recycle bin
- Responsive desktop layout with dark and light themes

All analysis stays on the computer. PhotoSift does not require API keys, cloud
accounts, telemetry, or remote inference services.

## Installation

PhotoSift currently runs from source. Python 3.11 or newer and
[`uv`](https://docs.astral.sh/uv/getting-started/installation/) are required.

### 1. Download and extract PhotoSift

Download the repository ZIP from GitHub and extract it completely. Open a
terminal inside the extracted folder—the folder containing `pyproject.toml`.
Do not run commands from inside the ZIP preview.

Alternatively, clone it with Git:

```bash
git clone https://github.com/joyboy147/PhotoSift.git
cd PhotoSift
```

### 2. Install Python dependencies

Linux and Windows PowerShell:

```text
uv sync --locked
```

This creates a private `.venv` for PhotoSift. Do not copy another user's
`.venv`; it contains machine-specific paths.

On Ubuntu/Debian, install Tkinter if the GUI reports that `tkinter` is missing:

```bash
sudo apt install python3-tk
```

### 3. Download the local AI models

Model binaries are intentionally excluded from GitHub. Download these three
files from the official OpenCV Model Zoo:

```bash
uv run python scripts/download_models.py
```

This cross-platform helper downloads the official files and refuses to install
them unless their SHA-256 checksums match the values documented below. Manual
download links remain available if preferred.

| File | Purpose | Official download |
| --- | --- | --- |
| `face_detection_yunet_2023mar.onnx` | Detect faces | [Download YuNet](https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx) |
| `face_recognition_sface_2021dec.onnx` | Compare protected faces | [Download SFace](https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx) |
| `text_detection_en_ppocrv3_2023may.onnx` | Detect quote/meme text layouts | [Download PP-OCR](https://github.com/opencv/opencv_zoo/raw/main/models/text_detection_ppocr/text_detection_en_ppocrv3_2023may.onnx) |

Place them directly inside the existing `models` folder. The final layout must
be exactly:

```text
PhotoSift/
├── models/
│   ├── face_detection_yunet_2023mar.onnx
│   ├── face_recognition_sface_2021dec.onnx
│   └── text_detection_en_ppocrv3_2023may.onnx
├── pyproject.toml
└── README.md
```

Avoid accidental paths such as `PhotoSift/models/models/...`, and remove any
browser-added suffix such as ` (1)` from the filenames.

Linux users can download all three from the repository root with:

```bash
mkdir -p models
curl -L "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx" -o models/face_detection_yunet_2023mar.onnx
curl -L "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx" -o models/face_recognition_sface_2021dec.onnx
curl -L "https://github.com/opencv/opencv_zoo/raw/main/models/text_detection_ppocr/text_detection_en_ppocrv3_2023may.onnx" -o models/text_detection_en_ppocrv3_2023may.onnx
```

Windows PowerShell users can run:

```powershell
New-Item -ItemType Directory -Force models | Out-Null
Invoke-WebRequest "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx" -OutFile "models/face_detection_yunet_2023mar.onnx"
Invoke-WebRequest "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx" -OutFile "models/face_recognition_sface_2021dec.onnx"
Invoke-WebRequest "https://github.com/opencv/opencv_zoo/raw/main/models/text_detection_ppocr/text_detection_en_ppocrv3_2023may.onnx" -OutFile "models/text_detection_en_ppocrv3_2023may.onnx"
```

Expected SHA-256 checksums:

```text
8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4  face_detection_yunet_2023mar.onnx
0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79  face_recognition_sface_2021dec.onnx
03f550c6b406fda8bf54bd8327815f6c7e2edd98cea02348c93d879254366587  text_detection_en_ppocrv3_2023may.onnx
```

### 4. Verify the installation

Linux:

```bash
ls -lh models/face_detection_yunet_2023mar.onnx \
  models/face_recognition_sface_2021dec.onnx \
  models/text_detection_en_ppocrv3_2023may.onnx
.venv/bin/photosift doctor
```

Windows PowerShell:

```powershell
Get-Item "models/face_detection_yunet_2023mar.onnx", "models/face_recognition_sface_2021dec.onnx", "models/text_detection_en_ppocrv3_2023may.onnx"
.venv\Scripts\photosift.exe doctor
```

The file-listing command must show all three models. `doctor` then confirms the
Python/OpenCV runtime and the CPU-first configuration.

## Run the GUI

Linux:

```bash
.venv/bin/photosift-gui
```

Windows PowerShell:

```powershell
.venv\Scripts\photosift-gui.exe
```

Run these commands from the PhotoSift repository folder. If a model-not-found
message appears, return to step 3 and check the model path and filename.

## Use the CLI

The examples below use Linux paths. On Windows, replace
`.venv/bin/photosift` with `.venv\Scripts\photosift.exe` and quote paths
that contain spaces.

```bash
.venv/bin/photosift scan /path/to/cleanup/folder
```

Use a custom database or JSON output:

```bash
.venv/bin/photosift scan /path/to/folder \
  --database /path/to/results.sqlite3 --json
```

Inspect the runtime configuration:

```bash
.venv/bin/photosift doctor
```

Enrol an optional reference folder and create anonymous face clusters:

```bash
.venv/bin/photosift enroll /path/to/reference/folder \
  --database photosift.sqlite3
```

Run the same command again to reuse cached face results for unchanged image
content. Add `--json` to inspect cluster members and representative image paths.
The default similarity threshold is intentionally conservative and can be
adjusted with `--similarity-threshold` during evaluation.

List clusters from the latest enrolment:

```bash
.venv/bin/photosift clusters list --database photosift.sqlite3
```

Protect one cluster, or merge several clusters representing the same person by
protecting them together:

```bash
.venv/bin/photosift clusters protect person-001 \
  --label "Family member" --database photosift.sqlite3

.venv/bin/photosift clusters protect person-002 person-006 \
  --label "Same person at different ages" --database photosift.sqlite3
```

Ignore a cluster that does not represent someone to protect:

```bash
.venv/bin/photosift clusters ignore person-004 \
  --database photosift.sqlite3
```

Analyse a cleanup folder against the confirmed protected people:

```bash
.venv/bin/photosift cleanup /path/to/cleanup/folder \
  --database photosift.sqlite3
```

This command only writes recommendations to SQLite. It does not move or delete
files. Confident protected-person matches are marked Important, uncertain or
absent matches remain Review, and redundant exact copies can be Suggested for
deletion while one copy is always retained. Use `--json` for per-file reasons.

## Desktop workflow

The interface follows three steps: **People**, **Review**, and **Organize**.
Choose a Reference folder and use **Find people**, then protect one or more
detected groups as separate people with **Protect selected**, or combine
multiple groups belonging to the same person with **Merge selected**. **Ignore selected** only excludes a group
from protected people; it never removes a photo. The Review step uses the
consistent choices **Important**, **Review**, and **Delete**.

PhotoSift starts in dark mode. Theme, local database location, face confidence,
and minimum face size are available under **Settings**, keeping technical
configuration out of the main workflow. The review table focuses on
Recommendation, Your decision, File, and Why; technical details remain in the
preview panel.

Essential keyboard shortcuts are available on Windows and Linux: `Ctrl+1`,
`Ctrl+2`, and `Ctrl+3` switch workflow steps; `Ctrl+O` chooses the current
step's folder; `Ctrl+Enter` finds people or analyses photos; `Ctrl+A` selects
all visible rows; and `Alt+I`, `Alt+R`, and `Alt+D` assign Important, Review,
and Delete. `Esc` closes the active dialog. Shortcuts do not run while typing
in a field, and there is no direct shortcut for a file operation.

After reviewing decisions, **Create organized folders** can either copy or move
analysed images into `safe`, `review`, and `delete` subfolders. By default,
each existing folder receives its own buckets—for example,
`Album/Trip/photo.jpg` becomes `Album/Trip/safe/photo.jpg`. A root-level layout
is also available. Copy is the recommended mode. Existing folders are reused,
symlinked or conflicting bucket paths are refused, existing files are never
overwritten, and the `delete` folder is only a review bucket—it does not delete
anything. Explicit user decisions override the recommendation; without an
override, Important maps to `safe`, uncertain images map to `review`, and
deletion suggestions map to `delete`. Generated bucket folders are excluded
from later cleanup scans.

Preview a deletion safety audit from the command line:

```bash
.venv/bin/photosift deletion-plan /path/to/cleanup/folder \
  --database photosift.sqlite3
```

The GUI's **Review deletion plan** action shows the same audit. It verifies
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

## Build a desktop release

Build separately on Windows and Linux; PyInstaller does not cross-compile. Make
sure the three ONNX files are present under `models/`, then run:

```bash
.venv/bin/python scripts/check_release_assets.py
uv run --with pyinstaller pyinstaller PhotoSift.spec --clean --noconfirm
```

On Windows, run the same checker with `.venv\Scripts\python` before the
PyInstaller command. The executable is written under `dist/PhotoSift`. The
release specification bundles the application logo, the multi-size
Windows icon, and the locally installed models. The packaged application uses
the PhotoSift logo in its header and window; Windows builds also use it for the
executable and taskbar identity.

Every release archive also includes `THIRD_PARTY_NOTICES.md` and the exact
upstream licence text for each bundled model under `licenses/`. The release
asset check verifies those licence files against their reviewed hashes.

Before publishing, launch the built executable on the target operating system,
complete one small reference scan and cleanup scan, verify the three workflow
steps and both themes, and run the test and public-safety commands below. Model
files remain excluded from Git history even when a local release build bundles
them. Review the model licences and redistribution terms before distributing
those binaries.

The repository also contains `.github/workflows/release.yml`. Pushing a version
tag such as `v0.1.0` builds PhotoSift independently on GitHub's Windows and
Linux runners, downloads and checksum-verifies the models, runs the tests and
release checks, and attaches `.zip` and `.tar.gz` executables to the matching
GitHub release. A workflow can also be started manually to test both builds
without publishing a release.

## Run tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

