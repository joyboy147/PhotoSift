# PhotoSift Performance Improvements

## Purpose

PhotoSift should remain responsive when reviewing anything from a few hundred
images to collections containing tens of thousands or several lakh images.
Users with compatible GPUs should be able to enable hardware acceleration, while
CPU-only systems must remain fully supported.

This document describes a measurement-first performance roadmap. GPU support is
only one part of the solution: file discovery, decoding, hashing, database work,
and file organization are usually limited by the CPU or storage device rather
than the GPU.

## Goals

- Handle very large and deeply nested image collections without loading the
  whole collection into memory.
- Keep the interface responsive and show meaningful progress during long jobs.
- Let users choose between CPU and compatible GPU execution.
- Select safe defaults automatically without requiring hardware knowledge.
- Resume interrupted work and avoid repeating analysis for unchanged images.
- Improve throughput without weakening PhotoSift's privacy or deletion-safety
  rules.
- Continue working offline after dependencies and local models are installed.

## Non-goals

- Requiring a dedicated GPU.
- Uploading images to a cloud GPU or external inference service.
- Processing every file simultaneously without memory limits.
- Trading classification quality or deletion safety for headline speed.
- Assuming that GPU acceleration improves file scanning, hashing, or copying.

## Where time is spent

Before changing the architecture, PhotoSift should measure each stage separately:

| Pipeline stage | Typical bottleneck | Useful optimization |
| --- | --- | --- |
| Directory traversal | Filesystem latency | Streaming discovery, bounded queues |
| Metadata and validation | Storage and CPU | Limited parallel decoding |
| SHA-256 hashing | Storage and CPU | Chunked reads, bounded CPU workers |
| Thumbnail generation | CPU | Decode once, resize early, cache results |
| Face detection | CPU/GPU inference | Batching, optional GPU backend |
| Face embeddings | CPU/GPU inference | Batch detected face crops |
| OCR/text detection | CPU/GPU inference | Batching, optional GPU backend |
| SQLite persistence | Transaction overhead | Batched writes through one writer |
| Copy/move organization | Storage throughput | Controlled I/O concurrency |

The application should record timing and throughput locally without recording
image content, filenames, face data, or telemetry. Diagnostic results should be
visible to the user and exportable only when the user explicitly requests it.

## Proposed execution modes

PhotoSift should offer three understandable modes in Settings:

### Automatic (recommended)

- Detect available CPU cores, RAM, supported GPU backends, and GPU memory.
- Select conservative worker and batch limits.
- Prefer a supported GPU for face and text inference.
- Fall back to CPU cleanly if initialization or inference fails.
- Show the backend actually in use rather than merely saying "GPU enabled."

Automatic is a convenience setting, not a GPU requirement. In the official
CPU-first packages it selects CPU; a GPU is used only after the user or packager
has installed a compatible optional backend.

### CPU

- Work on every supported Windows/Linux computer.
- Use bounded parallel workers for safe independent stages.
- Keep inference concurrency low enough to avoid oversubscription from OpenCV's
  own internal threads.
- Provide a low-memory option for older systems.

### GPU

- Be an explicit user choice when a compatible backend is available.
- Accelerate only face detection, face embeddings, and OCR/text inference.
- Decode and resize images on the CPU initially unless profiling proves that a
  GPU decode path is worthwhile.
- Use adjustable, automatically bounded batches based on available VRAM.
- Report unsupported drivers or execution providers clearly and offer CPU mode.

The setting should describe privacy accurately: both CPU and GPU modes run
locally, and neither mode uploads images.

## Optional GPU backends

The first implementation should evaluate the following instead of committing to
one backend without benchmarks:

1. **ONNX Runtime execution providers**
   - CUDA for supported NVIDIA GPUs.
   - DirectML for a broader range of Windows GPUs.
   - Other providers only when they are stable and realistically packageable.
   - Advantage: the existing ONNX models can potentially be reused.
   - Cost: larger platform-specific packages and driver/provider compatibility.

2. **OpenCV DNN acceleration**
   - May reuse more of the existing OpenCV-based implementation.
   - Actual backend support varies between prebuilt OpenCV distributions.
   - CUDA support commonly requires a custom OpenCV build, which complicates
     releases.

3. **Platform-specific acceleration**
   - Can be considered later if it provides a meaningful benefit without making
     maintenance or packaging unreliable.

ONNX Runtime should be benchmarked first because it offers explicit execution
providers and can preserve an ONNX-based model pipeline. A proof of concept must
confirm that YuNet, SFace, and PP-OCR produce compatible outputs before any
backend is adopted.

## Bounded processing pipeline

Large collections should use a streaming producer/consumer pipeline rather than
building a huge in-memory list:

```text
folder walker
    -> validation/hash workers
    -> decode/resize workers
    -> bounded inference batches (CPU or GPU)
    -> recommendation workers
    -> single batched SQLite writer
    -> UI progress and previews
```

Each queue must have a fixed maximum size. Backpressure should pause producers
when later stages are full, preventing RAM or VRAM exhaustion.

### Worker rules

