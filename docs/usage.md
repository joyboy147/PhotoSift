# Desktop and CLI reference

## Review options

## Review classifications

Add one or more cleanup folders to the queue, inspect the reason behind each
classification, and override it when needed. Protected-person matches take priority over meme or
quotation classifications. A separate visual type—Photo-like, Document-like,
Forwarded graphic, or Uncertain—helps you filter a large result set and apply a
decision to the visible group with `Ctrl+A`.

Use **Advanced options** to reorder or skip queued folders. You can remove a
folder from the main queue controls. Completed
folders are marked `Done`; PhotoSift never assumes a folder is unchanged, while
cached analysis avoids repeating expensive inference on unchanged images.



## Organize safely

Copy files into `safe`, `review`, and `delete` folders inside
the source structure or in a completely separate destination. You can
optionally create Photo-like, Document-like, Forwarded graphics, and Uncertain
subfolders or switch from Copy to Move under **Advanced options**.
`Deletion` is an app classification and **Delete** records your decision.
Sending files to the recycle bin requires a fresh safety audit and a typed
confirmation.

For a hands-off first pass, open **Advanced options**, enable automatic copying and choose
a destination before analysis. PhotoSift copies classifications only after the
complete folder queue finishes; originals remain untouched and `delete` is
still a review folder, not permanent deletion.

## CPU and optional GPU modes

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
See the [optional CUDA guide](optional-cuda.md) before installing the large
development toolchain or distributing a GPU-specific build.
For repeatable large-library measurements and release qualification, see
[Performance validation](performance-validation.md).

## Keyboard shortcuts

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
