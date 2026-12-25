# Performance validation

PhotoSift validates large-library behaviour without publishing a universal time
estimate. Storage speed, image size, corruption, cache state, face count, and
model backend can change total runtime substantially.

## Repeatable local benchmark

Run the bounded scan benchmark on synthetic data or a folder whose use has been
explicitly approved:

```bash
uv run photosift benchmark /path/to/test-images --iterations 3
uv run photosift benchmark /path/to/test-images --iterations 3 --json
```

The report records the observed slowest, median, and fastest scan/hash rates,
peak Python memory, platform, Python version, and clearly labelled scan-only
projections for 10,000 and 100,000 files. Projections deliberately exclude face
and text inference plus copy/move operations.

## Release qualification matrix

Before calling a release validated for very large libraries, record results for:

| Area | Required checks |
| --- | --- |
| Platforms | Current Windows and Linux release artifacts |
| Sizes | 10,000 files and, when hardware/time permits, 100,000 files |
| Storage | SSD and a throttled or physically slower disk |
| Memory | Normal memory and a constrained-memory environment |
| Recovery | Cancel, pause/resume, process interruption, then cached resume |
| Correctness | Same categories, protected matches, duplicates, and safety blockers |
| UI | Responsive window, conservative ETA, accurate completed/failed totals |

Do not commit real family photos, face embeddings, databases, absolute paths, or
benchmark fixtures. Keep raw local results outside Git unless they contain only
synthetic data and have passed the public-safety check.

## Current conservative defaults

- One scan/inference worker below 2 GiB available memory.
- Two workers between 2 and 4 GiB.
- At most four workers on normal-memory systems.
- At most twice the worker count in flight.
- ETA remains `Calculating...` until at least 12 seconds, five samples, and
  eight percent of a stage have completed.
- Byte-based ETA is used for hashing and file organization when byte totals are
  known; file-based ETA is used for inference.

See [worker limits](../src/smart_cleanup/runtime.py) and
[ETA defaults](../src/smart_cleanup/progress.py) for the implementation.
The benchmark accepts explicit worker limits.

## CPU baseline and optional CUDA

Release qualification must always include the ordinary CPU package. CUDA is an
optional NVIDIA acceleration path and must never be treated as a prerequisite
or used to replace CPU correctness testing. A CUDA comparison should separately
report model-inference time, total end-to-end time, VRAM use, driver/toolkit
versions, and whether the run used a custom OpenCV build.

The CUDA toolkit, cuDNN, compilers, and temporary OpenCV build output may consume
several gigabytes. Those developer dependencies are not bundled in PhotoSift's
normal Windows or Linux archives. GPU results therefore describe only an
explicitly prepared test system, not expected performance for every user.