- Start with conservative automatic limits rather than one worker per CPU core.
- Keep storage-heavy and CPU-heavy work in separate pools.
- Avoid concurrent writes from many workers; send results to one database writer.
- Do not share non-thread-safe OpenCV model objects between workers.
- Allow cancellation between files and batches.
- Drain or roll back pending work cleanly when a scan is cancelled.
- Never run organization or deletion operations in the analysis worker pool.

## Batch inference

GPU acceleration is most useful when inference requests are batched:

- Group resized inputs with compatible shapes where the model permits it.
- Use a small initial batch and increase it only while memory remains safe.
- Reduce the batch automatically after an out-of-memory error and retry once.
- Persist completed batches immediately so a crash does not lose the entire run.
- Keep face crops associated with their source image using stable internal IDs.
- Ensure GPU and CPU results stay within documented numerical tolerances.

Some current OpenCV face APIs may operate one image at a time. If so, GPU work
may require lower-level ONNX inference plus equivalent preprocessing and
postprocessing. That should be treated as a model-backend project, not a simple
configuration toggle.

## CPU and storage improvements first

These improvements benefit every user and should be implemented before or
alongside GPU support:

1. **Stream discovery results** instead of waiting for a complete folder scan.
2. **Bound parallel hashing and decoding** so fast CPUs do not overwhelm slow
   disks or consume excessive RAM.
3. **Decode once per run** and reuse the resized image for preview, face, and
   content stages where possible.
4. **Resize before inference** to the smallest dimensions that preserve current
   detection quality.
5. **Batch SQLite transactions** rather than committing each result separately.
6. **Reuse the existing content-hash caches** and expand cache keys carefully to
   include model version and inference settings.
7. **Resume interrupted scans** from persisted completed work.
8. **Prioritize visible work** so the current UI page and selected images become
   available before the entire collection is finished.
9. **Use incremental summaries** instead of repeatedly recounting all results.
10. **Keep generated review buckets excluded** from future scans.

## User experience for long scans

Long-running analysis should display:

- current stage, such as Scanning, Hashing, Faces, Text, or Saving;
- files discovered, completed, skipped from cache, and failed;
- current throughput and a clearly labelled approximate remaining time;
- active backend, for example `CPU`, `CUDA`, or `DirectML`;
- Pause, Resume, and Cancel controls;
- a low-memory warning before the operating system begins swapping;
- recoverable per-file failures without aborting the complete run.

The user should be able to close PhotoSift and continue an incomplete analysis
later. Partial results must never be presented as a completed scan without a
clear status.

## Cache and resume design

Cache reuse should depend on at least:

- content hash rather than path alone;
- model identity and model-file hash;
- face confidence and minimum face size;
- preprocessing version and input size;
- inference backend when backend differences exceed accepted tolerances;
- recommendation-rule version.

Moving or renaming an unchanged image should not force expensive inference when
its content hash is already known. Changing a relevant model or setting must
invalidate only the affected derived results.

## Benchmark plan

Performance decisions should be based on repeatable measurements using synthetic
or explicitly consented data. Suggested benchmark sizes:

- 1,000 images for rapid development runs;
- 10,000 images for normal large-library testing;
- 100,000 images for streaming, resume, and memory testing;
- a higher-count metadata-only synthetic tree for filesystem scalability.

Record:

- total time and images per second;
- time per pipeline stage;
- peak RAM and VRAM;
- database size and write time;
- cache-hit rate and resumed-scan time;
- UI responsiveness and cancellation latency;
- classification differences between CPU and GPU backends;
- performance on SSDs and slower hard disks.

Benchmarks must not be committed with real family photos, face embeddings, local
database contents, or absolute machine-specific paths.

### Phase 1 validation baseline

The bounded scanner was validated locally with generated 64×48 PNG fixtures on
December 21, 2026. These figures measure discovery, validation, and hashing only;
they are not a promise for real photos or model inference:

| Synthetic images | Workers / in-flight | Elapsed | Peak Python memory |
| ---: | ---: | ---: | ---: |
| 1,000 | 4 / 8 | 1.19 s median over 2 runs | 12.7 MB |
| 10,000 | 4 / 8 | 8.44 s | 20.8 MB |

The temporary fixtures were deleted automatically after each run.

## Acceptance criteria

A performance change is ready only when:

- output categories and safety findings remain equivalent to the reference CPU
  implementation within documented numerical tolerances;
- all existing tests pass and new concurrency regressions have tests;
- memory usage stays bounded as the number of images grows;
- cancellation leaves the database consistent;
- an interrupted run can resume without repeating completed inference;
- GPU failure falls back safely or stops with an actionable message;
- CPU-only installation and release builds remain supported;
- no image or derived private data leaves the computer;
- deletion-plan rebuilding and per-file hash revalidation remain unchanged.

## Phase 4 implementation status (December 21, 2026)

- Added a real OpenCV DNN CUDA path for YuNet, SFace, and PP-OCR. It is exposed
  only when OpenCV reports a CUDA-enabled build and a working CUDA device.
- Added conservative VRAM-aware batch/queue bounds (1/2/4/8). The current
  OpenCV YuNet/SFace interfaces still accept one image at a time, so PhotoSift
  does not claim tensor batching that the models cannot perform safely.
