# PhotoSift

> Historical design proposal. Features, frameworks, paths, and phases below
> describe the original plan. See [the current developer guide](docs/development.md)
> and [open work](improvements.md) for the current project.

## 1. Problem statement

People accumulate thousands of images from messaging applications, downloads, screenshots, cameras, email, and file transfers. These collections contain a mixture of personal memories, family photos, useful documents, memes, duplicates, blurry images, obsolete screenshots, advertisements, and other low-value content.

Reviewing every image manually is slow. Existing storage cleaners usually rely on simple properties such as file size, age, or exact duplication. They cannot reliably distinguish a shared family photo from a disposable forwarded image. As a result, users either avoid cleaning their collections or risk deleting something important.

The project will build a privacy-first desktop application for Windows and Linux. It uses two user-selected inputs:

1. **Reference folder:** an optional folder containing photos of family members and other people the user wants to protect. It may contain many people at different ages and from different sources.
2. **Cleanup folder:** the folder whose images the user wants the application to analyse and organize.

The application learns protected face groups from the reference folder, scans the cleanup folder, and recommends its images for three virtual categories:

- **Important:** likely personal or useful content that should be protected.
- **Review:** uncertain content for which the user should make the decision.
- **Suggested for deletion:** likely low-value content, duplicates, poor-quality copies, or obsolete images.

These are recommendations, not permanent physical folders. No file will be moved or deleted merely because the model assigned a category.

## 2. Product goal

Help users reclaim storage quickly without accidentally losing important memories or information.

The core promise is:

> Review thousands of images in minutes, keep the best personal photos, and safely remove obvious clutter.

## 3. Core principles

### 3.1 Safety before maximum cleanup

False deletion is much more costly than failing to suggest a disposable image. The application must therefore prefer **Review** whenever confidence is insufficient.

### 3.2 Human confirmation

The application recommends; the user decides. Deletion requires an explicit selection, a storage-savings preview, and final confirmation.

### 3.3 Local-first privacy

Images, facial representations, and classification history should remain on the user's device. The first version should not require image uploads or a cloud account.

### 3.4 Explainable recommendations

Each recommendation should display its main reasons, for example:

- "Exact duplicate; another copy is protected"
- "Near-duplicate; this is the blurrier copy"
- "Recurring person selected as important"
- "Screenshot with substantial text"
- "Meme-like layout detected"
- "Low confidence; manual review required"

### 3.5 Source is not identity

A photo received through WhatsApp may be a valuable family photo, while a photo taken by the device camera may be disposable. File location and metadata can be used as weak signals but must not determine importance by themselves.

### 3.6 Reference and cleanup folders have different roles

The reference folder supplies examples of people the user may want to protect; it is not itself a deletion target. The cleanup folder is the only folder analysed for cleanup actions. The application must never move or delete files from the reference folder unless that same location is separately and explicitly selected as a cleanup folder.

People may look different across childhood, adulthood, old age, hairstyle changes, glasses, facial hair, pose, and lighting. The system should therefore cluster possible matches and ask the user to confirm them. It must not assume that one example represents a person at every age, nor that visually similar faces are the same person.

## 4. Scope

### 4.1 MVP scope

The desktop MVP will:

1. Let the user select an optional reference folder and a separate cleanup folder.
2. Discover supported image files recursively, initially JPEG (`.jpg`, `.jpeg`), PNG (`.png`), and WebP (`.webp`), with case-insensitive extensions.
3. Read non-sensitive file and image metadata.
4. Generate thumbnails without modifying originals.
5. Detect exact duplicates.
6. Detect visually similar and near-duplicate images.
7. estimate blur and general image quality.
8. Detect faces and group visually similar faces into anonymous person clusters.
9. Let the user mark person clusters as protected.
10. Use face matching, duplicate status, and image quality to recommend Important, Review, or Suggested for deletion.
11. Explain the recommendation for each image.
12. Let the user correct recommendations.
13. Show the storage that a proposed deletion would recover.
14. Move confirmed files to the operating system's trash/recycle bin when supported.
15. Label images independently as Photo-like, Document-like, Forwarded graphic,
    or Uncertain, and optionally organize those types inside the three primary
    decision folders.

