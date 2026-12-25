# PhotoSift roadmap

- Test face detection on consented, labeled photos. Measure missed faces and
  false boxes, including on group photos, before tuning the detector further.
- Evaluate rotation retries on known misses. Lighting and crop variants
  recovered none of eight misses at the 0.875 cutoff in one local test.
- Measure the Review workload and unwanted Deletion classifications on mixed
  real libraries. Evaluate screenshot separation before adding a rule for it.
- Test fresh Windows and Linux packages end to end, including folder selection,
  progress controls, Copy, Move, and Recycle Bin on disposable data.
- Run the [large-library qualification matrix](docs/performance-validation.md).
- Check upgrade behavior with older databases before a stable release.

See the [historical improvements log](docs/history/improvements-through-2026-12.md)
for completed work and earlier proposals.