- Added automatic in-run fallback from CUDA inference to the CPU reference
  backend with separate cache identities.
- Evaluated DirectML packaging. It remains unavailable in this release because
  an equivalent lower-level ONNX preprocessing/postprocessing adapter has not
  yet passed classification-parity tests.
- The development machine has a working NVIDIA driver, CUDA 12.4 toolkit,
  cuDNN 9, and a project-local OpenCV 5.1.0 CUDA build. Device discovery and one
  real YuNet/PP-OCR inference smoke test passed on an RTX 4050. This proves the
  optional path works locally; it is not a large-library benchmark or a reason
  to make CUDA a release requirement.

## Phase 5 implementation status (December 21, 2026)

- Added Automatic (recommended), CPU, and GPU choices under Settings.
- The progress dialog reports the backend actually selected.
- Standard Windows/Linux packages remain CPU-compatible and do not acquire a
  mandatory GPU runtime dependency.
- CPU is the recommended default for most users. CUDA remains an advanced,
  separately installed option because its development dependencies are large
  and only model inference—not scanning, hashing, or file organization—benefits.
- Added setup, driver, capability, privacy, and fallback guidance to the README.
- GPU mode fails early with an actionable explanation when acceleration is not
  supported; Automatic continues on CPU.

## Phased roadmap

### Phase 1: Measure and establish baselines — completed

- Added local per-stage timers to cleanup summaries and CLI JSON output.
- Added `photosift benchmark` plus a temporary synthetic-data benchmark helper.
- Reports throughput, per-stage time, and peak Python memory locally.
- Added bounded-memory, timing, cancellation, and resume regression tests.

### Phase 2: Optimize the CPU pipeline — completed

- Streams discovery into a bounded executor instead of retaining every path.
- Uses conservative bounded workers for validation and hashing.
- Persists scan records through one batched SQLite transaction.
- Decodes once per cleanup image for lighting, face, and content analysis when
  using the OpenCV CPU backend.
- Supports cooperative pause, resume, cancellation, and cached inference resume.

### Phase 3: Add backend abstraction — completed

- Added an analysis-backend contract separating decode and model operations.
- Kept OpenCV CPU as the reference and default backend.
- Added capability detection to `photosift doctor` without claiming GPU support.
- Added compatibility, capability, and backend cache-key tests.

### Phase 4: Prototype optional GPU inference

- Benchmark ONNX Runtime CUDA and DirectML where supported.
- Add bounded dynamic batching for face and text models.
- Implement VRAM-aware limits and controlled fallback.
- Compare speed, memory, and classification output with CPU mode.

### Phase 5: Product integration

- Add Automatic, CPU, and GPU choices to Settings.
- Display the active backend and progress by stage.
- Package optional providers without breaking normal releases.
- Publish supported hardware/driver guidance and troubleshooting steps.

### Phase 6: Large-library validation

- Test 10,000- and 100,000-image runs on Windows and Linux.
- Test slow disks, low-memory systems, cancellation, crashes, and resume.
- Tune default worker counts and batch sizes from collected local benchmarks.
- Document realistic performance ranges rather than promising a fixed speedup.

#### Implementation status (December 21, 2026)

- Benchmark reports now include an observed throughput range, environment data,
  peak Python memory, and clearly labelled scan-only 10,000/100,000 projections.
- Default scan and inference concurrency now adapts to available memory and is
  capped at four workers to behave more predictably on slower disks.
- ETA uses bytes for hashing/copy work, waits for five seconds, five samples,
  and five percent progress, and stays in `Calculating...` state before that.
- Existing focused tests cover bounded queues, delayed storage, cancellation,
  pause/resume, interrupted inference resume, cache reuse, and database safety.
- Windows and Linux execute the same complete test suite in the release build.
- Added `docs/performance-validation.md` with the physical 10k/100k release
  qualification matrix. Per request, this change does not generate or process a
  new 100,000-image fixture; such runs remain an explicit pre-release hardware
  qualification rather than an ordinary automated test.

## Key decision

PhotoSift should support optional local GPU acceleration, but it should not be
designed as "GPU or slow." The scalable solution is a bounded, resumable pipeline
with effective caching and parallel CPU/storage work. GPU batching is then an
additional accelerator for the inference stages that actually benefit from it.

## Text and document classification status (December 22, 2026)

- Added a secondary visual type independent of Important/Review/Delete:
  Photo-like, Document-like, Forwarded graphic, or Uncertain.
- Expanded document-risk rules beyond pure-white pages using light-background,
  text-density, region-count, and layout confidence signals.
- Kept protected-person matches Important, document-like and uncertain images
  conservative, and high-confidence forwarded graphics eligible for Delete
  suggestions.
- Added a Visual type filter so users can inspect samples and apply existing
  bulk decisions to the visible group instead of reviewing thousands of rows
  individually.
- Added optional visual-type subfolders inside safe/review/delete without
  changing the user's primary decision or deletion safeguards.
- Added synthetic regression coverage for notes, slides, whiteboards, receipts,
  certificates, memes, quotations, minor timestamps, cache invalidation, old
  database migration, and organization paths.