### 4.2 Not in the MVP

- Naming or identifying people automatically
- Inferring relationships such as mother, father, or sibling
- Uploading photos or face data to a server
- Fully automatic deletion
- Editing WhatsApp chats or accessing WhatsApp's private database
- Video and audio classification
- General-purpose scene or semantic image classification beyond the targeted text-graphic detector
- Background monitoring of the entire computer
- A mobile application

## 5. Classification strategy

The application should combine several independent signals. No individual signal, including face detection, is sufficient to determine importance.

### 5.1 Positive importance signals

- A face cluster explicitly protected by the user
- Faces recurring across the user's collection
- Similarity to images the user previously kept
- Unique image with no stronger duplicate
- Personal-event or group-photo characteristics
- Document-like content that may contain a receipt, certificate, ticket, ID, QR code, or other useful information
- User-applied favourite or protected status

### 5.2 Possible deletion signals

- Exact duplicate of a protected copy
- Inferior near-duplicate, such as a blurrier or lower-resolution copy
- Severe blur, corruption, or accidental capture
- No protected-face match combined with a strong duplicate or poor-quality signal
- High-confidence quotation or meme-style text layout without a protected person

### 5.3 Mandatory review signals

The following should default to Review unless a clearer protection rule applies:

- An unrecognized or uncertain face
- Conflicting signals
- Low model confidence
- A unique image with no duplicate
- An image near the category threshold
- A document-like or uncertain visual type without a stronger protection or
  duplicate rule

### 5.4 Visual type is independent of personal value

PhotoSift classifies visual structure separately from Important, Review, and
Suggested for deletion. Document-like does not mean important, and Forwarded
graphic does not prove that an image is worthless. This separation lets users
filter and bulk-review thousands of images without presenting appearance as an
understanding of personal meaning.

- Photo-like includes ordinary photos with no text or only small incidental
  text such as dates, watermarks, place labels, and signs.
- Document-like includes notes, slides, whiteboards, receipts, forms, and
  certificates with dense structured text.
- Forwarded graphic includes high-confidence meme, quotation, greeting,
  promotional, and similar prominent-text layouts.
- Uncertain includes borderline or incomplete text analysis.

Protected-person matches remain Important regardless of visual type. Exact
duplicate safety still retains one copy. Users may filter a visual type, review
samples, apply a bulk decision, and review the Delete section before any file
operation.

### 5.5 Face handling

Face detection means locating faces; it does not establish who a person is. The application can create mathematical embeddings from the reference folder and cluster similar faces locally into anonymous groups such as `Person 1` and `Person 2`.

The user reviews representative images from each reference-folder cluster and chooses:

- Always protect photos containing this person
- Treat this person normally
- Decide later

The application should not require names. Face embeddings must be stored locally and be removable by the user.

When the cleanup folder is scanned, its detected faces are compared with the user-confirmed protected clusters. A match is an importance signal, not proof: uncertain matches go to Review. If the reference set appears to contain the same person at substantially different ages, the user can merge confirmed clusters for that person without assigning a name.

### 5.6 Keep the best copy

An image can contain an important person and still be a poor duplicate. For each near-duplicate set, the application should:

1. Recognize that the set contains protected or personal content.
2. Select the strongest copy using resolution, sharpness, exposure, face visibility, and compression quality.
3. Protect the best copy.
4. Recommend inferior copies for review or deletion.

This separates **important content** from **the best file representing that content**.

### 5.7 Scoring and decision policy

The first implementation can use a transparent weighted scoring system. For image `i`:

```text
importance_score(i) = weighted positive signals - weighted deletion signals
confidence(i)       = agreement and reliability of available signals
```

Example policy:

```text
if protected_person or protected_by_user:
    category = Important
elif sensitive_document_signal:
    category = Review
elif exact_duplicate and another copy is protected:
    category = Suggested for deletion
elif confidence is low or signals conflict:
    category = Review
elif importance_score >= important_threshold:
    category = Important
elif importance_score <= deletion_threshold:
    category = Suggested for deletion
else:
    category = Review
```

Weights and thresholds should be stored in configuration and refined with evaluation data. They should not be treated as universal truths.

## 6. Proposed user experience

### 6.1 First run

1. Explain that all processing happens locally.
2. Explain that nothing is deleted automatically.
3. Ask the user to select an optional reference folder containing examples of people to protect.
4. Detect and cluster faces from the reference folder, then ask the user to confirm protected people and merge age-separated clusters where necessary.
5. Ask the user to select the cleanup folder.
6. Scan supported images and show progress, counts, and recoverable failures.
7. Compare cleanup-folder faces against the confirmed protected clusters and calculate the remaining signals.

Folder selection uses the operating system's native directory picker. The UI
shows a friendly folder name and a read-only, copyable location with an Open
folder action; ordinary users are never expected to type filesystem paths.

### 6.2 Review dashboard

The dashboard should show:

- Number and size of Important images
- Number and size of Review images
- Number and size Suggested for deletion
- Duplicate groups and estimated recoverable space
- Filters for duplicate, blurry, screenshot, meme, face, document, size, and date

### 6.3 Decision workflow

Use a fast keyboard-friendly review interface:

- Keep / Important
- Review later
- Select for deletion
- Compare near-duplicates
- Undo the previous decision

### 6.4 Deletion workflow

1. Display all selected files and total recoverable storage.
2. Warn about any selected image containing a face or document signal.
3. Require explicit confirmation.
4. Prefer the system recycle bin/trash over permanent deletion.
5. Record the operation locally so the UI can explain what happened.

Permanent deletion should be a separate, clearly labelled advanced action, if implemented at all.

## 7. Technical approach

### 7.1 Recommended implementation language

Use **Python for the first desktop MVP** because it provides mature libraries for image processing, machine learning, metadata, and rapid UI prototyping.

- Python: application logic, scanning, inference, and the first UI
- C++: optional later optimization for expensive image-processing operations
- Java/Kotlin: appropriate for the later Android version, not necessary for the desktop MVP

Performance-sensitive components can later be migrated to C++ behind a stable interface without rewriting the product logic.

### 7.2 Candidate technology stack

Final library choices should be confirmed with small feasibility tests before the architecture is locked.

- Desktop UI: PySide6 / Qt
- Image decoding and transformations: Pillow and/or OpenCV
- Numerical processing: NumPy
- Exact duplicates: cryptographic file hashing
- Near-duplicates: perceptual hashes plus visual embeddings
- Face detection and embeddings: an on-device model through ONNX Runtime or an equivalent local inference runtime
- OCR and document signals: an offline OCR engine or local model
- Metadata: EXIF reader with safe error handling
- Local state: SQLite
- Trash/recycle-bin integration: a cross-platform library backed by native OS behaviour
- Model interchange: ONNX where practical, to simplify future C++ and Android ports

### 7.3 High-level architecture

```text
Folder selection
      |
      v
Reference folder -> Face clustering -> User-confirmed protected clusters
                                             |
                                             v
Cleanup folder -> File scanner -> Metadata extractor -> Thumbnail cache
      |                 |                  |
      +-----------------+------------------+
                        |
                        v
              Analysis pipeline
       hashes / similarity / quality / OCR
             faces / content signals
                        |
                        v
             Feature and result store
                    (SQLite)
                        |
                        v
             Rules and scoring engine
                        |
                        v
                 Review interface
                        |
                        v
          Confirmed recycle-bin operation
```

### 7.4 Pipeline stages

