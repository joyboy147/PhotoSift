# Text and document classification

| Field | What it means |
| --- | --- |
| Visual type | An estimate of the image's layout, used for filtering and sorting. |
| Classification | PhotoSift's recommendation: Important, Review, or Deletion. |
| Your decision | Your saved choice: Important, Review, or Delete. It takes precedence during organization. |

| Visual type | Meaning | Normal classification |
| --- | --- | --- |
| Photo-like | No text or only minor dates, watermarks, labels, or signs | Existing face and safety rules decide |
| Document-like | Notes, slides, boards, receipts, forms, certificates, or structured pages | Review unless a stronger rule applies |
| Forwarded graphic | Prominent high-confidence meme, quotation, greeting, or promotional text layout | Deletion when no protection rule applies |
| Uncertain | Borderline text evidence or incomplete analysis | Review |

## Priority rules

1. Analysis failures default to Review. Otherwise, a confident protected-person
   match takes priority over the text and lighting rules.
2. Uncertain evidence defaults to Review unless stronger evidence applies.
3. Document-like images remain Review unless the user makes a decision or a
   separate exact-duplicate rule applies.
4. A high-confidence forwarded graphic can be classified as Deletion if the
   rule is enabled, no face was detected, and no higher-priority rule applies.
5. Exact duplicates retain one copy; only redundant byte-identical copies are
   classified as Deletion by the duplicate rule when enabled. This rule runs
   after face and text classification.
6. User decisions override recommendations and are never inferred from visual
   type alone.

PhotoSift does not perform semantic reading to decide whether a newspaper
article, certificate, or message is personally valuable. A relevant article and
an irrelevant forwarded article can have the same appearance. The product
leaves the choice to the user. The `delete` folder is a sorting bucket, and
the Recycle Bin requires a separate safety audit.

## Folder text cleanup

With **Text cleanup** on, a document-like photo with no detected face and normal
lighting moves to Deletion when it has at least 3 text lines, text over 6% of
the image and confidence 0.85 or higher. A dense page (12+ lines, 12%+ of the
image) needs only 0.78, because handwriting scores lower than print. This lower
cutoff has only been reasoned from a tester's report, not measured on their
photos. Review reasons show the three numbers so cutoffs can be checked.

## Review groups

**Show only** and organizing can split Review into *likely remove* (text layout,
no face), *likely keep* (a face, no text layout) and *unsure* (everything else,
including low light and failed analysis). The groups only order manual review.

## Large-folder workflow

Filter by visual type and inspect the results before applying a batch decision.
`More options → Show memes and quotes` opens the Review group for forwarded-looking graphics.
Clear quote cards and memes can go to Deletion directly. Newspaper clippings
with page-like layouts may stay in Review because appearance does not show
whether the clipping was forwarded or saved deliberately.
`Ctrl+A` selects all visible rows, including any misclassified images in that
filter. See [desktop usage](usage.md#scan-and-review-photos).

## Current heuristic boundaries

The local PP-OCR model supplies detected region count, area, and confidence.
PhotoSift combines those with light-background and layout-density signals.
Small isolated text remains Photo-like; structured light pages and sufficiently
dense layouts become Document-like; prominent non-document text becomes a
Forwarded graphic; borderline evidence becomes Uncertain.

These rules are deliberately explainable and inexpensive on CPU. They will
occasionally misclassify unusual layouts. Threshold changes require synthetic
or explicitly consented regression examples and must preserve protected-person,
duplicate-retention, and manual-review safeguards.
