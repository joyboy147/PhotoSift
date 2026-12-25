# PhotoSift Improvements Roadmap

> Historical record of performance work and design proposals through December
> 2026. See the [current roadmap](../../improvements.md) for open work.

## Purpose

PhotoSift should remain responsive when reviewing anything from a few hundred
images to collections containing tens of thousands or several lakh images.
Users with compatible GPUs should be able to enable hardware acceleration, while
CPU-only systems must remain fully supported.

This document describes a measurement-first performance roadmap and the
correctness, workflow, and usability improvements needed before a stable
release. GPU support is only one part of the solution: file discovery,
decoding, hashing, database work, and file organization are usually limited by
the CPU or storage device rather than the GPU.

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

## Stable-release improvement priorities (December 22, 2026)

### Simplify the default workflow

- Honor Skip even when all queue entries are skipped.
- Confirm Move with the proposed file count, unreviewed count, sources, and destination.
- Confirm Recycle Bin after a fresh audit with the exact file-count phrase and explicit warning acknowledgement.
- Keep Add folder, Analyze, Review, and Copy prominent. Put queue management,
  classification rules, automatic copying, and optional organization controls
  under Advanced.

### Reduce individual review work

- Let users choose whether exact duplicates and strong forwarded-text graphics
  belong in Deletion. Keep screenshots available for batch review until there
  is reliable evidence to distinguish them from documents and ordinary photos.
- Offer an opt-in policy to keep photo-like images with no meaningful text
  evidence, including photos without a protected-person match.
- Let users filter Review by visual type and apply a decision to the visible
  batch. Keep document-like and uncertain items separate from the photo batch.
- Compare the same labeled collection with and without these options. Report
  both the remaining Review count and wanted images classified as Deletion.

The first implementation adds the three policy controls to Review, plus
`Select visible batch` and `Unmarked only` for working through visual-type groups.
A 12-image synthetic integration test with simulated face and text outputs
reduced Review from 10 to 2 with the photo-like policy enabled. Zero wanted
images were classified as Deletion in that fixture. Real-library accuracy and
separate screenshot detection still need validation.

Feedback from real use on large folders identified the following priorities.
These are planned improvements unless an implementation status below explicitly
says otherwise.

### Classification correctness

1. Reduce false `Forwarded graphic` classifications when textures, frames, or
   photographic details are mistaken for text. Region count alone must not be
   enough to classify an image as Deletion.
2. Validate face detection with a controlled, consented test collection that
   records expected faces, detected faces, false detections, and missed faces.
3. Add a regression test for every reproducible false classification without
   committing private photographs.

### Clear and consistent language

The three PhotoSift classifications are:

- **Important**
- **Review**
- **Deletion**

`Deletion` replaces ambiguous labels such as `Suggested` or `Suggestion` in
the interface. The app's classification and the user's decision must still be
shown separately:

- `Classification: Deletion` means PhotoSift placed the image in the Deletion
  category for review.
- `Your decision: Delete` means the user explicitly marked the image for the
  deletion workflow.

The interface must also distinguish highlighted table rows from saved user
decisions. Prefer labels such as `Highlighted`, `Marked Important`, `Marked
Review`, and `Marked Delete`; do not use `Selected` to mean only marked-for-
deletion images. In this document, **Deletion** always names the app's
classification, while **Delete** names an explicit user decision or the
lowercase `delete` review folder.

### Long-operation usability

- Keep Pause and Cancel controls visible at all supported window sizes, display
  scales, and font sizes.
- Keep the ETA in `Estimating...` until enough representative work has
  completed. Prefer a stable approximate range over a precise but rapidly
  changing value, and omit the ETA when it is not trustworthy.
- Use familiar storage units in the main interface, with precise binary units
  available in details when useful.
- When a user explicitly selects an unavailable GPU mode, explain the problem
  in plain language and offer `Continue with CPU`. Automatic mode should keep
  using CPU without presenting GPU setup as a requirement.

#### Implementation status (December 22, 2026)

- User-facing cleanup labels now use Important, Review, and Deletion while the
  user's explicit action remains Delete.
- The status line separately reports highlighted rows and files marked Delete.
- Pause and Cancel reserve layout space before variable-height progress text.
- ETA waits for more representative work and blends recent speed with the
  whole-stage average; storage values use familiar KB/MB/GB labels.
- Explicit unavailable GPU mode offers to continue with CPU.
- Forwarded-graphic detection rejects implausible clouds of tiny OCR regions;
  further real-world calibration remains required.