1. **Reference enrolment:** scan the optional reference folder, cluster its faces, and obtain user confirmation of protected clusters.
2. **Discovery:** enumerate supported cleanup-folder files without following unsafe links or modifying content.
3. **Fingerprinting:** record path, size, timestamps, and a content hash.
4. **Thumbnailing:** create cached previews with correct orientation.
5. **Duplicate analysis:** find exact and perceptual duplicate groups.
6. **Quality analysis:** estimate sharpness, resolution, exposure, and corruption.
7. **Face analysis:** detect faces and create compact embeddings using lightweight pretrained models.
8. **Face matching:** compare cleanup-folder faces against user-confirmed protected clusters, with uncertainty routed to Review.
9. **Scoring:** combine face matches, duplicate groups, quality signals, and safety overrides.
10. **Review:** present virtual categories and explanations.
11. **Action:** send only user-confirmed cleanup-folder files to trash/recycle bin.

### 7.5 Data model outline

Suggested entities include:

- `files`: path, size, timestamps, format, dimensions, content hash
- `features`: perceptual hash, quality metrics, content signals, model versions
- `faces`: image reference, bounding box, local embedding reference, cluster ID
- `person_clusters`: anonymous ID, representative thumbnails, protection status
- `duplicate_groups`: group ID, similarity type, recommended best copy
- `recommendations`: category, score, confidence, reasons, rules/model version
- `user_decisions`: original recommendation, user choice, timestamp
- `operations`: proposed and completed file actions

Do not duplicate original images in the database. Store only required derived data and cached thumbnails.

## 8. Learning from the user

For the MVP, corrections should adjust explicit local preferences rather than retraining a large model.

Examples:

- Protecting a face cluster raises the priority of every image containing that cluster.
- Repeatedly keeping screenshots can make screenshot recommendations more conservative.
- Marking a set of similar memes for deletion can prioritize visually similar content.

Later versions may use lightweight local personalization, but the system must retain safety overrides and show why a recommendation changed.

## 9. Evaluation plan

### 9.1 Dataset

Build a consented test collection containing:

- Personal and shared family photos
- Group photos and event photos
- Memes and greeting images
- Screenshots, including important and obsolete examples
- Receipts, tickets, certificates, documents, and QR codes
- Exact and near-duplicates
- Blurry, dark, compressed, and cropped variants
- Images with celebrities, advertisements, and faces from media

Do not use private user photos without explicit permission.

### 9.2 Metrics

The most important metric is not ordinary classification accuracy. Track:

- **Important-image false deletion rate:** important images suggested for deletion
- Recall of known disposable images
- Percentage routed to Review
- Best-copy selection accuracy
- Duplicate detection precision and recall
- User decision time per 100 images
- Storage recovered after confirmation
- Rate at which users override recommendations

The important-image false deletion rate should be driven as close to zero as practical, even if that increases the Review category.

### 9.3 Acceptance criteria for the MVP

- The scanner never modifies original files during analysis.
- Interrupted scans resume or restart safely.
- Exact duplicate detection is reliable.
- Every recommendation includes at least one reason.
- Protected images cannot enter a deletion action without a prominent warning.
- Deletion uses trash/recycle bin on supported systems.
- The application remains usable on a realistically large collection.
- The same image produces reproducible results under the same model and rules version.

## 10. Development phases

### Phase 0: Feasibility prototypes

- Scan a large folder and generate thumbnails efficiently.
- Test exact and perceptual duplicate detection.
- Test face detection, embeddings, and anonymous clustering on mixed images.
- Test screenshot, text-heavy image, and document heuristics.
- Test Linux trash and Windows recycle-bin behaviour.
- Measure processing speed, memory use, and model size.

**Deliverable:** a technical findings report and final MVP library selection.

### Phase 1: Safe cleanup foundation

- Folder selection and recursive scanning
- Thumbnail grid and image viewer
- Metadata extraction
- Exact duplicates
- Near-duplicate comparison
- Blur and quality signals
- SQLite cache
- Manual categories and recycle-bin deletion

**Deliverable:** a useful non-AI duplicate and quality cleanup application.

### Phase 2: Personal-content protection

