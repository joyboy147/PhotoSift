# Text and document classification

PhotoSift separates **what an image looks like** from **what the user wants to
do with it**. The visual type is an organization aid; Important, Review, and
Delete remain the review decision.

| Visual type | Meaning | Normal recommendation |
| --- | --- | --- |
| Photo-like | No text or only minor dates, watermarks, labels, or signs | Existing face and safety rules decide |
| Document-like | Notes, slides, boards, receipts, forms, certificates, or structured pages | Review unless a stronger rule applies |
| Forwarded graphic | Prominent high-confidence meme, quotation, greeting, or promotional text layout | Delete suggestion when no protection rule applies |
| Uncertain | Borderline text evidence or incomplete analysis | Review |

## Priority rules

1. A confident protected-person match remains Important regardless of visual
   type.
2. Analysis failures and uncertain evidence remain Review.
3. Document-like images remain Review unless the user makes a decision or a
   separate exact-duplicate rule applies.
4. A high-confidence forwarded graphic may be suggested for Delete.
5. Exact duplicates retain one copy; only redundant byte-identical copies are
   suggested for deletion by the duplicate rule.
6. User decisions override recommendations and are never inferred from visual
   type alone.

PhotoSift does not perform semantic reading to decide whether a newspaper
article, certificate, or message is personally valuable. A relevant article and
an irrelevant forwarded article can have the same appearance. The product
accepts this limitation and keeps Delete as a visible, reversible review bucket
before the separate recycle-bin safety audit.

## Large-folder workflow

Use the Visual type filter to inspect a representative portion of a group. The
existing `Ctrl+A` shortcut selects all currently visible rows, allowing the user
to mark that filtered group Important, Review, or Delete in bulk. Borderline
images can be handled individually.

When organizing, the optional secondary layout produces paths such as:

```text
safe/photo-like/family.jpg
safe/document-like/certificate.png
review/document-like/receipt.jpg
review/uncertain/faint-note.png
delete/forwarded-graphics/quotation.png
```

The subfolder does not change the primary decision. Copy mode remains the
recommended first run, existing destinations are never overwritten, and the
`delete` folder does not itself delete files.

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