## Multi-folder review and organization workflow

### Folder queue

PhotoSift should support multiple source folders through an explicit queue
rather than depending on operating-system folder pickers to select several
directories at once.

The queue should allow users to:

- add folders one at a time with the native folder picker;
- remove, clear, and reorder queued folders;
- see per-folder and overall progress;
- skip folders that completed successfully;
- detect duplicate, nested, missing, and inaccessible folder entries before
  analysis starts; and
- retain each result's source-folder identity.

Queued folders should use bounded processing. PhotoSift may process them
sequentially or with carefully limited concurrency, but it must not start an
unbounded worker set or exhaust storage, RAM, or VRAM.

#### Implementation status (completed December 22, 2026)

- Users can add, remove, and clear folders in a visible queue.
- Duplicate and parent/child-overlapping entries are rejected.
- Queued folders are analysed sequentially with per-folder progress, and their
  classifications are combined into one review table.
- Completed image classifications stream into the review table during analysis;
  users can switch between the table and progress window while recording review
  decisions.
- Users can move selected queue entries Up or Down. Completed entries are marked
  `Done`, and skipping a folder requires an explicit `Skip / Include` choice.
- PhotoSift does not silently skip a completed folder because proving it is
  unchanged requires scanning it; normal reruns instead reuse cached inference.

### Progressive review

Completed classifications should appear in the review table while the rest of
the queue is still being analysed. The user may review completed images and
save Important, Review, or Delete decisions without waiting for the entire
queue.

Partial results must be visibly labelled `Analysis in progress` or `Partial`.
Organization and deletion remain disabled while analysis is actively changing
the result set. If the user cancels or stops the queue, PhotoSift may allow work
on the completed subset only after clearly confirming that the results are
partial.

#### Implementation status (completed December 22, 2026)

- Each completed image is streamed into the review table.
- `Review completed` hides the active progress window and enables Important,
  Review, Delete, and Clear decision controls for finished images.
- `Show progress` restores Pause, Resume, and Cancel controls.
- Organization and recycle-bin actions remain disabled until analysis stops;
  cancelled work is explicitly labelled as partial.

### Separate organization destination

In addition to the existing layouts inside the analysed root, PhotoSift should
let the user choose a completely separate destination folder. The destination
may contain the generated `safe`, `review`, and `delete` directories and their
optional visual-type subfolders.

The organization plan must:

- preserve enough of the source structure to avoid collisions between files
  with the same name;
- never overwrite an existing file;
- reject a destination that would recursively contain or feed back into a
  queued source scan;
- exclude generated organization folders from later scans; and
- preview the source-to-destination layout before copying or moving anything.

#### Implementation status (completed December 22, 2026)

- The organization dialog accepts a separate destination.
- Destinations inside the analysed source are rejected.
- Multiple queued sources are namespaced below their classification bucket,
  preserving source structure and avoiding filename collisions.
- Existing hash verification and no-overwrite behaviour remain in force.

### Optional automatic organization

After all queued folders complete, PhotoSift may offer `Automatically organize
when analysis finishes`. This option must be off by default and require an
explicit destination and confirmation. It lets a user review the completed
classification through the generated folders instead of waiting in the app.

Automatic organization should default to **Copy**, so original files remain in
place. It should route Important to `safe`, Review to `review`, and Deletion to
`delete`, while respecting any user decisions already recorded during
progressive review. `Move` requires an additional explicit confirmation. The
generated `delete` folder is only a review bucket; automatic organization must
never permanently delete files or bypass the existing deletion plan,
protected-person warning, hash revalidation, and recycle-bin safeguards.

#### Implementation status (completed December 22, 2026)

- Users may explicitly enable automatic organization and choose its destination
  before analysis begins.
- The choice is confirmed before processing, uses Copy, and starts only after
  all queued folders complete successfully.
- The generated `delete` directory remains a review bucket and no file is sent
  to the recycle bin automatically.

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

## Current execution modes

PhotoSift currently offers three understandable modes in Settings:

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
- Use conservative, VRAM-aware queue limits. Tensor batching is not currently
  claimed because the OpenCV YuNet/SFace interfaces process one image at a
  time.
- Report unsupported drivers or execution providers clearly and offer CPU mode.

The setting should describe privacy accurately: both CPU and GPU modes run
locally, and neither mode uploads images.

## Optional GPU backend direction