- Face detection
- Anonymous face clustering
- Protected-person onboarding
- Best-copy selection for face-containing duplicate sets
- Safety overrides and explanation UI

**Deliverable:** personal-image-aware cleanup recommendations.

### Phase 3: Face-aware recommendations

- Calibrated protected-person matching thresholds
- Age-separated cluster merging
- Combined face, duplicate, and quality scoring
- Conservative handling of images without protected-face matches

**Deliverable:** Important, Review, and Suggested for deletion recommendations based on face recognition, duplicates, and quality—not broad semantic classification.

### Phase 4: Personalization and product hardening

- Learn from local user decisions
- Improve performance and incremental rescanning
- Accessibility and keyboard workflows
- Packaging, installers, crash recovery, and database migration
- Privacy documentation and model/data deletion controls

**Deliverable:** testable Windows and Linux beta.

### Phase 5: Android preparation

- Separate reusable inference logic from desktop UI and filesystem code.
- Export compatible models to a mobile-friendly format.
- Replace desktop file access with Android's user-mediated storage APIs.
- Replace PySide UI with a native Kotlin/Android UI.
- Validate battery, memory, thermal, permissions, and Play policy constraints.

**Deliverable:** Android feasibility prototype using the desktop-validated models and rules.

## 11. Key risks and mitigations

### Incorrect deletion recommendation

**Risk:** a meaningful photo is classified as disposable.

**Mitigation:** conservative thresholds, Review fallback, protected-person rules, explanations, explicit confirmation, and trash/recycle-bin use.

### Face privacy

**Risk:** facial data is sensitive and may reduce user trust.

**Mitigation:** local-only embeddings, anonymous clusters, no required names, clear consent, and a one-click option to erase derived face data.

### Misleading definition of importance

**Risk:** importance is subjective and varies by user.

**Mitigation:** treat categories as recommendations, request a small amount of personalization, and learn only from explicit local decisions.

### Large-folder performance

**Risk:** scanning tens of thousands of images may be slow or memory-intensive.

**Mitigation:** background workers, bounded concurrency, thumbnail caching, incremental analysis, persistent results, and model batching.

### Cross-platform differences

**Risk:** filesystem, metadata, and trash behaviour differ between Windows and Linux.

**Mitigation:** isolate platform adapters and test destructive operations separately on both systems.

### Model and dependency size

**Risk:** desktop packages become very large.

**Mitigation:** benchmark smaller on-device models, load optional capabilities on demand, and avoid redundant runtimes.

## 12. Initial repository structure

```text
src/
  app/                 # application startup and coordination
  ui/                  # Qt screens and view models
  scanning/            # file discovery and metadata
  analysis/            # hashes, quality, OCR, faces, classifiers
  recommendations/     # rules, scoring, explanations
  storage/             # SQLite repositories and migrations
  operations/          # trash/recycle-bin and platform adapters
  privacy/             # derived-data inspection and deletion
tests/
  unit/
  integration/
  fixtures/
models/                # model metadata; large binaries handled separately
docs/
```

Analysis modules should expose stable interfaces so alternative Python, C++, or mobile implementations can replace them later.

## 13. Immediate next steps

1. Select Python and PySide6 for the feasibility build.
2. Define supported formats for version one, initially JPEG, PNG, and WebP.
3. Create a small, consented, labelled evaluation collection.
4. Prototype folder scanning, thumbnails, exact duplicates, and recycle-bin actions.
5. Prototype perceptual duplicate groups and best-copy selection.
6. Compare two or three local face-detection and embedding options for accuracy, speed, licensing, and portability.
7. Establish baseline safety metrics before building automatic categorization.
8. Build the review interface around reasons and confirmation, not merely three folders.

## 14. Product positioning

The product should not claim to understand a user's family or decide what has emotional value. A more accurate description is:

> A private, on-device image cleanup assistant that finds duplicates and clutter, recognizes recurring people you choose to protect, and helps you keep the best copy.

This wording matches what the system can realistically deliver and establishes the appropriate relationship: the software assists, while the user remains in control.