The first working prototype uses OpenCV DNN CUDA for supported NVIDIA systems.
It was chosen because it could reuse the existing model pipeline and pass local
smoke tests. It remains optional and is not part of the standard CPU-first
packages.

The following alternatives remain candidates for later evaluation rather than
claims about the current release:

1. **ONNX Runtime execution providers**
   - CUDA for supported NVIDIA GPUs.
   - DirectML for a broader range of Windows GPUs.
   - Other providers only when they are stable and realistically packageable.
   - Advantage: the existing ONNX models can potentially be reused.
   - Cost: larger platform-specific packages and driver/provider compatibility.

2. **OpenCV DNN acceleration (current prototype)**
   - Reuses the existing OpenCV-based implementation.
   - Actual backend support varies between prebuilt OpenCV distributions.
   - CUDA support commonly requires a custom OpenCV build, which complicates
     releases.

3. **Platform-specific acceleration**
   - Can be considered later if it provides a meaningful benefit without making
     maintenance or packaging unreliable.

ONNX Runtime remains worth benchmarking because it offers explicit execution
providers. A future adapter must prove that YuNet, SFace, and PP-OCR
preprocessing, postprocessing, and outputs remain compatible before it can
replace or supplement the current OpenCV path.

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

### Phase 4: Prototype optional GPU inference — completed for OpenCV CUDA

- Added a real OpenCV DNN CUDA path for YuNet, SFace, and PP-OCR. It is exposed
  only when OpenCV reports a CUDA-enabled build and a working CUDA device.
- Added conservative VRAM-aware queue bounds (1/2/4/8) and controlled in-run
  fallback to CPU with separate cache identities.
- Confirmed device discovery and one real YuNet/PP-OCR inference smoke test on
  an RTX 4050 using a project-local CUDA-enabled OpenCV build.
- Did not claim tensor batching: the current OpenCV YuNet/SFace interfaces still
  process one image at a time.
- Deferred DirectML and ONNX Runtime adapters until they pass preprocessing,
  output-parity, packaging, and performance tests.
- A large-library CUDA benchmark remains part of Phase 6 validation.

### Phase 5: Product integration — completed for the current release

- Added Automatic (recommended), CPU, and GPU choices to Settings.
- The progress dialog reports the backend actually selected.
- Standard Windows/Linux packages remain CPU-compatible; CUDA is an advanced,
  separately installed option and not a mandatory dependency.
- Published setup, driver, capability, privacy, and fallback guidance.
- Automatic continues on CPU when acceleration is unavailable. Explicit GPU
  mode explains the unavailable backend and offers a direct `Continue with CPU`
  action.

### Phase 6: Large-library validation — partially completed

- Test 10,000- and 100,000-image runs on Windows and Linux.
- Test slow disks, low-memory systems, cancellation, crashes, and resume.
- Tune default worker counts and batch sizes from collected local benchmarks.
- Document realistic performance ranges rather than promising a fixed speedup.

#### Completed supporting work (December 21, 2026)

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
  qualification matrix.

#### Still required

- Run and record physical 10,000- and 100,000-image qualifications on supported
  Windows and Linux hardware.
- Validate realistic image inference, slow disks, low-memory behaviour,
  cancellation, crashes, and resume rather than relying only on scan-only
  projections and focused tests.
- Tune defaults from those measurements and document realistic performance
  ranges. A new 100,000-image run is intentionally not an ordinary automated
  test.

## Key decision

PhotoSift should support optional local GPU acceleration, but it should not be
designed as "GPU or slow." The scalable solution is a bounded, resumable pipeline
with effective caching and parallel CPU/storage work. GPU batching is then an
additional accelerator for the inference stages that actually benefit from it.

## Text and document classification status (December 22, 2026)

- Added a secondary visual type independent of Important/Review/Deletion:
  Photo-like, Document-like, Forwarded graphic, or Uncertain.
- Expanded document-risk rules beyond pure-white pages using light-background,
  text-density, region-count, and layout confidence signals.
- Kept protected-person matches Important, document-like and uncertain images
  conservative, and high-confidence forwarded graphics eligible for the
  Deletion classification.
- Added a Visual type filter so users can inspect samples and apply existing
  bulk decisions to the visible group instead of reviewing thousands of rows
  individually.
- Added optional visual-type subfolders inside safe/review/delete without
  changing the user's primary decision or deletion safeguards.
- Added synthetic regression coverage for notes, slides, whiteboards, receipts,
  certificates, memes, quotations, minor timestamps, cache invalidation, old
  database migration, and organization paths.
